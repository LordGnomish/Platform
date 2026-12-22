"""Build (Golden Paths, Previews), FinOps, Operate, and DR capability handlers."""

from __future__ import annotations

import uuid
from typing import Any

from ..models import CloudEvent, PortalError, Principal, resolve_kafka_topic
from ..registry import CapabilitySpec
from .common import utc_now as _utc_now


class OpsHandlersMixin:
    """Mixin providing build, FinOps, deployment, incident, and DR operation handlers."""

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

