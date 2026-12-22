"""Protocol boundaries for Portal state repositories and Event Gateway publishers.

Defining structural Protocol interfaces allows PortalStore to run against the
default in-memory repository in CI/local mode and swap cleanly to real
Kubernetes / ArgoCD / CloudNativePG / Strimzi executors without changing
capability handlers.
"""

from __future__ import annotations

import threading
from typing import Any, Protocol, runtime_checkable

from .fixtures import build_seed_state
from .models import CloudEvent


@runtime_checkable
class EventGatewayPublisher(Protocol):
    """Interface for dispatching CloudEvents 1.0 envelopes to Event Gateway / Strimzi Kafka."""

    def publish(self, event: CloudEvent) -> None: ...

    def list_events(self, tenant_id: str | None = None) -> list[dict[str, Any]]: ...

    def is_connected(self) -> bool: ...


@runtime_checkable
class TenantRepository(Protocol):
    """Repository boundary for tenant lifecycle and quota state."""

    tenants: dict[str, dict[str, Any]]
    access_requests: dict[str, dict[str, Any]]

    def list_tenants(self) -> list[dict[str, Any]]: ...

    def get_tenant(self, tenant_id: str) -> dict[str, Any] | None: ...

    def put_tenant(self, tenant_id: str, record: dict[str, Any]) -> None: ...


@runtime_checkable
class DatabaseRepository(Protocol):
    """Repository boundary for sovereign operational database instances and backups."""

    databases: dict[str, dict[str, Any]]
    database_backups: dict[str, dict[str, Any]]

    def list_databases(self) -> list[dict[str, Any]]: ...

    def get_database(self, database_id: str) -> dict[str, Any] | None: ...

    def put_database(self, database_id: str, record: dict[str, Any]) -> None: ...

    def put_backup(self, backup_id: str, record: dict[str, Any]) -> None: ...


@runtime_checkable
class WorkloadRepository(Protocol):
    """Repository boundary for deployments, ephemeral previews, and golden paths."""

    golden_paths: list[dict[str, Any]]
    previews: dict[str, dict[str, Any]]
    deployments: dict[str, dict[str, Any]]

    def list_deployments(self) -> list[dict[str, Any]]: ...

    def get_deployment(self, deployment_id: str) -> dict[str, Any] | None: ...

    def list_previews(self) -> list[dict[str, Any]]: ...

    def get_preview(self, preview_id: str) -> dict[str, Any] | None: ...

    def put_preview(self, preview_id: str, record: dict[str, Any]) -> None: ...


@runtime_checkable
class StateRepository(TenantRepository, DatabaseRepository, WorkloadRepository, Protocol):
    """Unified Portal state repository Protocol composed of domain repository boundaries."""

    api_registrations: dict[str, dict[str, Any]]
    event_exposures: dict[str, dict[str, Any]]
    data_products: dict[str, dict[str, Any]]
    ai_routes: dict[str, dict[str, Any]]
    genie_instances: dict[str, dict[str, Any]]
    ai_agents: dict[str, dict[str, Any]]
    security_findings: dict[str, dict[str, Any]]
    incidents: list[dict[str, Any]]
    dr_drills: dict[str, dict[str, Any]]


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


class InMemoryStateRepository:
    """Default in-memory implementation of StateRepository seeded from fixtures."""

    def __init__(self) -> None:
        seed = build_seed_state()
        self.tenants: dict[str, dict[str, Any]] = seed["tenants"]
        self.access_requests: dict[str, dict[str, Any]] = seed["access_requests"]
        self.api_registrations: dict[str, dict[str, Any]] = seed["api_registrations"]
        self.event_exposures: dict[str, dict[str, Any]] = seed["event_exposures"]
        self.data_products: dict[str, dict[str, Any]] = seed["data_products"]
        self.ai_routes: dict[str, dict[str, Any]] = seed["ai_routes"]
        self.genie_instances: dict[str, dict[str, Any]] = seed["genie_instances"]
        self.ai_agents: dict[str, dict[str, Any]] = seed["ai_agents"]
        self.golden_paths: list[dict[str, Any]] = seed["golden_paths"]
        self.previews: dict[str, dict[str, Any]] = seed["previews"]
        self.security_findings: dict[str, dict[str, Any]] = seed["security_findings"]
        self.deployments: dict[str, dict[str, Any]] = seed["deployments"]
        self.incidents: list[dict[str, Any]] = seed["incidents"]
        self.dr_drills: dict[str, dict[str, Any]] = seed["dr_drills"]
        self.databases: dict[str, dict[str, Any]] = seed["databases"]
        self.database_backups: dict[str, dict[str, Any]] = seed["database_backups"]

    def list_tenants(self) -> list[dict[str, Any]]:
        return list(self.tenants.values())

    def get_tenant(self, tenant_id: str) -> dict[str, Any] | None:
        return self.tenants.get(tenant_id)

    def put_tenant(self, tenant_id: str, record: dict[str, Any]) -> None:
        self.tenants[tenant_id] = record

    def list_databases(self) -> list[dict[str, Any]]:
        return list(self.databases.values())

    def get_database(self, database_id: str) -> dict[str, Any] | None:
        return self.databases.get(database_id)

    def put_database(self, database_id: str, record: dict[str, Any]) -> None:
        self.databases[database_id] = record

    def put_backup(self, backup_id: str, record: dict[str, Any]) -> None:
        self.database_backups[backup_id] = record

    def list_deployments(self) -> list[dict[str, Any]]:
        return list(self.deployments.values())

    def get_deployment(self, deployment_id: str) -> dict[str, Any] | None:
        return self.deployments.get(deployment_id)

    def list_previews(self) -> list[dict[str, Any]]:
        return list(self.previews.values())

    def get_preview(self, preview_id: str) -> dict[str, Any] | None:
        return self.previews.get(preview_id)

    def put_preview(self, preview_id: str, record: dict[str, Any]) -> None:
        self.previews[preview_id] = record


__all__ = [
    "DatabaseRepository",
    "EventGatewayPublisher",
    "InMemoryEventGatewayPublisher",
    "InMemoryStateRepository",
    "StateRepository",
    "TenantRepository",
    "WorkloadRepository",
]
