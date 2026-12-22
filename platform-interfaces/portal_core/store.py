"""Thread-safe Portal state store, schema validation, RBAC, and CloudEvents emitter."""

from __future__ import annotations

import threading
from typing import Any

from jsonschema import Draft202012Validator

from .handlers import (
    AiHandlersMixin,
    DatabaseHandlersMixin,
    DataHandlersMixin,
    OpsHandlersMixin,
    SecurityHandlersMixin,
    TenantHandlersMixin,
)
from .handlers import utc_now as _utc_now
from .models import (
    CloudEvent,
    PortalError,
    Principal,
    resolve_kafka_topic,
)
from .protocols import (
    DatabaseRepository,
    EventGatewayPublisher,
    InMemoryEventGatewayPublisher,
    InMemoryStateRepository,
    StateRepository,
    TenantRepository,
    WorkloadRepository,
)
from .registry import CAPABILITIES_BY_ID, CapabilitySpec

__all__ = [
    "DatabaseRepository",
    "EventGatewayPublisher",
    "InMemoryEventGatewayPublisher",
    "InMemoryStateRepository",
    "PortalStore",
    "StateRepository",
    "TenantRepository",
    "WorkloadRepository",
    "_utc_now",
]


class PortalStore(
    TenantHandlersMixin,
    DataHandlersMixin,
    AiHandlersMixin,
    OpsHandlersMixin,
    SecurityHandlersMixin,
    DatabaseHandlersMixin,
):
    """Core Developer Portal execution engine with strict schema validation & RBAC."""

    def __init__(
        self,
        publisher: EventGatewayPublisher | None = None,
        repository: StateRepository | None = None,
    ) -> None:
        self._lock = threading.Lock()
        self.publisher: EventGatewayPublisher = publisher or InMemoryEventGatewayPublisher()
        self.repository: StateRepository = repository or InMemoryStateRepository()
        self._validators: dict[str, Draft202012Validator] = {
            op_id: Draft202012Validator(spec.input_schema)
            for op_id, spec in CAPABILITIES_BY_ID.items()
        }
        self._bind_repository(self.repository)

    def _bind_repository(self, repo: StateRepository) -> None:
        """Bind repository collections for backwards-compatible attribute access in handlers."""
        self._tenants = repo.tenants
        self._access_requests = repo.access_requests
        self._api_registrations = repo.api_registrations
        self._event_exposures = repo.event_exposures
        self._data_products = repo.data_products
        self._ai_routes = repo.ai_routes
        self._genie_instances = repo.genie_instances
        self._ai_agents = repo.ai_agents
        self._golden_paths = repo.golden_paths
        self._previews = repo.previews
        self._security_findings = repo.security_findings
        self._deployments = repo.deployments
        self._incidents = repo.incidents
        self._dr_drills = repo.dr_drills
        self._databases = repo.databases
        self._database_backups = repo.database_backups

    def _validate_input(self, spec: CapabilitySpec, params: dict[str, Any]) -> None:
        validator = self._validators[spec.operation_id]
        errors = sorted(validator.iter_errors(params), key=lambda e: list(e.path))
        if errors:
            first = errors[0]
            loc = ".".join(str(p) for p in first.path) or "request"
            raise PortalError(
                "ERR_SCHEMA_VALIDATION",
                f"Validation failed at '{loc}': {first.message}",
                status_code=422,
                details={"field": loc, "operation": spec.operation_id},
            )

    def _enforce_tenant_access(self, principal: Principal, tenant_id: str) -> None:
        if not principal.can_access_tenant(tenant_id):
            raise PortalError(
                "ERR_FORBIDDEN_TENANT",
                f"Principal '{principal.actor}' is not authorized for tenant '{tenant_id}'.",
                status_code=403,
            )

    def _visible_tenant_filter(
        self, principal: Principal, items: list[dict[str, Any]], requested_tenant: str | None
    ) -> list[dict[str, Any]]:
        if requested_tenant is not None:
            self._enforce_tenant_access(principal, requested_tenant)
            return [i for i in items if i.get("tenant_id") == requested_tenant]
        if principal.is_platform_admin:
            return list(items)
        return [i for i in items if i.get("tenant_id") in principal.allowed_tenants]

    def _emit_event(
        self,
        spec: CapabilitySpec,
        principal: Principal,
        subject: str,
        tenant_id: str | None,
        data: dict[str, Any],
    ) -> CloudEvent:
        assert spec.event_type is not None and spec.kafka_topic_pattern is not None
        topic = resolve_kafka_topic(spec.kafka_topic_pattern, tenant_id)
        event = CloudEvent(
            event_type=spec.event_type,
            subject=subject,
            kafka_topic=topic,
            actor=principal.actor,
            tenant_id=tenant_id,
            data=data,
        )
        self.publisher.publish(event)
        return event

    def execute(
        self,
        operation_id: str,
        params: dict[str, Any],
        principal: Principal,
        dry_run: bool = False,
    ) -> tuple[dict[str, Any], CloudEvent | None]:
        """Validate, authorize, and execute any registered Portal capability."""
        spec = CAPABILITIES_BY_ID.get(operation_id)
        if spec is None:
            raise PortalError("ERR_NOT_FOUND", f"Unknown operation '{operation_id}'.", status_code=404)

        if principal.role not in spec.allowed_roles:
            raise PortalError(
                "ERR_FORBIDDEN_ROLE",
                f"Role '{principal.role}' is not authorized for operation '{spec.operation_id}'.",
                status_code=403,
            )

        tenant_id = params.get("tenant_id")
        if spec.tenant_scoped:
            if tenant_id is None:
                if not principal.is_platform_admin:
                    raise PortalError(
                        "ERR_FORBIDDEN_TENANT",
                        (
                            f"Operation '{spec.operation_id}' requires an explicit tenant_id "
                            "for non-platform-admin principals."
                        ),
                        status_code=403,
                    )
            else:
                self._enforce_tenant_access(principal, tenant_id)

        self._validate_input(spec, params)

        handler = getattr(self, f"_op_{operation_id}")
        with self._lock:
            return handler(spec, params, principal, dry_run)
