"""Security posture and vulnerability findings capability handlers."""

from __future__ import annotations

from typing import Any

from ..models import CloudEvent, PortalError, Principal, resolve_kafka_topic
from ..registry import CapabilitySpec
from .common import utc_now as _utc_now


class SecurityHandlersMixin:
    """Mixin providing security posture and findings triage operation handlers."""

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

