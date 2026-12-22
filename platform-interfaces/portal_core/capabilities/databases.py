"""Sovereign Operational Databases capability specs (CNPG+pgvector, Valkey, FerretDB, Qdrant)."""

from __future__ import annotations

from .common import (
    ALL_ROLES,
    RESOURCE_ID_SCHEMA,
    ROLES_TENANT_ADMINS,
    TENANT_ID_SCHEMA,
    CapabilitySpec,
    _obj,
)

DATABASE_CAPABILITIES: tuple[CapabilitySpec, ...] = (
    # ------------------------------------------------------------------
    # 9. Sovereign Operational Databases (CNPG+pgvector, Valkey, FerretDB, Qdrant)
    # ------------------------------------------------------------------
    CapabilitySpec(
        operation_id="database_list",
        hive_module="Build",
        hive_ui_routes=("/databases", "/catalog?kind=Database"),
        domain="database",
        method="GET",
        path="/api/v1/portal/databases",
        cli_group="database",
        cli_command="list",
        mcp_tool="portal_database_list",
        summary="List tenant operational databases",
        description=(
            "Lists provisioned tenant databases across CloudNativePG (postgres-pgvector), "
            "Valkey, FerretDB, and Qdrant with status, tier, storage, and backup metadata."
        ),
        read_only=True,
        allowed_roles=ALL_ROLES,
        input_schema=_obj(
            {
                "tenant_id": TENANT_ID_SCHEMA,
                "engine": {
                    "type": "string",
                    "enum": ["postgres-pgvector", "valkey", "ferretdb", "qdrant"],
                    "description": "Optional database engine filter.",
                },
            }
        ),
    ),
    CapabilitySpec(
        operation_id="database_provision",
        hive_module="Build",
        hive_ui_routes=("/databases/new", "/create/templates/database"),
        domain="database",
        method="POST",
        path="/api/v1/portal/databases",
        cli_group="database",
        cli_command="provision",
        mcp_tool="portal_database_provision",
        summary="Provision a tenant database instance",
        description=(
            "Provisions an isolated tenant database (postgres-pgvector, valkey, ferretdb, or qdrant) "
            "with TLS, resource guardrails, and S3/MinIO backup configuration; supports --dry-run."
        ),
        read_only=False,
        allowed_roles=ROLES_TENANT_ADMINS,
        destructive=False,
        idempotent=False,
        event_type="io.sovereign.platform.portal.database.provisioned.v1",
        kafka_topic_pattern="{tenant_id}.portal.database.events.v1",
        input_schema=_obj(
            {
                "tenant_id": TENANT_ID_SCHEMA,
                "name": RESOURCE_ID_SCHEMA,
                "engine": {
                    "type": "string",
                    "enum": ["postgres-pgvector", "valkey", "ferretdb", "qdrant"],
                    "description": "Database engine to provision.",
                },
                "tier": {
                    "type": "string",
                    "enum": ["sandbox", "standard", "production"],
                    "description": "Resource and HA tier.",
                },
                "storage_gb": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 10000,
                    "description": "Persistent storage allocation in GiB.",
                },
                "pgvector_enabled": {
                    "type": "boolean",
                    "description": "Enable pgvector extension (applicable to postgres-pgvector).",
                },
                "backup_enabled": {
                    "type": "boolean",
                    "description": "Enable automated Barman/S3 backups to tenant MinIO bucket.",
                },
                "backup_retention_days": {
                    "type": "integer",
                    "minimum": 7,
                    "maximum": 365,
                    "description": "Backup retention window in days.",
                },
            },
            required=["tenant_id", "name", "engine", "tier", "storage_gb"],
        ),
    ),
    CapabilitySpec(
        operation_id="database_backup",
        hive_module="Operate",
        hive_ui_routes=("/databases/{id}/backups",),
        domain="database",
        method="POST",
        path="/api/v1/portal/databases/{database_id}/backup",
        cli_group="database",
        cli_command="backup",
        mcp_tool="portal_database_backup",
        summary="Trigger on-demand tenant database backup",
        description=(
            "Triggers an immediate encrypted backup or snapshot of a tenant database to its "
            "isolated S3/MinIO backup bucket; supports --dry-run."
        ),
        read_only=False,
        allowed_roles=ROLES_TENANT_ADMINS,
        destructive=False,
        idempotent=False,
        event_type="io.sovereign.platform.portal.database.backup_triggered.v1",
        kafka_topic_pattern="{tenant_id}.portal.database.events.v1",
        input_schema=_obj(
            {
                "database_id": RESOURCE_ID_SCHEMA,
                "tenant_id": TENANT_ID_SCHEMA,
                "target_bucket": {
                    "type": "string",
                    "pattern": "^s3://[a-z0-9][a-z0-9.-]{1,61}[a-z0-9](/[a-zA-Z0-9._/-]*)?$",
                    "description": "Optional tenant S3/MinIO backup URI override.",
                },
                "reason": {
                    "type": "string",
                    "minLength": 3,
                    "maxLength": 256,
                    "description": "Optional operator reason for on-demand snapshot.",
                },
            },
            required=["database_id", "tenant_id"],
        ),
    ),
    CapabilitySpec(
        operation_id="database_delete",
        hive_module="Operate",
        hive_ui_routes=("/databases/{id}/settings",),
        domain="database",
        method="DELETE",
        path="/api/v1/portal/databases/{database_id}",
        cli_group="database",
        cli_command="delete",
        mcp_tool="portal_database_delete",
        summary="Decommission a tenant database instance",
        description=(
            "Destructively decommissions a tenant database instance. Enforces separation-of-duties "
            "approval (approved_by must differ from the requesting actor) and supports --dry-run."
        ),
        read_only=False,
        allowed_roles=ROLES_TENANT_ADMINS,
        destructive=True,
        idempotent=True,
        event_type="io.sovereign.platform.portal.database.deleted.v1",
        kafka_topic_pattern="{tenant_id}.portal.database.events.v1",
        input_schema=_obj(
            {
                "database_id": RESOURCE_ID_SCHEMA,
                "tenant_id": TENANT_ID_SCHEMA,
                "approved_by": {
                    "type": "string",
                    "minLength": 3,
                    "maxLength": 128,
                    "description": "Peer/lead approver identity (must differ from caller for separation of duties).",
                },
                "reason": {
                    "type": "string",
                    "minLength": 3,
                    "maxLength": 256,
                    "description": "Audit reason for decommissioning the database.",
                },
            },
            required=["database_id", "tenant_id", "approved_by", "reason"],
        ),
    ),
)
