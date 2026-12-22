"""Thread-safe Portal state store, schema validation, RBAC, and CloudEvents emitter."""

from __future__ import annotations

import threading
import uuid
from datetime import datetime, timezone
from typing import Any, Protocol

from jsonschema import Draft202012Validator

from .models import (
    CloudEvent,
    PortalError,
    Principal,
    resolve_kafka_topic,
)
from .registry import CAPABILITIES_BY_ID, CapabilitySpec


class EventGatewayPublisher(Protocol):
    """Interface for dispatching CloudEvents 1.0 envelopes to Event Gateway / Strimzi Kafka."""

    def publish(self, event: CloudEvent) -> None: ...

    def list_events(self, tenant_id: str | None = None) -> list[dict[str, Any]]: ...

    def is_connected(self) -> bool: ...


class InMemoryEventGatewayPublisher:
    """In-memory Event Gateway publisher for local/CI operation and testing."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._events: list[CloudEvent] = []

    def publish(self, event: CloudEvent) -> None:
        with self._lock:
            self._events.append(event)

    def list_events(self, tenant_id: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            items = self._events
            if tenant_id is not None:
                items = [e for e in items if e.tenant_id == tenant_id]
            return [e.to_dict() for e in items]

    def is_connected(self) -> bool:
        return True


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class PortalStore:
    """Core Developer Portal execution engine with strict schema validation & RBAC."""

    def __init__(self, publisher: EventGatewayPublisher | None = None) -> None:
        self._lock = threading.Lock()
        self.publisher: EventGatewayPublisher = publisher or InMemoryEventGatewayPublisher()
        self._validators: dict[str, Draft202012Validator] = {
            op_id: Draft202012Validator(spec.input_schema)
            for op_id, spec in CAPABILITIES_BY_ID.items()
        }
        self._seed()

    def _seed(self) -> None:
        self._tenants: dict[str, dict[str, Any]] = {
            "example": {
                "tenant_id": "example",
                "tier": "standard",
                "owner": "platform-example-team@example.internal",
                "oidc_group": "platform:tenant:example",
                "namespace": "tenant-example",
                "quotas": {
                    "cpu_requests": "2",
                    "cpu_limits": "4",
                    "memory_requests": "4Gi",
                    "memory_limits": "8Gi",
                    "pods": 20,
                    "pvcs": 4,
                    "kafka_max_partitions": 6,
                    "ai_tokens_per_minute": 50000,
                    "lakehouse_storage_gi": 250,
                },
                "status": "active",
            }
        }
        self._access_requests: dict[str, dict[str, Any]] = {
            "apr-001": {
                "approval_id": "apr-001",
                "tenant_id": "example",
                "requester": "dev-alice@example.internal",
                "resource": "data-product/example-orders",
                "status": "pending",
                "reason": "Analytics read-only access for quarterly reporting",
            }
        }
        self._api_registrations: dict[str, dict[str, Any]] = {
            "api-example-orders": {
                "id": "api-example-orders",
                "tenant_id": "example",
                "name": "example-orders-api",
                "base_path": "/api/v1/orders",
                "upstream_service": "orders-svc.tenant-example.svc:8080",
                "auth_mode": "oidc-jwt",
                "rate_limit_rpm": 600,
                "gateway": "kong-oss",
                "status": "active",
            }
        }
        self._event_exposures: dict[str, dict[str, Any]] = {
            "evt-example-orders": {
                "id": "evt-example-orders",
                "tenant_id": "example",
                "name": "example-order-events",
                "kafka_topic": "example.orders.events.v1",
                "schema_format": "cloudevents-json",
                "partitions": 6,
                "broker": "strimzi-kafka",
                "status": "active",
            }
        }
        self._data_products: dict[str, dict[str, Any]] = {
            "dp-example-orders": {
                "product_id": "dp-example-orders",
                "tenant_id": "example",
                "name": "example-orders",
                "catalog": "example_catalog",
                "tables": ["sales.orders", "sales.order_items"],
                "classification": "internal",
                "schema_version": "1.0.0",
                "grants": [],
            }
        }
        self._ai_routes: dict[str, dict[str, Any]] = {
            "route-example-default": {
                "route_id": "route-example-default",
                "tenant_id": "example",
                "name": "sovereign-default",
                "model": "sovereign-default",
                "tokens_per_minute": 50000,
                "monthly_budget_usd": 500.0,
                "pii_guardrail": "strict-redact",
                "blocked_entities": ["EMAIL", "IBAN", "SSN"],
                "status": "active",
            }
        }
        self._genie_instances: dict[str, dict[str, Any]] = {
            "genie-example-sales": {
                "instance_id": "genie-example-sales",
                "tenant_id": "example",
                "name": "sales-genie",
                "mode": "read-only",
                "allowed_tables": ["sales.orders", "sales.order_items"],
                "ai_model_route": "route-example-default",
                "max_rows": 1000,
                "query_timeout_seconds": 30,
                "endpoint": "/mcp/dataspace/sales-genie",
                "status": "active",
            }
        }
        self._ai_agents: dict[str, dict[str, Any]] = {
            "agent-example-analyst": {
                "agent_id": "agent-example-analyst",
                "tenant_id": "example",
                "name": "sales-analyst-agent",
                "ai_route": "route-example-default",
                "permitted_tools": ["list_tables", "describe_schema", "ask_data"],
                "access_level": "read-only",
                "approval_status": "approved",
            }
        }
        self._golden_paths: list[dict[str, Any]] = [
            {
                "template_id": "create-tenant",
                "name": "Create Sovereign Tenant (L1)",
                "layer": "L1",
                "description": "Scaffolds isolated tenant namespace, quotas, Kong, Kafka ACLs, AI Gateway & Lakehouse.",
            },
            {
                "template_id": "deploy-workload",
                "name": "Deploy Tenant Workload (L2)",
                "layer": "L2",
                "description": "Deploys a signed container workload with HTTPRoute and optional KafkaTopic.",
            },
            {
                "template_id": "create-dataspace-mcp",
                "name": "Provision Genie Read-Only DataSpace MCP (L2)",
                "layer": "L2",
                "description": "Exposes approved Iceberg tables as a read-only Genie MCP endpoint.",
            },
        ]
        self._previews: dict[str, dict[str, Any]] = {
            "prv-example-42": {
                "preview_id": "prv-example-42",
                "tenant_id": "example",
                "repository": "example-orders-service",
                "pr_number": 42,
                "ttl_hours": 24,
                "namespace": "tenant-example-pr-42",
                "status": "running",
            }
        }
        self._security_findings: dict[str, dict[str, Any]] = {
            "sec-001": {
                "finding_id": "sec-001",
                "tenant_id": "example",
                "severity": "medium",
                "scanner": "semgrep",
                "title": "Pin container base image digest in workload manifest",
                "status": "open",
                "assignee": None,
                "note": "",
            }
        }
        self._deployments: dict[str, dict[str, Any]] = {
            "dep-example-api": {
                "deployment_id": "dep-example-api",
                "tenant_id": "example",
                "workload": "sample-api",
                "revision": "4356fa2",
                "sync_status": "Synced",
                "health": "Healthy",
            }
        }
        self._incidents: list[dict[str, Any]] = [
            {
                "incident_id": "inc-101",
                "tenant_id": "example",
                "severity": "low",
                "title": "Elevated Trino query queue wait time",
                "status": "resolved",
            }
        ]
        self._dr_drills: dict[str, dict[str, Any]] = {
            "dr-2026-001": {
                "drill_id": "dr-2026-001",
                "scope": "platform-control-plane",
                "tenant_id": None,
                "status": "passed",
                "rto_target_minutes": 30,
                "rto_actual_minutes": 14,
                "rpo_verified": True,
                "triggered_by": "platform-admin",
                "triggered_at": "2026-12-20T09:00:00Z",
            }
        }
        self._databases: dict[str, dict[str, Any]] = {
            "db-example-pg": {
                "database_id": "db-example-pg",
                "tenant_id": "example",
                "name": "example-primary",
                "engine": "postgres-pgvector",
                "tier": "standard",
                "storage_gb": 50,
                "pgvector_enabled": True,
                "backup_enabled": True,
                "backup_retention_days": 30,
                "backup_bucket": "s3://tenant-example-backups/cnpg",
                "endpoint": "tenant-example-pg-rw.tenant-example.svc.cluster.local:5432",
                "tls_enforced": True,
                "status": "ready",
                "created_by": "platform-admin",
                "created_at": "2026-12-20T10:00:00Z",
            },
            "db-example-qdrant": {
                "database_id": "db-example-qdrant",
                "tenant_id": "example",
                "name": "example-vectors",
                "engine": "qdrant",
                "tier": "standard",
                "storage_gb": 25,
                "pgvector_enabled": False,
                "backup_enabled": True,
                "backup_retention_days": 30,
                "backup_bucket": "s3://tenant-example-backups/qdrant",
                "endpoint": "https://qdrant.platform-databases.svc.cluster.local:6333",
                "tls_enforced": True,
                "status": "ready",
                "created_by": "platform-admin",
                "created_at": "2026-12-20T10:05:00Z",
            },
        }
        self._database_backups: dict[str, dict[str, Any]] = {}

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

        self._validate_input(spec, params)

        if not spec.read_only and principal.role == "auditor":
            raise PortalError(
                "ERR_FORBIDDEN_ROLE",
                "Auditor principals cannot invoke mutating portal operations.",
                status_code=403,
            )

        tenant_id = params.get("tenant_id")
        if spec.tenant_scoped and tenant_id is not None:
            self._enforce_tenant_access(principal, tenant_id)

        handler = getattr(self, f"_op_{operation_id}")
        with self._lock:
            return handler(spec, params, principal, dry_run)

    def _op_health_status(
        self, spec: CapabilitySpec, params: dict[str, Any], principal: Principal, dry_run: bool
    ) -> tuple[dict[str, Any], CloudEvent | None]:
        return (
            {
                "status": "ok",
                "components": {
                    "api_gateway": "healthy",
                    "event_gateway": "healthy" if self.publisher.is_connected() else "degraded",
                    "strimzi_kafka": "healthy",
                    "lakehouse_trino_polaris": "healthy",
                    "ai_gateway": "healthy",
                    "databases_cnpg_valkey_ferretdb_qdrant": "healthy",
                },
                "capability_count": len(CAPABILITIES_BY_ID),
            },
            None,
        )

    def _op_workspace_summary_get(
        self, spec: CapabilitySpec, params: dict[str, Any], principal: Principal, dry_run: bool
    ) -> tuple[dict[str, Any], CloudEvent | None]:
        tenants = self._visible_tenant_filter(principal, list(self._tenants.values()), None)
        approvals = self._visible_tenant_filter(
            principal, list(self._access_requests.values()), None
        )
        previews = self._visible_tenant_filter(principal, list(self._previews.values()), None)
        deployments = self._visible_tenant_filter(principal, list(self._deployments.values()), None)
        return (
            {
                "actor": principal.actor,
                "role": principal.role,
                "counts": {
                    "tenants": len(tenants),
                    "pending_approvals": sum(1 for a in approvals if a["status"] == "pending"),
                    "active_previews": len(previews),
                    "deployments": len(deployments),
                },
            },
            None,
        )

    def _op_tenant_list(
        self, spec: CapabilitySpec, params: dict[str, Any], principal: Principal, dry_run: bool
    ) -> tuple[dict[str, Any], CloudEvent | None]:
        items = self._visible_tenant_filter(principal, list(self._tenants.values()), None)
        tier = params.get("tier")
        if tier:
            items = [t for t in items if t["tier"] == tier]
        return {"tenants": items, "count": len(items)}, None

    def _op_tenant_get(
        self, spec: CapabilitySpec, params: dict[str, Any], principal: Principal, dry_run: bool
    ) -> tuple[dict[str, Any], CloudEvent | None]:
        tid = params["tenant_id"]
        tenant = self._tenants.get(tid)
        if not tenant:
            raise PortalError("ERR_NOT_FOUND", f"Tenant '{tid}' not found.", status_code=404)
        return {"tenant": tenant}, None

    def _op_tenant_create(
        self, spec: CapabilitySpec, params: dict[str, Any], principal: Principal, dry_run: bool
    ) -> tuple[dict[str, Any], CloudEvent | None]:
        if not principal.is_platform_admin:
            raise PortalError(
                "ERR_FORBIDDEN_ROLE",
                "Only platform-admin principals may create L1 tenants.",
                status_code=403,
            )
        tid = params["tenant_id"]
        if tid in self._tenants:
            raise PortalError("ERR_CONFLICT", f"Tenant '{tid}' already exists.", status_code=409)
        record = {
            "tenant_id": tid,
            "tier": params["tier"],
            "owner": params["owner"],
            "oidc_group": f"platform:tenant:{tid}",
            "namespace": f"tenant-{tid}",
            "quotas": {
                "cpu_requests": "1",
                "cpu_limits": params.get("cpu_limits", "4"),
                "memory_requests": "2Gi",
                "memory_limits": params.get("memory_limits", "8Gi"),
                "pods": 20,
                "pvcs": 4,
                "kafka_max_partitions": 6,
                "ai_tokens_per_minute": params.get("tokens_per_minute", 50000),
                "lakehouse_storage_gi": 250,
            },
            "status": "provisioning",
        }
        if dry_run:
            return {
                "dry_run": True,
                "would_create": record,
                "kafka_topic": resolve_kafka_topic(spec.kafka_topic_pattern or "", None),
            }, None
        self._tenants[tid] = record
        ev = self._emit_event(spec, principal, f"tenant/{tid}", None, record)
        return {"tenant": record, "event": ev.to_dict()}, ev

    def _op_tenant_quota_get(
        self, spec: CapabilitySpec, params: dict[str, Any], principal: Principal, dry_run: bool
    ) -> tuple[dict[str, Any], CloudEvent | None]:
        tid = params["tenant_id"]
        tenant = self._tenants.get(tid)
        if not tenant:
            raise PortalError("ERR_NOT_FOUND", f"Tenant '{tid}' not found.", status_code=404)
        return {
            "tenant_id": tid,
            "namespace": tenant["namespace"],
            "quotas": tenant["quotas"],
        }, None

    def _op_access_request_list(
        self, spec: CapabilitySpec, params: dict[str, Any], principal: Principal, dry_run: bool
    ) -> tuple[dict[str, Any], CloudEvent | None]:
        items = self._visible_tenant_filter(
            principal, list(self._access_requests.values()), params.get("tenant_id")
        )
        status = params.get("status")
        if status:
            items = [a for a in items if a["status"] == status]
        return {"access_requests": items, "count": len(items)}, None

    def _op_approval_decide(
        self, spec: CapabilitySpec, params: dict[str, Any], principal: Principal, dry_run: bool
    ) -> tuple[dict[str, Any], CloudEvent | None]:
        aid = params["approval_id"]
        req = self._access_requests.get(aid)
        if not req:
            raise PortalError("ERR_NOT_FOUND", f"Approval '{aid}' not found.", status_code=404)
        self._enforce_tenant_access(principal, req["tenant_id"])
        if req["requester"] == principal.actor:
            raise PortalError(
                "ERR_SEPARATION_OF_DUTIES",
                "Requester cannot approve or reject their own access request.",
                status_code=403,
            )
        if dry_run:
            return {
                "dry_run": True,
                "approval_id": aid,
                "proposed_decision": params["decision"],
            }, None
        req["status"] = params["decision"]
        req["decided_by"] = principal.actor
        req["decision_reason"] = params["reason"]
        req["decided_at"] = _utc_now()
        ev = self._emit_event(spec, principal, f"approval/{aid}", None, dict(req))
        return {"approval": req, "event": ev.to_dict()}, ev

    def _op_catalog_search(
        self, spec: CapabilitySpec, params: dict[str, Any], principal: Principal, dry_run: bool
    ) -> tuple[dict[str, Any], CloudEvent | None]:
        assets: list[dict[str, Any]] = []
        for a in self._api_registrations.values():
            assets.append({"kind": "api", "id": a["id"], "name": a["name"], "tenant_id": a["tenant_id"]})
        for e in self._event_exposures.values():
            assets.append({"kind": "event-stream", "id": e["id"], "name": e["name"], "tenant_id": e["tenant_id"]})
        for dp in self._data_products.values():
            assets.append({"kind": "data-product", "id": dp["product_id"], "name": dp["name"], "tenant_id": dp["tenant_id"]})
        for ag in self._ai_agents.values():
            assets.append({"kind": "ai-agent", "id": ag["agent_id"], "name": ag["name"], "tenant_id": ag["tenant_id"]})
        items = self._visible_tenant_filter(principal, assets, params.get("tenant_id"))
        kind = params.get("kind")
        if kind:
            items = [i for i in items if i["kind"] == kind]
        q = (params.get("query") or "").strip().lower()
        if q:
            items = [i for i in items if q in i["name"].lower() or q in i["id"].lower()]
        return {"assets": items, "count": len(items)}, None

    def _op_api_registration_list(
        self, spec: CapabilitySpec, params: dict[str, Any], principal: Principal, dry_run: bool
    ) -> tuple[dict[str, Any], CloudEvent | None]:
        items = self._visible_tenant_filter(
            principal, list(self._api_registrations.values()), params.get("tenant_id")
        )
        return {"registrations": items, "count": len(items)}, None

    def _op_api_registration_create(
        self, spec: CapabilitySpec, params: dict[str, Any], principal: Principal, dry_run: bool
    ) -> tuple[dict[str, Any], CloudEvent | None]:
        tid = params["tenant_id"]
        if tid not in self._tenants:
            raise PortalError("ERR_NOT_FOUND", f"Tenant '{tid}' not found.", status_code=404)
        reg_id = f"api-{tid}-{params['name']}"
        if reg_id in self._api_registrations:
            raise PortalError("ERR_CONFLICT", f"API registration '{reg_id}' already exists.", status_code=409)
        record = {
            "id": reg_id,
            "tenant_id": tid,
            "name": params["name"],
            "base_path": params["base_path"],
            "upstream_service": params["upstream_service"],
            "auth_mode": params["auth_mode"],
            "rate_limit_rpm": params.get("rate_limit_rpm", 600),
            "gateway": "kong-oss",
            "status": "active",
        }
        if dry_run:
            return {"dry_run": True, "would_create": record}, None
        self._api_registrations[reg_id] = record
        ev = self._emit_event(spec, principal, f"api-gateway/{reg_id}", tid, record)
        return {"registration": record, "event": ev.to_dict()}, ev

    def _op_event_exposure_list(
        self, spec: CapabilitySpec, params: dict[str, Any], principal: Principal, dry_run: bool
    ) -> tuple[dict[str, Any], CloudEvent | None]:
        items = self._visible_tenant_filter(
            principal, list(self._event_exposures.values()), params.get("tenant_id")
        )
        return {"exposures": items, "count": len(items)}, None

    def _op_event_exposure_create(
        self, spec: CapabilitySpec, params: dict[str, Any], principal: Principal, dry_run: bool
    ) -> tuple[dict[str, Any], CloudEvent | None]:
        tid = params["tenant_id"]
        if tid not in self._tenants:
            raise PortalError("ERR_NOT_FOUND", f"Tenant '{tid}' not found.", status_code=404)
        topic = params["kafka_topic"]
        if not topic.startswith(f"{tid}."):
            raise PortalError(
                "ERR_INVALID_TOPIC_PREFIX",
                f"Kafka topic '{topic}' must be prefixed with '{tid}.' for Strimzi tenant isolation.",
                status_code=422,
            )
        exp_id = f"evt-{tid}-{params['name']}"
        if exp_id in self._event_exposures:
            raise PortalError("ERR_CONFLICT", f"Event exposure '{exp_id}' already exists.", status_code=409)
        record = {
            "id": exp_id,
            "tenant_id": tid,
            "name": params["name"],
            "kafka_topic": topic,
            "schema_format": params["schema_format"],
            "partitions": params.get("partitions", 6),
            "broker": "strimzi-kafka",
            "status": "active",
        }
        if dry_run:
            return {"dry_run": True, "would_create": record}, None
        self._event_exposures[exp_id] = record
        ev = self._emit_event(spec, principal, f"event-gateway/{exp_id}", tid, record)
        return {"exposure": record, "event": ev.to_dict()}, ev

    def _op_data_product_list(
        self, spec: CapabilitySpec, params: dict[str, Any], principal: Principal, dry_run: bool
    ) -> tuple[dict[str, Any], CloudEvent | None]:
        items = self._visible_tenant_filter(
            principal, list(self._data_products.values()), params.get("tenant_id")
        )
        return {"data_products": items, "count": len(items)}, None

    def _op_data_product_publish(
        self, spec: CapabilitySpec, params: dict[str, Any], principal: Principal, dry_run: bool
    ) -> tuple[dict[str, Any], CloudEvent | None]:
        tid = params["tenant_id"]
        if tid not in self._tenants:
            raise PortalError("ERR_NOT_FOUND", f"Tenant '{tid}' not found.", status_code=404)
        pid = f"dp-{tid}-{params['name']}"
        if pid in self._data_products:
            raise PortalError("ERR_CONFLICT", f"Data product '{pid}' already exists.", status_code=409)
        record = {
            "product_id": pid,
            "tenant_id": tid,
            "name": params["name"],
            "catalog": params["catalog"],
            "tables": list(params["tables"]),
            "classification": params["classification"],
            "schema_version": params.get("schema_version", "1.0.0"),
            "grants": [],
        }
        if dry_run:
            return {"dry_run": True, "would_publish": record}, None
        self._data_products[pid] = record
        ev = self._emit_event(spec, principal, f"data-product/{pid}", tid, record)
        return {"data_product": record, "event": ev.to_dict()}, ev

    def _op_data_product_grant_access(
        self, spec: CapabilitySpec, params: dict[str, Any], principal: Principal, dry_run: bool
    ) -> tuple[dict[str, Any], CloudEvent | None]:
        pid = params["product_id"]
        tid = params["tenant_id"]
        dp = self._data_products.get(pid)
        if not dp or dp["tenant_id"] != tid:
            raise PortalError("ERR_NOT_FOUND", f"Data product '{pid}' not found for tenant '{tid}'.", status_code=404)
        grant = {
            "grant_id": f"grt-{uuid.uuid4().hex[:8]}",
            "product_id": pid,
            "consumer_tenant_id": params["consumer_tenant_id"],
            "access_mode": "read-only",
            "purpose": params["purpose"],
            "granted_by": principal.actor,
            "granted_at": _utc_now(),
        }
        if dry_run:
            return {"dry_run": True, "would_grant": grant}, None
        dp["grants"].append(grant)
        ev = self._emit_event(spec, principal, f"data-product/{pid}/grant", tid, grant)
        return {"grant": grant, "event": ev.to_dict()}, ev

    def _op_ai_route_list(
        self, spec: CapabilitySpec, params: dict[str, Any], principal: Principal, dry_run: bool
    ) -> tuple[dict[str, Any], CloudEvent | None]:
        items = self._visible_tenant_filter(
            principal, list(self._ai_routes.values()), params.get("tenant_id")
        )
        return {"routes": items, "count": len(items)}, None

    def _op_ai_route_create(
        self, spec: CapabilitySpec, params: dict[str, Any], principal: Principal, dry_run: bool
    ) -> tuple[dict[str, Any], CloudEvent | None]:
        tid = params["tenant_id"]
        if tid not in self._tenants:
            raise PortalError("ERR_NOT_FOUND", f"Tenant '{tid}' not found.", status_code=404)
        rid = f"route-{tid}-{params['name']}"
        if rid in self._ai_routes:
            raise PortalError("ERR_CONFLICT", f"AI route '{rid}' already exists.", status_code=409)
        record = {
            "route_id": rid,
            "tenant_id": tid,
            "name": params["name"],
            "model": params["model"],
            "tokens_per_minute": params["tokens_per_minute"],
            "monthly_budget_usd": float(params["monthly_budget_usd"]),
            "pii_guardrail": params.get("pii_guardrail", "strict-redact"),
            "blocked_entities": ["EMAIL", "IBAN", "SSN"],
            "status": "active",
        }
        if dry_run:
            return {"dry_run": True, "would_create": record}, None
        self._ai_routes[rid] = record
        ev = self._emit_event(spec, principal, f"ai-route/{rid}", tid, record)
        return {"route": record, "event": ev.to_dict()}, ev

    def _op_ai_route_update(
        self, spec: CapabilitySpec, params: dict[str, Any], principal: Principal, dry_run: bool
    ) -> tuple[dict[str, Any], CloudEvent | None]:
        rid = params["route_id"]
        tid = params["tenant_id"]
        route = self._ai_routes.get(rid)
        if not route or route["tenant_id"] != tid:
            raise PortalError("ERR_NOT_FOUND", f"AI route '{rid}' not found for tenant '{tid}'.", status_code=404)
        updated = dict(route)
        for key in ("model", "tokens_per_minute", "monthly_budget_usd"):
            if key in params:
                updated[key] = params[key]
        if dry_run:
            return {"dry_run": True, "would_update": updated}, None
        self._ai_routes[rid] = updated
        ev = self._emit_event(spec, principal, f"ai-route/{rid}", tid, updated)
        return {"route": updated, "event": ev.to_dict()}, ev

    def _op_ai_route_guardrail_update(
        self, spec: CapabilitySpec, params: dict[str, Any], principal: Principal, dry_run: bool
    ) -> tuple[dict[str, Any], CloudEvent | None]:
        rid = params["route_id"]
        tid = params["tenant_id"]
        route = self._ai_routes.get(rid)
        if not route or route["tenant_id"] != tid:
            raise PortalError("ERR_NOT_FOUND", f"AI route '{rid}' not found for tenant '{tid}'.", status_code=404)
        updated = dict(route)
        updated["pii_guardrail"] = params["pii_guardrail"]
        if "blocked_entities" in params:
            updated["blocked_entities"] = list(params["blocked_entities"])
        if dry_run:
            return {"dry_run": True, "would_update": updated}, None
        self._ai_routes[rid] = updated
        ev = self._emit_event(spec, principal, f"ai-route/{rid}/guardrail", tid, updated)
        return {"route": updated, "event": ev.to_dict()}, ev

    def _op_genie_list(
        self, spec: CapabilitySpec, params: dict[str, Any], principal: Principal, dry_run: bool
    ) -> tuple[dict[str, Any], CloudEvent | None]:
        items = self._visible_tenant_filter(
            principal, list(self._genie_instances.values()), params.get("tenant_id")
        )
        return {"instances": items, "count": len(items)}, None

    def _op_genie_provision(
        self, spec: CapabilitySpec, params: dict[str, Any], principal: Principal, dry_run: bool
    ) -> tuple[dict[str, Any], CloudEvent | None]:
        tid = params["tenant_id"]
        if tid not in self._tenants:
            raise PortalError("ERR_NOT_FOUND", f"Tenant '{tid}' not found.", status_code=404)
        iid = f"genie-{tid}-{params['name']}"
        if iid in self._genie_instances:
            raise PortalError("ERR_CONFLICT", f"Genie instance '{iid}' already exists.", status_code=409)
        record = {
            "instance_id": iid,
            "tenant_id": tid,
            "name": params["name"],
            "mode": "read-only",
            "allowed_tables": list(params["allowed_tables"]),
            "ai_model_route": params["ai_model_route"],
            "max_rows": params.get("max_rows", 1000),
            "query_timeout_seconds": params.get("query_timeout_seconds", 30),
            "endpoint": f"/mcp/dataspace/{params['name']}",
            "status": "active",
        }
        if dry_run:
            return {"dry_run": True, "would_provision": record}, None
        self._genie_instances[iid] = record
        ev = self._emit_event(spec, principal, f"genie/{iid}", tid, record)
        return {"instance": record, "event": ev.to_dict()}, ev

    def _op_genie_revoke(
        self, spec: CapabilitySpec, params: dict[str, Any], principal: Principal, dry_run: bool
    ) -> tuple[dict[str, Any], CloudEvent | None]:
        iid = params["instance_id"]
        tid = params["tenant_id"]
        inst = self._genie_instances.get(iid)
        if not inst or inst["tenant_id"] != tid:
            raise PortalError("ERR_NOT_FOUND", f"Genie instance '{iid}' not found for tenant '{tid}'.", status_code=404)
        if dry_run:
            return {"dry_run": True, "would_revoke": iid, "tenant_id": tid}, None
        removed = self._genie_instances.pop(iid)
        removed["status"] = "revoked"
        ev = self._emit_event(spec, principal, f"genie/{iid}", tid, removed)
        return {"revoked": removed, "event": ev.to_dict()}, ev

    def _op_ai_agent_list(
        self, spec: CapabilitySpec, params: dict[str, Any], principal: Principal, dry_run: bool
    ) -> tuple[dict[str, Any], CloudEvent | None]:
        items = self._visible_tenant_filter(
            principal, list(self._ai_agents.values()), params.get("tenant_id")
        )
        return {"agents": items, "count": len(items)}, None

    def _op_ai_agent_register(
        self, spec: CapabilitySpec, params: dict[str, Any], principal: Principal, dry_run: bool
    ) -> tuple[dict[str, Any], CloudEvent | None]:
        tid = params["tenant_id"]
        if tid not in self._tenants:
            raise PortalError("ERR_NOT_FOUND", f"Tenant '{tid}' not found.", status_code=404)
        aid = f"agent-{tid}-{params['name']}"
        if aid in self._ai_agents:
            raise PortalError("ERR_CONFLICT", f"AI agent '{aid}' already exists.", status_code=409)
        access_level = params.get("access_level", "read-only")
        approval_status = "approved" if access_level == "read-only" else "pending-security-review"
        record = {
            "agent_id": aid,
            "tenant_id": tid,
            "name": params["name"],
            "ai_route": params["ai_route"],
            "permitted_tools": list(params["permitted_tools"]),
            "access_level": access_level,
            "approval_status": approval_status,
        }
        if dry_run:
            return {"dry_run": True, "would_register": record}, None
        self._ai_agents[aid] = record
        ev = self._emit_event(spec, principal, f"agent/{aid}", tid, record)
        return {"agent": record, "event": ev.to_dict()}, ev

    def _op_golden_path_list(
        self, spec: CapabilitySpec, params: dict[str, Any], principal: Principal, dry_run: bool
    ) -> tuple[dict[str, Any], CloudEvent | None]:
        return {"golden_paths": list(self._golden_paths), "count": len(self._golden_paths)}, None

    def _op_golden_path_execute(
        self, spec: CapabilitySpec, params: dict[str, Any], principal: Principal, dry_run: bool
    ) -> tuple[dict[str, Any], CloudEvent | None]:
        tpl_id = params["template_id"]
        tid = params["tenant_id"]
        if not any(g["template_id"] == tpl_id for g in self._golden_paths):
            raise PortalError("ERR_NOT_FOUND", f"Golden Path '{tpl_id}' not found.", status_code=404)
        execution = {
            "execution_id": f"gp-{uuid.uuid4().hex[:8]}",
            "template_id": tpl_id,
            "tenant_id": tid,
            "service_name": params["service_name"],
            "repository": params.get("repository", f"{tid}-{params['service_name']}"),
            "status": "queued",
            "requested_by": principal.actor,
        }
        if dry_run:
            return {"dry_run": True, "would_execute": execution}, None
        ev = self._emit_event(spec, principal, f"golden-path/{tpl_id}", tid, execution)
        return {"execution": execution, "event": ev.to_dict()}, ev

    def _op_preview_list(
        self, spec: CapabilitySpec, params: dict[str, Any], principal: Principal, dry_run: bool
    ) -> tuple[dict[str, Any], CloudEvent | None]:
        items = self._visible_tenant_filter(
            principal, list(self._previews.values()), params.get("tenant_id")
        )
        return {"previews": items, "count": len(items)}, None

    def _op_preview_create(
        self, spec: CapabilitySpec, params: dict[str, Any], principal: Principal, dry_run: bool
    ) -> tuple[dict[str, Any], CloudEvent | None]:
        tid = params["tenant_id"]
        if tid not in self._tenants:
            raise PortalError("ERR_NOT_FOUND", f"Tenant '{tid}' not found.", status_code=404)
        pr_num = params["pr_number"]
        pid = f"prv-{tid}-{pr_num}"
        if pid in self._previews:
            raise PortalError("ERR_CONFLICT", f"Preview '{pid}' already exists.", status_code=409)
        record = {
            "preview_id": pid,
            "tenant_id": tid,
            "repository": params["repository"],
            "pr_number": pr_num,
            "ttl_hours": params.get("ttl_hours", 24),
            "namespace": f"tenant-{tid}-pr-{pr_num}",
            "status": "provisioning",
        }
        if dry_run:
            return {"dry_run": True, "would_create": record}, None
        self._previews[pid] = record
        ev = self._emit_event(spec, principal, f"preview/{pid}", tid, record)
        return {"preview": record, "event": ev.to_dict()}, ev

    def _op_preview_destroy(
        self, spec: CapabilitySpec, params: dict[str, Any], principal: Principal, dry_run: bool
    ) -> tuple[dict[str, Any], CloudEvent | None]:
        pid = params["preview_id"]
        tid = params["tenant_id"]
        prv = self._previews.get(pid)
        if not prv or prv["tenant_id"] != tid:
            raise PortalError("ERR_NOT_FOUND", f"Preview '{pid}' not found for tenant '{tid}'.", status_code=404)
        if dry_run:
            return {"dry_run": True, "would_destroy": pid, "tenant_id": tid}, None
        removed = self._previews.pop(pid)
        removed["status"] = "destroyed"
        ev = self._emit_event(spec, principal, f"preview/{pid}", tid, removed)
        return {"destroyed": removed, "event": ev.to_dict()}, ev

    def _op_finops_scorecard_get(
        self, spec: CapabilitySpec, params: dict[str, Any], principal: Principal, dry_run: bool
    ) -> tuple[dict[str, Any], CloudEvent | None]:
        tid = params["tenant_id"]
        if tid not in self._tenants:
            raise PortalError("ERR_NOT_FOUND", f"Tenant '{tid}' not found.", status_code=404)
        return {
            "tenant_id": tid,
            "currency": "USD",
            "mtd_spend": 412.50,
            "monthly_budget": 1000.00,
            "forecast_month_end": 580.00,
            "breakdown": {
                "compute": 190.00,
                "ai_gateway": 122.50,
                "lakehouse_trino": 75.00,
                "kafka_streaming": 25.00,
            },
            "utilization_pct": 41.25,
        }, None

    def _op_finops_anomalies_list(
        self, spec: CapabilitySpec, params: dict[str, Any], principal: Principal, dry_run: bool
    ) -> tuple[dict[str, Any], CloudEvent | None]:
        anomalies = [
            {
                "anomaly_id": "fin-anom-001",
                "tenant_id": "example",
                "service": "ai_gateway",
                "delta_pct": 34.5,
                "severity": "medium",
                "status": "open",
            }
        ]
        items = self._visible_tenant_filter(principal, anomalies, params.get("tenant_id"))
        return {"anomalies": items, "count": len(items)}, None

    def _op_security_posture_get(
        self, spec: CapabilitySpec, params: dict[str, Any], principal: Principal, dry_run: bool
    ) -> tuple[dict[str, Any], CloudEvent | None]:
        tid = params["tenant_id"]
        if tid not in self._tenants:
            raise PortalError("ERR_NOT_FOUND", f"Tenant '{tid}' not found.", status_code=404)
        findings = [f for f in self._security_findings.values() if f["tenant_id"] == tid]
        return {
            "tenant_id": tid,
            "signed_images_enforced": True,
            "sbom_attestation_verified": True,
            "open_findings": sum(1 for f in findings if f["status"] != "verified"),
            "control_pass_rate_pct": 96.4,
        }, None

    def _op_security_findings_list(
        self, spec: CapabilitySpec, params: dict[str, Any], principal: Principal, dry_run: bool
    ) -> tuple[dict[str, Any], CloudEvent | None]:
        items = self._visible_tenant_filter(
            principal, list(self._security_findings.values()), params.get("tenant_id")
        )
        sev = params.get("severity")
        if sev:
            items = [f for f in items if f["severity"] == sev]
        return {"findings": items, "count": len(items)}, None

    def _op_security_finding_triage(
        self, spec: CapabilitySpec, params: dict[str, Any], principal: Principal, dry_run: bool
    ) -> tuple[dict[str, Any], CloudEvent | None]:
        fid = params["finding_id"]
        tid = params["tenant_id"]
        finding = self._security_findings.get(fid)
        if not finding or finding["tenant_id"] != tid:
            raise PortalError("ERR_NOT_FOUND", f"Security finding '{fid}' not found for tenant '{tid}'.", status_code=404)
        updated = dict(finding)
        updated["status"] = params["status"]
        if "assignee" in params:
            updated["assignee"] = params["assignee"]
        if "note" in params:
            updated["note"] = params["note"]
        if dry_run:
            return {"dry_run": True, "would_update": updated}, None
        self._security_findings[fid] = updated
        ev = self._emit_event(spec, principal, f"security-finding/{fid}", tid, updated)
        return {"finding": updated, "event": ev.to_dict()}, ev

    def _op_deployment_list(
        self, spec: CapabilitySpec, params: dict[str, Any], principal: Principal, dry_run: bool
    ) -> tuple[dict[str, Any], CloudEvent | None]:
        items = self._visible_tenant_filter(
            principal, list(self._deployments.values()), params.get("tenant_id")
        )
        return {"deployments": items, "count": len(items)}, None

    def _op_deployment_rollback(
        self, spec: CapabilitySpec, params: dict[str, Any], principal: Principal, dry_run: bool
    ) -> tuple[dict[str, Any], CloudEvent | None]:
        did = params["deployment_id"]
        tid = params["tenant_id"]
        dep = self._deployments.get(did)
        if not dep or dep["tenant_id"] != tid:
            raise PortalError("ERR_NOT_FOUND", f"Deployment '{did}' not found for tenant '{tid}'.", status_code=404)
        updated = dict(dep)
        updated["previous_revision"] = dep["revision"]
        updated["revision"] = params["target_revision"]
        updated["rollback_reason"] = params["reason"]
        updated["sync_status"] = "RollbackQueued"
        if dry_run:
            return {"dry_run": True, "would_rollback": updated}, None
        self._deployments[did] = updated
        ev = self._emit_event(spec, principal, f"deployment/{did}/rollback", tid, updated)
        return {"deployment": updated, "event": ev.to_dict()}, ev

    def _op_incident_list(
        self, spec: CapabilitySpec, params: dict[str, Any], principal: Principal, dry_run: bool
    ) -> tuple[dict[str, Any], CloudEvent | None]:
        items = self._visible_tenant_filter(principal, self._incidents, params.get("tenant_id"))
        return {"incidents": items, "count": len(items)}, None

    def _op_dr_drill_list(
        self, spec: CapabilitySpec, params: dict[str, Any], principal: Principal, dry_run: bool
    ) -> tuple[dict[str, Any], CloudEvent | None]:
        tid = params.get("tenant_id")
        items = list(self._dr_drills.values())
        if tid is not None:
            self._enforce_tenant_access(principal, tid)
            items = [d for d in items if d.get("tenant_id") == tid]
        elif not principal.is_platform_admin:
            items = [
                d
                for d in items
                if d.get("tenant_id") is None or d.get("tenant_id") in principal.allowed_tenants
            ]
        return {"drills": items, "count": len(items)}, None

    def _op_dr_drill_trigger(
        self, spec: CapabilitySpec, params: dict[str, Any], principal: Principal, dry_run: bool
    ) -> tuple[dict[str, Any], CloudEvent | None]:
        scope = params["scope"]
        tid = params.get("tenant_id")
        if scope == "platform-control-plane" and not principal.is_platform_admin:
            raise PortalError(
                "ERR_FORBIDDEN_ROLE",
                "Only platform-admin principals may trigger platform-control-plane DR drills.",
                status_code=403,
            )
        if tid is not None:
            self._enforce_tenant_access(principal, tid)
        drill_id = f"dr-{uuid.uuid4().hex[:8]}"
        record = {
            "drill_id": drill_id,
            "scope": scope,
            "tenant_id": tid,
            "status": "running",
            "rto_target_minutes": params.get("rto_target_minutes", 30),
            "rto_actual_minutes": None,
            "rpo_verified": False,
            "triggered_by": principal.actor,
            "triggered_at": _utc_now(),
        }
        if dry_run:
            return {"dry_run": True, "would_trigger": record}, None
        self._dr_drills[drill_id] = record
        ev = self._emit_event(spec, principal, f"dr-drill/{drill_id}", None, record)
        return {"drill": record, "event": ev.to_dict()}, ev

    def _op_dr_drill_get(
        self, spec: CapabilitySpec, params: dict[str, Any], principal: Principal, dry_run: bool
    ) -> tuple[dict[str, Any], CloudEvent | None]:
        did = params["drill_id"]
        drill = self._dr_drills.get(did)
        if not drill:
            raise PortalError("ERR_NOT_FOUND", f"DR drill '{did}' not found.", status_code=404)
        if drill.get("tenant_id") is not None:
            self._enforce_tenant_access(principal, drill["tenant_id"])
        return {"drill": drill}, None

    def _op_database_list(
        self, spec: CapabilitySpec, params: dict[str, Any], principal: Principal, dry_run: bool
    ) -> tuple[dict[str, Any], CloudEvent | None]:
        items = self._visible_tenant_filter(
            principal, list(self._databases.values()), params.get("tenant_id")
        )
        engine = params.get("engine")
        if engine:
            items = [db for db in items if db["engine"] == engine]
        return {"databases": items, "count": len(items)}, None

    def _op_database_provision(
        self, spec: CapabilitySpec, params: dict[str, Any], principal: Principal, dry_run: bool
    ) -> tuple[dict[str, Any], CloudEvent | None]:
        tid = params["tenant_id"]
        engine = params["engine"]
        db_name = params["name"]
        tier = params["tier"]
        storage_gb = int(params["storage_gb"])
        pgvector_enabled = (
            bool(params.get("pgvector_enabled", True))
            if engine == "postgres-pgvector"
            else False
        )
        backup_enabled = bool(params.get("backup_enabled", True))
        backup_retention_days = int(params.get("backup_retention_days", 30))

        for existing in self._databases.values():
            if existing["tenant_id"] == tid and existing["name"] == db_name:
                raise PortalError(
                    "ERR_CONFLICT",
                    f"Database '{db_name}' already exists in tenant '{tid}'.",
                    status_code=409,
                )

        endpoint_map = {
            "postgres-pgvector": f"tenant-{tid}-{db_name}-rw.tenant-{tid}.svc.cluster.local:5432",
            "valkey": f"tenant-{tid}-{db_name}.tenant-{tid}.svc.cluster.local:6379",
            "ferretdb": f"tenant-{tid}-{db_name}.tenant-{tid}.svc.cluster.local:27017",
            "qdrant": "https://qdrant.platform-databases.svc.cluster.local:6333",
        }
        bucket_prefix = "cnpg" if engine == "postgres-pgvector" else engine
        database_id = f"db-{tid}-{uuid.uuid4().hex[:6]}"
        record = {
            "database_id": database_id,
            "tenant_id": tid,
            "name": db_name,
            "engine": engine,
            "tier": tier,
            "storage_gb": storage_gb,
            "pgvector_enabled": pgvector_enabled,
            "backup_enabled": backup_enabled,
            "backup_retention_days": backup_retention_days,
            "backup_bucket": f"s3://tenant-{tid}-backups/{bucket_prefix}",
            "endpoint": endpoint_map[engine],
            "tls_enforced": True,
            "status": "provisioning",
            "created_by": principal.actor,
            "created_at": _utc_now(),
        }
        if dry_run:
            return {
                "dry_run": True,
                "would_provision": record,
                "kafka_topic": resolve_kafka_topic(spec.kafka_topic_pattern or "", tid),
            }, None
        self._databases[database_id] = record
        ev = self._emit_event(spec, principal, f"database/{database_id}", tid, record)
        return {"database": record, "event": ev.to_dict()}, ev

    def _op_database_backup(
        self, spec: CapabilitySpec, params: dict[str, Any], principal: Principal, dry_run: bool
    ) -> tuple[dict[str, Any], CloudEvent | None]:
        db_id = params["database_id"]
        tid = params["tenant_id"]
        db = self._databases.get(db_id)
        if not db or db["tenant_id"] != tid:
            raise PortalError(
                "ERR_NOT_FOUND",
                f"Database '{db_id}' not found for tenant '{tid}'.",
                status_code=404,
            )
        target_bucket = params.get("target_bucket") or db["backup_bucket"]
        expected_prefix = f"s3://tenant-{tid}-"
        if not target_bucket.startswith(expected_prefix):
            raise PortalError(
                "ERR_FORBIDDEN_TENANT",
                f"Backup target bucket '{target_bucket}' must stay within tenant prefix '{expected_prefix}'.",
                status_code=403,
            )
        backup_id = f"bkp-{db_id}-{uuid.uuid4().hex[:6]}"
        record = {
            "backup_id": backup_id,
            "database_id": db_id,
            "tenant_id": tid,
            "engine": db["engine"],
            "target_bucket": target_bucket,
            "encryption": "AES256",
            "reason": params.get("reason", "on-demand snapshot"),
            "status": "running",
            "triggered_by": principal.actor,
            "triggered_at": _utc_now(),
        }
        if dry_run:
            return {
                "dry_run": True,
                "would_backup": record,
                "kafka_topic": resolve_kafka_topic(spec.kafka_topic_pattern or "", tid),
            }, None
        self._database_backups[backup_id] = record
        ev = self._emit_event(spec, principal, f"database/{db_id}/backup/{backup_id}", tid, record)
        return {"backup": record, "event": ev.to_dict()}, ev

    def _op_database_delete(
        self, spec: CapabilitySpec, params: dict[str, Any], principal: Principal, dry_run: bool
    ) -> tuple[dict[str, Any], CloudEvent | None]:
        db_id = params["database_id"]
        tid = params["tenant_id"]
        approved_by = params["approved_by"].strip()
        if approved_by.lower() == principal.actor.strip().lower():
            raise PortalError(
                "ERR_SEPARATION_OF_DUTIES",
                "Caller cannot self-approve destructive database deletion; a different approver is required.",
                status_code=403,
            )
        db = self._databases.get(db_id)
        if not db or db["tenant_id"] != tid:
            raise PortalError(
                "ERR_NOT_FOUND",
                f"Database '{db_id}' not found for tenant '{tid}'.",
                status_code=404,
            )
        decommissioned = dict(db)
        decommissioned["status"] = "decommissioned"
        decommissioned["approved_by"] = approved_by
        decommissioned["deleted_by"] = principal.actor
        decommissioned["delete_reason"] = params["reason"]
        decommissioned["deleted_at"] = _utc_now()
        if dry_run:
            return {
                "dry_run": True,
                "would_delete": decommissioned,
                "kafka_topic": resolve_kafka_topic(spec.kafka_topic_pattern or "", tid),
            }, None
        self._databases.pop(db_id)
        ev = self._emit_event(spec, principal, f"database/{db_id}", tid, decommissioned)
        return {"deleted": decommissioned, "event": ev.to_dict()}, ev
