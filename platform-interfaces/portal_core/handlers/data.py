"""Discover (Catalog, API/Event Gateway) and Data Products capability handlers."""

from __future__ import annotations

import uuid
from typing import Any

from ..models import CloudEvent, PortalError, Principal, resolve_kafka_topic
from ..registry import CapabilitySpec
from .common import utc_now as _utc_now


class DataHandlersMixin:
    """Mixin providing catalog, API/event gateway, and data product operation handlers."""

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

