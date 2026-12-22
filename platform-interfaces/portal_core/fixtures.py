"""Seed fixtures for the default in-memory Developer Portal state repository."""

from __future__ import annotations

from typing import Any


def build_seed_state() -> dict[str, Any]:
    """Return a fresh copy of the default seeded Portal state collections."""
    tenants = {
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
    access_requests = {
        "apr-001": {
            "approval_id": "apr-001",
            "tenant_id": "example",
            "requester": "dev-alice@example.internal",
            "resource": "data-product/example-orders",
            "status": "pending",
            "reason": "Analytics read-only access for quarterly reporting",
        }
    }
    api_registrations = {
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
    event_exposures = {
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
    data_products = {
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
    ai_routes = {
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
    genie_instances = {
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
    ai_agents = {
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
    golden_paths = [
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
    previews = {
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
    security_findings = {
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
    deployments = {
        "dep-example-api": {
            "deployment_id": "dep-example-api",
            "tenant_id": "example",
            "workload": "sample-api",
            "revision": "4356fa2",
            "sync_status": "Synced",
            "health": "Healthy",
        }
    }
    incidents = [
        {
            "incident_id": "inc-101",
            "tenant_id": "example",
            "severity": "low",
            "title": "Elevated Trino query queue wait time",
            "status": "resolved",
        }
    ]
    dr_drills = {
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
    databases = {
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
    database_backups = {}

    return {
        "tenants": tenants,
        "access_requests": access_requests,
        "api_registrations": api_registrations,
        "event_exposures": event_exposures,
        "data_products": data_products,
        "ai_routes": ai_routes,
        "genie_instances": genie_instances,
        "ai_agents": ai_agents,
        "golden_paths": golden_paths,
        "previews": previews,
        "security_findings": security_findings,
        "deployments": deployments,
        "incidents": incidents,
        "dr_drills": dr_drills,
        "databases": databases,
        "database_backups": database_backups,
    }
