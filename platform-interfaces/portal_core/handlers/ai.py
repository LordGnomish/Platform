"""AI Gateway, Guardrails, Genie MCP Factory, and AI Agent capability handlers."""

from __future__ import annotations

import uuid
from typing import Any

from ..models import CloudEvent, PortalError, Principal, resolve_kafka_topic
from ..registry import CapabilitySpec
from .common import utc_now as _utc_now


class AiHandlersMixin:
    """Mixin providing AI gateway, Genie read-only MCP, and AI agent operation handlers."""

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

