"""Sovereign Operational Databases capability handlers (CNPG+pgvector, Valkey, FerretDB, Qdrant)."""

from __future__ import annotations

import uuid
from typing import Any

from ..models import CloudEvent, PortalError, Principal, resolve_kafka_topic
from ..registry import CapabilitySpec
from .common import utc_now as _utc_now


class DatabaseHandlersMixin:
    """Mixin providing sovereign operational database lifecycle handlers."""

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

