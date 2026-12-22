"""Health, Workspace, Tenant, Quota, and Governance capability handlers."""

from __future__ import annotations

from typing import Any

from ..models import CloudEvent, PortalError, Principal, resolve_kafka_topic
from ..registry import CAPABILITIES_BY_ID, CapabilitySpec
from .common import utc_now as _utc_now


class TenantHandlersMixin:
    """Mixin providing health, workspace, tenant, and governance operation handlers."""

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

