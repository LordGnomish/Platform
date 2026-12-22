"""Single-source-of-truth capability registry for UI (HIVE), Core API, CLI, and MCP.

Every Developer Portal capability is declared once here and drives:
  1. OpenAPI 3.1.0 specification generation (API Gateway / Kong OSS routes)
  2. CloudEvents 1.0 Event Gateway & Strimzi Kafka topic routing for mutations
  3. platform-cli subcommand tree & schema validation
  4. platform-mcp tool definitions & MCP annotations (readOnlyHint/destructiveHint/idempotentHint)
  5. Automated 1:1 parity tests across all surfaces
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

PATH_PARAM_RE = re.compile(r"\{([a-zA-Z0-9_]+)\}")

TENANT_ID_SCHEMA: dict[str, Any] = {
    "type": "string",
    "pattern": "^[a-z][a-z0-9-]{1,30}[a-z0-9]$",
    "description": "Tenant identifier (lowercase DNS-safe slug).",
}

RESOURCE_ID_SCHEMA: dict[str, Any] = {
    "type": "string",
    "pattern": "^[a-zA-Z0-9][a-zA-Z0-9._-]{0,62}$",
    "description": "Resource identifier.",
}


@dataclass(frozen=True)
class CapabilitySpec:
    """Canonical specification of a single Developer Portal capability."""

    operation_id: str
    hive_module: str
    hive_ui_routes: tuple[str, ...]
    domain: str
    method: str
    path: str
    cli_group: str
    cli_command: str
    mcp_tool: str
    summary: str
    description: str
    read_only: bool
    destructive: bool = False
    idempotent: bool = False
    tenant_scoped: bool = True
    event_type: str | None = None
    kafka_topic_pattern: str | None = None
    input_schema: dict[str, Any] = field(
        default_factory=lambda: {"type": "object", "properties": {}, "additionalProperties": False}
    )

    @property
    def path_params(self) -> tuple[str, ...]:
        return tuple(PATH_PARAM_RE.findall(self.path))

    @property
    def mcp_annotations(self) -> dict[str, bool]:
        return {
            "readOnlyHint": self.read_only,
            "destructiveHint": self.destructive,
            "idempotentHint": self.idempotent if not self.read_only else True,
            "openWorldHint": False,
        }


def _obj(
    props: dict[str, Any],
    required: list[str] | None = None,
) -> dict[str, Any]:
    schema: dict[str, Any] = {
        "type": "object",
        "properties": props,
        "additionalProperties": False,
    }
    if required:
        schema["required"] = required
    return schema


CAPABILITY_REGISTRY: tuple[CapabilitySpec, ...] = (
    # ------------------------------------------------------------------
    # 1. Health & Workspace (HIVE: Home, My Workspace, Operate Overview)
    # ------------------------------------------------------------------
    CapabilitySpec(
        operation_id="health_status",
        hive_module="Home & Operate",
        hive_ui_routes=("/home/platform-status", "/health", "/operate/health"),
        domain="health",
        method="GET",
        path="/api/v1/portal/health",
        cli_group="health",
        cli_command="status",
        mcp_tool="portal_health_status",
        summary="Get platform & gateway health status",
        description="Returns Portal API, API Gateway, Event Gateway, Strimzi Kafka, and Lakehouse health.",
        read_only=True,
        tenant_scoped=False,
        input_schema=_obj({}),
    ),
    CapabilitySpec(
        operation_id="workspace_summary_get",
        hive_module="My Workspace",
        hive_ui_routes=("/home/summary", "/workspace/assets", "/workspace/approvals"),
        domain="health",
        method="GET",
        path="/api/v1/portal/workspace/summary",
        cli_group="health",
        cli_command="workspace",
        mcp_tool="portal_workspace_summary",
        summary="Get personal workspace summary",
        description="Returns caller-scoped live counts of tenants, pending approvals, deployments, previews, and alerts.",
        read_only=True,
        tenant_scoped=False,
        input_schema=_obj({}),
    ),
    # ------------------------------------------------------------------
    # 2. Tenants & Governance (HIVE: Govern -> Tenants, Quotas, Approvals)
    # ------------------------------------------------------------------
    CapabilitySpec(
        operation_id="tenant_list",
        hive_module="Govern",
        hive_ui_routes=("/tenants/admin", "/tenants/bu-overview"),
        domain="tenant",
        method="GET",
        path="/api/v1/portal/tenants",
        cli_group="tenant",
        cli_command="list",
        mcp_tool="portal_tenant_list",
        summary="List tenants visible to caller",
        description="Lists tenants scoped to the authenticated principal's RBAC/OIDC grants.",
        read_only=True,
        tenant_scoped=False,
        input_schema=_obj(
            {
                "tier": {
                    "type": "string",
                    "enum": ["sandbox", "standard", "dedicated"],
                    "description": "Optional filter by tenant tier.",
                }
            }
        ),
    ),
    CapabilitySpec(
        operation_id="tenant_get",
        hive_module="Govern",
        hive_ui_routes=("/tenants/admin", "/govern/home"),
        domain="tenant",
        method="GET",
        path="/api/v1/portal/tenants/{tenant_id}",
        cli_group="tenant",
        cli_command="get",
        mcp_tool="portal_tenant_get",
        summary="Get tenant details",
        description="Returns tenant metadata, tier, owners, OIDC group, Kafka/AI/Lakehouse settings.",
        read_only=True,
        tenant_scoped=True,
        input_schema=_obj({"tenant_id": TENANT_ID_SCHEMA}, required=["tenant_id"]),
    ),
    CapabilitySpec(
        operation_id="tenant_create",
        hive_module="Govern",
        hive_ui_routes=("/tenants/admin", "/golden-paths/create-tenant"),
        domain="tenant",
        method="POST",
        path="/api/v1/portal/tenants",
        cli_group="tenant",
        cli_command="create",
        mcp_tool="portal_tenant_create",
        summary="Create a tenant & workspace",
        description="Validates and registers a new isolated tenant workspace, emitting a CloudEvent for GitOps/L1 provisioning.",
        read_only=False,
        destructive=False,
        idempotent=False,
        tenant_scoped=False,
        event_type="io.sovereign.platform.portal.tenant.created.v1",
        kafka_topic_pattern="platform.portal.govern.events.v1",
        input_schema=_obj(
            {
                "tenant_id": TENANT_ID_SCHEMA,
                "tier": {"type": "string", "enum": ["sandbox", "standard", "dedicated"]},
                "owner": {"type": "string", "minLength": 3, "maxLength": 120},
                "cpu_limits": {"type": "string", "pattern": "^[0-9]+(m)?$"},
                "memory_limits": {"type": "string", "pattern": "^[0-9]+(Mi|Gi)$"},
                "tokens_per_minute": {"type": "integer", "minimum": 1000, "maximum": 5000000},
            },
            required=["tenant_id", "tier", "owner"],
        ),
    ),
    CapabilitySpec(
        operation_id="tenant_quota_get",
        hive_module="Govern",
        hive_ui_routes=("/tenants/admin", "/containers/namespaces"),
        domain="tenant",
        method="GET",
        path="/api/v1/portal/tenants/{tenant_id}/quota",
        cli_group="tenant",
        cli_command="quota",
        mcp_tool="portal_tenant_quota_get",
        summary="Get tenant namespace quota summary",
        description="Returns CPU, memory, pod, PVC, Kafka partition, AI token, and Lakehouse storage quota usage.",
        read_only=True,
        tenant_scoped=True,
        input_schema=_obj({"tenant_id": TENANT_ID_SCHEMA}, required=["tenant_id"]),
    ),
    CapabilitySpec(
        operation_id="access_request_list",
        hive_module="Govern",
        hive_ui_routes=("/access-requests", "/approvals"),
        domain="tenant",
        method="GET",
        path="/api/v1/portal/access-requests",
        cli_group="tenant",
        cli_command="access-requests",
        mcp_tool="portal_access_request_list",
        summary="List governance access requests",
        description="Lists pending and resolved access requests scoped to caller permissions.",
        read_only=True,
        tenant_scoped=False,
        input_schema=_obj(
            {
                "tenant_id": TENANT_ID_SCHEMA,
                "status": {"type": "string", "enum": ["pending", "approved", "rejected"]},
            }
        ),
    ),
    CapabilitySpec(
        operation_id="approval_decide",
        hive_module="Govern",
        hive_ui_routes=("/approvals/{id}/decision", "/workspace/approvals"),
        domain="tenant",
        method="POST",
        path="/api/v1/portal/approvals/{approval_id}/decision",
        cli_group="tenant",
        cli_command="decide-approval",
        mcp_tool="portal_approval_decide",
        summary="Approve or reject a governance request",
        description="Records an audited approval decision enforcing separation of duties (approver != requester).",
        read_only=False,
        destructive=False,
        idempotent=False,
        tenant_scoped=False,
        event_type="io.sovereign.platform.portal.approval.decided.v1",
        kafka_topic_pattern="platform.portal.govern.events.v1",
        input_schema=_obj(
            {
                "approval_id": RESOURCE_ID_SCHEMA,
                "decision": {"type": "string", "enum": ["approved", "rejected"]},
                "reason": {"type": "string", "minLength": 3, "maxLength": 500},
            },
            required=["approval_id", "decision", "reason"],
        ),
    ),
    # ------------------------------------------------------------------
    # 3. Discover: Catalog, API Gateway & Event Gateway (HIVE: Discover)
    # ------------------------------------------------------------------
    CapabilitySpec(
        operation_id="catalog_search",
        hive_module="Discover",
        hive_ui_routes=("/discover/overview", "/assets", "/search"),
        domain="discover",
        method="GET",
        path="/api/v1/portal/catalog/assets",
        cli_group="discover",
        cli_command="search",
        mcp_tool="portal_catalog_search",
        summary="Search Discover asset catalog",
        description="Searches services, APIs, data products, event streams, and AI agents across the catalog.",
        read_only=True,
        tenant_scoped=False,
        input_schema=_obj(
            {
                "query": {"type": "string", "maxLength": 120},
                "kind": {
                    "type": "string",
                    "enum": ["service", "api", "data-product", "event-stream", "ai-agent"],
                },
                "tenant_id": TENANT_ID_SCHEMA,
            }
        ),
    ),
    CapabilitySpec(
        operation_id="api_registration_list",
        hive_module="Discover",
        hive_ui_routes=("/api-registrations", "/discover/catalog/api"),
        domain="discover",
        method="GET",
        path="/api/v1/portal/api-gateway/registrations",
        cli_group="discover",
        cli_command="list-apis",
        mcp_tool="portal_api_registration_list",
        summary="List API Gateway registrations",
        description="Lists API routes registered on the Platform API Gateway (Kong OSS) for authorized tenants.",
        read_only=True,
        tenant_scoped=False,
        input_schema=_obj({"tenant_id": TENANT_ID_SCHEMA}),
    ),
    CapabilitySpec(
        operation_id="api_registration_create",
        hive_module="Discover",
        hive_ui_routes=("/api-registrations", "/api-registrations/validate"),
        domain="discover",
        method="POST",
        path="/api/v1/portal/api-gateway/registrations",
        cli_group="discover",
        cli_command="register-api",
        mcp_tool="portal_api_registration_create",
        summary="Register an API on the Platform API Gateway",
        description="Registers a tenant API route with auth mode and rate limit on the API Gateway and emits a CloudEvent.",
        read_only=False,
        destructive=False,
        idempotent=False,
        tenant_scoped=True,
        event_type="io.sovereign.platform.portal.api_gateway.registered.v1",
        kafka_topic_pattern="{tenant_id}.portal.discover.events.v1",
        input_schema=_obj(
            {
                "tenant_id": TENANT_ID_SCHEMA,
                "name": RESOURCE_ID_SCHEMA,
                "base_path": {"type": "string", "pattern": "^/[a-zA-Z0-9/_-]{1,120}$"},
                "upstream_service": {"type": "string", "minLength": 2, "maxLength": 120},
                "auth_mode": {"type": "string", "enum": ["oidc-jwt", "mtls", "api-key"]},
                "rate_limit_rpm": {"type": "integer", "minimum": 10, "maximum": 100000},
            },
            required=["tenant_id", "name", "base_path", "upstream_service", "auth_mode"],
        ),
    ),
    CapabilitySpec(
        operation_id="event_exposure_list",
        hive_module="Discover",
        hive_ui_routes=("/event-gateway/exposures", "/streaming/clusters"),
        domain="discover",
        method="GET",
        path="/api/v1/portal/event-gateway/exposures",
        cli_group="discover",
        cli_command="list-events",
        mcp_tool="portal_event_exposure_list",
        summary="List Event Gateway & Strimzi Kafka exposures",
        description="Lists tenant-scoped Strimzi Kafka topics and Event Gateway exposures.",
        read_only=True,
        tenant_scoped=False,
        input_schema=_obj({"tenant_id": TENANT_ID_SCHEMA}),
    ),
    CapabilitySpec(
        operation_id="event_exposure_create",
        hive_module="Discover",
        hive_ui_routes=("/event-gateway/exposures", "/streaming/schemas"),
        domain="discover",
        method="POST",
        path="/api/v1/portal/event-gateway/exposures",
        cli_group="discover",
        cli_command="expose-event",
        mcp_tool="portal_event_exposure_create",
        summary="Create an Event Gateway / Strimzi Kafka exposure",
        description="Exposes a tenant-prefixed Strimzi Kafka topic via Event Gateway with CloudEvents schema contract.",
        read_only=False,
        destructive=False,
        idempotent=False,
        tenant_scoped=True,
        event_type="io.sovereign.platform.portal.event_gateway.exposed.v1",
        kafka_topic_pattern="{tenant_id}.portal.discover.events.v1",
        input_schema=_obj(
            {
                "tenant_id": TENANT_ID_SCHEMA,
                "name": RESOURCE_ID_SCHEMA,
                "kafka_topic": {"type": "string", "pattern": r"^[a-z][a-z0-9-]*\.[a-zA-Z0-9._-]{1,120}$"},
                "schema_format": {"type": "string", "enum": ["cloudevents-json", "avro", "protobuf"]},
                "partitions": {"type": "integer", "minimum": 1, "maximum": 64},
            },
            required=["tenant_id", "name", "kafka_topic", "schema_format"],
        ),
    ),
    # ------------------------------------------------------------------
    # 4. Data Products / DataSpace (HIVE: Discover -> Data Products)
    # ------------------------------------------------------------------
    CapabilitySpec(
        operation_id="data_product_list",
        hive_module="Discover",
        hive_ui_routes=("/data-products", "/data-contracts"),
        domain="data-product",
        method="GET",
        path="/api/v1/portal/data-products",
        cli_group="data-product",
        cli_command="list",
        mcp_tool="portal_data_product_list",
        summary="List schema-contracted Iceberg/Trino data products",
        description="Lists published DataSpace data products visible to the caller.",
        read_only=True,
        tenant_scoped=False,
        input_schema=_obj({"tenant_id": TENANT_ID_SCHEMA}),
    ),
    CapabilitySpec(
        operation_id="data_product_publish",
        hive_module="Discover",
        hive_ui_routes=("/data-products", "/data-contracts"),
        domain="data-product",
        method="POST",
        path="/api/v1/portal/data-products",
        cli_group="data-product",
        cli_command="publish",
        mcp_tool="portal_data_product_publish",
        summary="Publish an Iceberg/Trino data product",
        description="Publishes a schema-contracted Iceberg/Trino data product with ODCS contract and classification.",
        read_only=False,
        destructive=False,
        idempotent=False,
        tenant_scoped=True,
        event_type="io.sovereign.platform.portal.data_product.published.v1",
        kafka_topic_pattern="{tenant_id}.portal.dataspace.events.v1",
        input_schema=_obj(
            {
                "tenant_id": TENANT_ID_SCHEMA,
                "name": RESOURCE_ID_SCHEMA,
                "catalog": {"type": "string", "pattern": "^[a-z][a-z0-9_]{1,62}$"},
                "tables": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": 50,
                    "items": {"type": "string", "pattern": r"^[a-zA-Z0-9_]+\.[a-zA-Z0-9_]+$"},
                },
                "classification": {"type": "string", "enum": ["public", "internal", "confidential"]},
                "schema_version": {"type": "string", "pattern": r"^[0-9]+\.[0-9]+\.[0-9]+$"},
            },
            required=["tenant_id", "name", "catalog", "tables", "classification"],
        ),
    ),
    CapabilitySpec(
        operation_id="data_product_grant_access",
        hive_module="Discover",
        hive_ui_routes=("/data-products/{id}/business-metadata", "/access-requests"),
        domain="data-product",
        method="POST",
        path="/api/v1/portal/data-products/{product_id}/grants",
        cli_group="data-product",
        cli_command="grant-access",
        mcp_tool="portal_data_product_grant_access",
        summary="Grant cross-tenant read access to a data product",
        description="Grants audited read-only Trino/Polaris access on a published data product to a consumer tenant.",
        read_only=False,
        destructive=False,
        idempotent=False,
        tenant_scoped=True,
        event_type="io.sovereign.platform.portal.data_product.access_granted.v1",
        kafka_topic_pattern="{tenant_id}.portal.dataspace.events.v1",
        input_schema=_obj(
            {
                "product_id": RESOURCE_ID_SCHEMA,
                "tenant_id": TENANT_ID_SCHEMA,
                "consumer_tenant_id": TENANT_ID_SCHEMA,
                "purpose": {"type": "string", "minLength": 5, "maxLength": 300},
            },
            required=["product_id", "tenant_id", "consumer_tenant_id", "purpose"],
        ),
    ),
    # ------------------------------------------------------------------
    # 5. AI Gateway & Guardrails (HIVE: AI & ML Hub -> AI Gateway)
    # ------------------------------------------------------------------
    CapabilitySpec(
        operation_id="ai_route_list",
        hive_module="AI & ML Hub",
        hive_ui_routes=("/ai-gateway", "/ai-gateway/performance"),
        domain="ai-route",
        method="GET",
        path="/api/v1/portal/ai-gateway/routes",
        cli_group="ai-route",
        cli_command="list",
        mcp_tool="portal_ai_route_list",
        summary="List tenant AI Gateway routes",
        description="Lists Envoy AI Gateway routes, token/cost budgets, and PII guardrail policies.",
        read_only=True,
        tenant_scoped=False,
        input_schema=_obj({"tenant_id": TENANT_ID_SCHEMA}),
    ),
    CapabilitySpec(
        operation_id="ai_route_create",
        hive_module="AI & ML Hub",
        hive_ui_routes=("/ai-gateway/endpoints",),
        domain="ai-route",
        method="POST",
        path="/api/v1/portal/ai-gateway/routes",
        cli_group="ai-route",
        cli_command="create",
        mcp_tool="portal_ai_route_create",
        summary="Create an isolated tenant AI Gateway route",
        description="Creates an AI Gateway model route with token/cost limits and PII guardrail policy.",
        read_only=False,
        destructive=False,
        idempotent=False,
        tenant_scoped=True,
        event_type="io.sovereign.platform.portal.ai_route.created.v1",
        kafka_topic_pattern="{tenant_id}.portal.ai-gateway.events.v1",
        input_schema=_obj(
            {
                "tenant_id": TENANT_ID_SCHEMA,
                "name": RESOURCE_ID_SCHEMA,
                "model": {"type": "string", "minLength": 2, "maxLength": 100},
                "tokens_per_minute": {"type": "integer", "minimum": 1000, "maximum": 5000000},
                "monthly_budget_usd": {"type": "number", "minimum": 1, "maximum": 1000000},
                "pii_guardrail": {"type": "string", "enum": ["strict-redact", "block", "audit-only"]},
            },
            required=["tenant_id", "name", "model", "tokens_per_minute", "monthly_budget_usd"],
        ),
    ),
    CapabilitySpec(
        operation_id="ai_route_update",
        hive_module="AI & ML Hub",
        hive_ui_routes=("/ai-gateway/endpoints",),
        domain="ai-route",
        method="PATCH",
        path="/api/v1/portal/ai-gateway/routes/{route_id}",
        cli_group="ai-route",
        cli_command="update",
        mcp_tool="portal_ai_route_update",
        summary="Update AI Gateway route limits or model",
        description="Updates token/cost limits or target model on an existing tenant AI Gateway route.",
        read_only=False,
        destructive=False,
        idempotent=True,
        tenant_scoped=True,
        event_type="io.sovereign.platform.portal.ai_route.updated.v1",
        kafka_topic_pattern="{tenant_id}.portal.ai-gateway.events.v1",
        input_schema=_obj(
            {
                "route_id": RESOURCE_ID_SCHEMA,
                "tenant_id": TENANT_ID_SCHEMA,
                "model": {"type": "string", "minLength": 2, "maxLength": 100},
                "tokens_per_minute": {"type": "integer", "minimum": 1000, "maximum": 5000000},
                "monthly_budget_usd": {"type": "number", "minimum": 1, "maximum": 1000000},
            },
            required=["route_id", "tenant_id"],
        ),
    ),
    CapabilitySpec(
        operation_id="ai_route_guardrail_update",
        hive_module="AI & ML Hub",
        hive_ui_routes=("/ai-gateway", "/ai-observability/configurations"),
        domain="ai-route",
        method="PUT",
        path="/api/v1/portal/ai-gateway/routes/{route_id}/guardrail",
        cli_group="ai-route",
        cli_command="set-guardrail",
        mcp_tool="portal_ai_route_set_guardrail",
        summary="Configure PII guardrail policy on an AI route",
        description="Sets PII redaction/blocking mode and blocked entity classes on an AI Gateway route.",
        read_only=False,
        destructive=False,
        idempotent=True,
        tenant_scoped=True,
        event_type="io.sovereign.platform.portal.ai_route.guardrail_updated.v1",
        kafka_topic_pattern="{tenant_id}.portal.ai-gateway.events.v1",
        input_schema=_obj(
            {
                "route_id": RESOURCE_ID_SCHEMA,
                "tenant_id": TENANT_ID_SCHEMA,
                "pii_guardrail": {"type": "string", "enum": ["strict-redact", "block", "audit-only"]},
                "blocked_entities": {
                    "type": "array",
                    "items": {"type": "string", "minLength": 2, "maxLength": 40},
                },
            },
            required=["route_id", "tenant_id", "pii_guardrail"],
        ),
    ),
    # ------------------------------------------------------------------
    # 6. Genie Read-Only MCP Factory & AI Agents (HIVE: AI & ML Hub)
    # ------------------------------------------------------------------
    CapabilitySpec(
        operation_id="genie_list",
        hive_module="AI & ML Hub",
        hive_ui_routes=("/assets/{id}/analytics/genie/ask", "/genai-workspaces"),
        domain="genie",
        method="GET",
        path="/api/v1/portal/genie/instances",
        cli_group="genie",
        cli_command="list",
        mcp_tool="portal_genie_list",
        summary="List tenant-scoped read-only Genie MCP instances",
        description="Lists provisioned DataSpace Genie read-only MCP endpoints backed by Trino + Polaris.",
        read_only=True,
        tenant_scoped=False,
        input_schema=_obj({"tenant_id": TENANT_ID_SCHEMA}),
    ),
    CapabilitySpec(
        operation_id="genie_provision",
        hive_module="AI & ML Hub",
        hive_ui_routes=("/genai-workspaces", "/agents"),
        domain="genie",
        method="POST",
        path="/api/v1/portal/genie/instances",
        cli_group="genie",
        cli_command="provision",
        mcp_tool="portal_genie_provision",
        summary="Provision a tenant read-only Genie MCP instance",
        description="Provisions an isolated read-only DataSpace Genie MCP server bound to approved tables and AI route.",
        read_only=False,
        destructive=False,
        idempotent=False,
        tenant_scoped=True,
        event_type="io.sovereign.platform.portal.genie.provisioned.v1",
        kafka_topic_pattern="{tenant_id}.portal.genie.events.v1",
        input_schema=_obj(
            {
                "tenant_id": TENANT_ID_SCHEMA,
                "name": RESOURCE_ID_SCHEMA,
                "allowed_tables": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": 30,
                    "items": {"type": "string", "pattern": r"^[a-zA-Z0-9_]+\.[a-zA-Z0-9_]+$"},
                },
                "ai_model_route": RESOURCE_ID_SCHEMA,
                "max_rows": {"type": "integer", "minimum": 1, "maximum": 10000},
                "query_timeout_seconds": {"type": "integer", "minimum": 5, "maximum": 300},
            },
            required=["tenant_id", "name", "allowed_tables", "ai_model_route"],
        ),
    ),
    CapabilitySpec(
        operation_id="genie_revoke",
        hive_module="AI & ML Hub",
        hive_ui_routes=("/genai-workspaces", "/agents"),
        domain="genie",
        method="DELETE",
        path="/api/v1/portal/genie/instances/{instance_id}",
        cli_group="genie",
        cli_command="revoke",
        mcp_tool="portal_genie_revoke",
        summary="Revoke a Genie read-only MCP instance",
        description="Revokes and decommissions a tenant-scoped Genie MCP endpoint and emits a CloudEvent.",
        read_only=False,
        destructive=True,
        idempotent=True,
        tenant_scoped=True,
        event_type="io.sovereign.platform.portal.genie.revoked.v1",
        kafka_topic_pattern="{tenant_id}.portal.genie.events.v1",
        input_schema=_obj(
            {"instance_id": RESOURCE_ID_SCHEMA, "tenant_id": TENANT_ID_SCHEMA},
            required=["instance_id", "tenant_id"],
        ),
    ),
    CapabilitySpec(
        operation_id="ai_agent_list",
        hive_module="AI & ML Hub",
        hive_ui_routes=("/agents", "/ai-hub"),
        domain="genie",
        method="GET",
        path="/api/v1/portal/agents",
        cli_group="genie",
        cli_command="list-agents",
        mcp_tool="portal_ai_agent_list",
        summary="List registered AI agents",
        description="Lists AI agents registered in the portal with their permitted MCP tool scopes.",
        read_only=True,
        tenant_scoped=False,
        input_schema=_obj({"tenant_id": TENANT_ID_SCHEMA}),
    ),
    CapabilitySpec(
        operation_id="ai_agent_register",
        hive_module="AI & ML Hub",
        hive_ui_routes=("/agents", "/ai-hub"),
        domain="genie",
        method="POST",
        path="/api/v1/portal/agents",
        cli_group="genie",
        cli_command="register-agent",
        mcp_tool="portal_ai_agent_register",
        summary="Register an AI agent with permitted MCP tools",
        description="Registers a tenant AI agent; read-only tools are auto-approved while write tools require security review.",
        read_only=False,
        destructive=False,
        idempotent=False,
        tenant_scoped=True,
        event_type="io.sovereign.platform.portal.ai_agent.registered.v1",
        kafka_topic_pattern="{tenant_id}.portal.genie.events.v1",
        input_schema=_obj(
            {
                "tenant_id": TENANT_ID_SCHEMA,
                "name": RESOURCE_ID_SCHEMA,
                "ai_route": RESOURCE_ID_SCHEMA,
                "permitted_tools": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": 30,
                    "items": {"type": "string", "minLength": 2, "maxLength": 80},
                },
                "access_level": {"type": "string", "enum": ["read-only", "read-write"]},
            },
            required=["tenant_id", "name", "ai_route", "permitted_tools"],
        ),
    ),
    # ------------------------------------------------------------------
    # 7. Build: Golden Paths & Ephemeral Previews (HIVE: Build)
    # ------------------------------------------------------------------
    CapabilitySpec(
        operation_id="golden_path_list",
        hive_module="Build",
        hive_ui_routes=("/golden-paths", "/templates", "/build/home"),
        domain="preview",
        method="GET",
        path="/api/v1/portal/golden-paths",
        cli_group="preview",
        cli_command="golden-paths",
        mcp_tool="portal_golden_path_list",
        summary="List Build Golden Paths & templates",
        description="Lists approved Golden Path templates available for self-service scaffolding.",
        read_only=True,
        tenant_scoped=False,
        input_schema=_obj({}),
    ),
    CapabilitySpec(
        operation_id="golden_path_execute",
        hive_module="Build",
        hive_ui_routes=("/golden-paths/{type}/execute",),
        domain="preview",
        method="POST",
        path="/api/v1/portal/golden-paths/{template_id}/execute",
        cli_group="preview",
        cli_command="run-golden-path",
        mcp_tool="portal_golden_path_execute",
        summary="Execute a Build Golden Path template",
        description="Validates parameters and triggers an audited Golden Path scaffold execution.",
        read_only=False,
        destructive=False,
        idempotent=False,
        tenant_scoped=True,
        event_type="io.sovereign.platform.portal.golden_path.executed.v1",
        kafka_topic_pattern="{tenant_id}.portal.build.events.v1",
        input_schema=_obj(
            {
                "template_id": RESOURCE_ID_SCHEMA,
                "tenant_id": TENANT_ID_SCHEMA,
                "service_name": RESOURCE_ID_SCHEMA,
                "repository": {"type": "string", "minLength": 3, "maxLength": 120},
            },
            required=["template_id", "tenant_id", "service_name"],
        ),
    ),
    CapabilitySpec(
        operation_id="preview_list",
        hive_module="Build",
        hive_ui_routes=("/sandboxes", "/environments"),
        domain="preview",
        method="GET",
        path="/api/v1/portal/previews",
        cli_group="preview",
        cli_command="list",
        mcp_tool="portal_preview_list",
        summary="List ephemeral PR preview environments",
        description="Lists active ephemeral PR preview environments / developer sandboxes.",
        read_only=True,
        tenant_scoped=False,
        input_schema=_obj({"tenant_id": TENANT_ID_SCHEMA}),
    ),
    CapabilitySpec(
        operation_id="preview_create",
        hive_module="Build",
        hive_ui_routes=("/sandboxes", "/environments"),
        domain="preview",
        method="POST",
        path="/api/v1/portal/previews",
        cli_group="preview",
        cli_command="create",
        mcp_tool="portal_preview_create",
        summary="Create an ephemeral PR preview environment",
        description="Creates an isolated ephemeral preview environment with TTL for a tenant pull request.",
        read_only=False,
        destructive=False,
        idempotent=False,
        tenant_scoped=True,
        event_type="io.sovereign.platform.portal.preview.created.v1",
        kafka_topic_pattern="{tenant_id}.portal.build.events.v1",
        input_schema=_obj(
            {
                "tenant_id": TENANT_ID_SCHEMA,
                "repository": {"type": "string", "minLength": 3, "maxLength": 120},
                "pr_number": {"type": "integer", "minimum": 1, "maximum": 999999},
                "ttl_hours": {"type": "integer", "minimum": 1, "maximum": 168},
            },
            required=["tenant_id", "repository", "pr_number"],
        ),
    ),
    CapabilitySpec(
        operation_id="preview_destroy",
        hive_module="Build",
        hive_ui_routes=("/sandboxes/{id}/terminate",),
        domain="preview",
        method="DELETE",
        path="/api/v1/portal/previews/{preview_id}",
        cli_group="preview",
        cli_command="destroy",
        mcp_tool="portal_preview_destroy",
        summary="Destroy an ephemeral PR preview environment",
        description="Destroys an active ephemeral preview environment and emits a CloudEvent.",
        read_only=False,
        destructive=True,
        idempotent=True,
        tenant_scoped=True,
        event_type="io.sovereign.platform.portal.preview.destroyed.v1",
        kafka_topic_pattern="{tenant_id}.portal.build.events.v1",
        input_schema=_obj(
            {"preview_id": RESOURCE_ID_SCHEMA, "tenant_id": TENANT_ID_SCHEMA},
            required=["preview_id", "tenant_id"],
        ),
    ),
    # ------------------------------------------------------------------
    # 8. FinOps: Scorecards & Anomalies (HIVE: FinOps)
    # ------------------------------------------------------------------
    CapabilitySpec(
        operation_id="finops_scorecard_get",
        hive_module="FinOps",
        hive_ui_routes=("/finops/allocation/summary", "/kpis/{kpiId}"),
        domain="finops",
        method="GET",
        path="/api/v1/portal/finops/scorecards/{tenant_id}",
        cli_group="finops",
        cli_command="scorecard",
        mcp_tool="portal_finops_scorecard_get",
        summary="Get tenant FinOps cost & resource scorecard",
        description="Returns MTD spend, forecast, budget utilization, compute/AI/Lakehouse breakdown, and optimization tips.",
        read_only=True,
        tenant_scoped=True,
        input_schema=_obj({"tenant_id": TENANT_ID_SCHEMA}, required=["tenant_id"]),
    ),
    CapabilitySpec(
        operation_id="finops_anomalies_list",
        hive_module="FinOps",
        hive_ui_routes=("/finops/anomalies",),
        domain="finops",
        method="GET",
        path="/api/v1/portal/finops/anomalies",
        cli_group="finops",
        cli_command="anomalies",
        mcp_tool="portal_finops_anomalies_list",
        summary="List FinOps spend anomalies",
        description="Lists active FinOps spend anomalies across authorized tenants.",
        read_only=True,
        tenant_scoped=False,
        input_schema=_obj({"tenant_id": TENANT_ID_SCHEMA}),
    ),
    # ------------------------------------------------------------------
    # 9. Security: Posture & Vulnerability Findings (HIVE: Security)
    # ------------------------------------------------------------------
    CapabilitySpec(
        operation_id="security_posture_get",
        hive_module="Security",
        hive_ui_routes=("/security/controls", "/release-readiness/{assetId}"),
        domain="security",
        method="GET",
        path="/api/v1/portal/security/posture/{tenant_id}",
        cli_group="security",
        cli_command="posture",
        mcp_tool="portal_security_posture_get",
        summary="Get tenant security & supply-chain posture",
        description="Returns SAST/DAST/SBOM/Cosign verification posture, control pass rate, and open finding counts.",
        read_only=True,
        tenant_scoped=True,
        input_schema=_obj({"tenant_id": TENANT_ID_SCHEMA}, required=["tenant_id"]),
    ),
    CapabilitySpec(
        operation_id="security_findings_list",
        hive_module="Security",
        hive_ui_routes=("/security/findings", "/supply-chain/components"),
        domain="security",
        method="GET",
        path="/api/v1/portal/security/findings",
        cli_group="security",
        cli_command="findings",
        mcp_tool="portal_security_findings_list",
        summary="List security vulnerability findings",
        description="Lists vulnerability and compliance findings across authorized tenants.",
        read_only=True,
        tenant_scoped=False,
        input_schema=_obj(
            {
                "tenant_id": TENANT_ID_SCHEMA,
                "severity": {"type": "string", "enum": ["critical", "high", "medium", "low"]},
            }
        ),
    ),
    CapabilitySpec(
        operation_id="security_finding_triage",
        hive_module="Security",
        hive_ui_routes=("/security/findings/{id}",),
        domain="security",
        method="POST",
        path="/api/v1/portal/security/findings/{finding_id}/triage",
        cli_group="security",
        cli_command="triage",
        mcp_tool="portal_security_finding_triage",
        summary="Triage or assign a security finding",
        description="Updates triage state and assignee on a vulnerability finding and emits a CloudEvent.",
        read_only=False,
        destructive=False,
        idempotent=True,
        tenant_scoped=True,
        event_type="io.sovereign.platform.portal.security_finding.triaged.v1",
        kafka_topic_pattern="{tenant_id}.portal.security.events.v1",
        input_schema=_obj(
            {
                "finding_id": RESOURCE_ID_SCHEMA,
                "tenant_id": TENANT_ID_SCHEMA,
                "status": {"type": "string", "enum": ["triaged", "in-progress", "verified", "exception-requested"]},
                "assignee": {"type": "string", "minLength": 2, "maxLength": 120},
                "note": {"type": "string", "maxLength": 500},
            },
            required=["finding_id", "tenant_id", "status"],
        ),
    ),
    # ------------------------------------------------------------------
    # 10. Operate & DR: Deployments, Incidents, DR Drills (HIVE: Operate)
    # ------------------------------------------------------------------
    CapabilitySpec(
        operation_id="deployment_list",
        hive_module="Operate",
        hive_ui_routes=("/deployments", "/operate/overview"),
        domain="operate",
        method="GET",
        path="/api/v1/portal/deployments",
        cli_group="operate",
        cli_command="deployments",
        mcp_tool="portal_deployment_list",
        summary="List tenant workload deployments",
        description="Lists GitOps workload deployments and sync states across authorized tenants.",
        read_only=True,
        tenant_scoped=False,
        input_schema=_obj({"tenant_id": TENANT_ID_SCHEMA}),
    ),
    CapabilitySpec(
        operation_id="deployment_rollback",
        hive_module="Operate",
        hive_ui_routes=("/deployments/{id}",),
        domain="operate",
        method="POST",
        path="/api/v1/portal/deployments/{deployment_id}/rollback",
        cli_group="operate",
        cli_command="rollback",
        mcp_tool="portal_deployment_rollback",
        summary="Trigger audited deployment rollback",
        description="Rolls back a tenant deployment to a prior audited Git revision and emits a CloudEvent.",
        read_only=False,
        destructive=True,
        idempotent=False,
        tenant_scoped=True,
        event_type="io.sovereign.platform.portal.deployment.rollback_requested.v1",
        kafka_topic_pattern="{tenant_id}.portal.operate.events.v1",
        input_schema=_obj(
            {
                "deployment_id": RESOURCE_ID_SCHEMA,
                "tenant_id": TENANT_ID_SCHEMA,
                "target_revision": {"type": "string", "pattern": "^[a-f0-9]{7,40}$"},
                "reason": {"type": "string", "minLength": 5, "maxLength": 300},
            },
            required=["deployment_id", "tenant_id", "target_revision", "reason"],
        ),
    ),
    CapabilitySpec(
        operation_id="incident_list",
        hive_module="Operate",
        hive_ui_routes=("/incidents", "/alerts"),
        domain="operate",
        method="GET",
        path="/api/v1/portal/incidents",
        cli_group="operate",
        cli_command="incidents",
        mcp_tool="portal_incident_list",
        summary="List operational incidents",
        description="Lists active and resolved operational incidents across authorized tenants.",
        read_only=True,
        tenant_scoped=False,
        input_schema=_obj({"tenant_id": TENANT_ID_SCHEMA}),
    ),
    CapabilitySpec(
        operation_id="dr_drill_list",
        hive_module="Operate",
        hive_ui_routes=("/databases/{id}/backups", "/runbooks"),
        domain="dr",
        method="GET",
        path="/api/v1/portal/dr/drills",
        cli_group="dr",
        cli_command="list",
        mcp_tool="portal_dr_drill_list",
        summary="List DR backup-restore drills",
        description="Lists scheduled, running, and completed disaster recovery backup-restore drills.",
        read_only=True,
        tenant_scoped=False,
        input_schema=_obj({"tenant_id": TENANT_ID_SCHEMA}),
    ),
    CapabilitySpec(
        operation_id="dr_drill_trigger",
        hive_module="Operate",
        hive_ui_routes=("/databases/{id}/backups", "/runbooks/{id}/execute"),
        domain="dr",
        method="POST",
        path="/api/v1/portal/dr/drills",
        cli_group="dr",
        cli_command="trigger",
        mcp_tool="portal_dr_drill_trigger",
        summary="Trigger a DR backup-restore drill",
        description="Triggers a non-disruptive DR backup-restore validation drill and emits a CloudEvent.",
        read_only=False,
        destructive=False,
        idempotent=False,
        tenant_scoped=False,
        event_type="io.sovereign.platform.portal.dr_drill.triggered.v1",
        kafka_topic_pattern="platform.portal.dr.events.v1",
        input_schema=_obj(
            {
                "scope": {"type": "string", "enum": ["platform-control-plane", "tenant-state", "lakehouse-catalog"]},
                "tenant_id": TENANT_ID_SCHEMA,
                "rto_target_minutes": {"type": "integer", "minimum": 1, "maximum": 480},
            },
            required=["scope"],
        ),
    ),
    CapabilitySpec(
        operation_id="dr_drill_get",
        hive_module="Operate",
        hive_ui_routes=("/databases/{id}/backups", "/runbooks"),
        domain="dr",
        method="GET",
        path="/api/v1/portal/dr/drills/{drill_id}",
        cli_group="dr",
        cli_command="get",
        mcp_tool="portal_dr_drill_get",
        summary="Inspect DR drill status & RTO/RPO evidence",
        description="Returns detailed status, elapsed duration, and backup verification checksums for a DR drill.",
        read_only=True,
        tenant_scoped=False,
        input_schema=_obj({"drill_id": RESOURCE_ID_SCHEMA}, required=["drill_id"]),
    ),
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

CAPABILITIES_BY_ID: dict[str, CapabilitySpec] = {c.operation_id: c for c in CAPABILITY_REGISTRY}
CAPABILITIES_BY_MCP_TOOL: dict[str, CapabilitySpec] = {c.mcp_tool: c for c in CAPABILITY_REGISTRY}
CAPABILITIES_BY_CLI: dict[tuple[str, str], CapabilitySpec] = {
    (c.cli_group, c.cli_command): c for c in CAPABILITY_REGISTRY
}


def build_openapi_spec(version: str = "1.0.0") -> dict[str, Any]:
    """Build an OpenAPI 3.1.0 specification from the single-source CAPABILITY_REGISTRY."""
    paths: dict[str, dict[str, Any]] = {
        "/healthz": {
            "get": {
                "operationId": "healthz",
                "summary": "Liveness & upstream connectivity probe",
                "responses": {"200": {"description": "Service is healthy"}},
            }
        },
        "/readyz": {
            "get": {
                "operationId": "readyz",
                "summary": "Readiness probe",
                "responses": {"200": {"description": "Service is ready"}},
            }
        },
    }

    for cap in CAPABILITY_REGISTRY:
        method_lower = cap.method.lower()
        op: dict[str, Any] = {
            "operationId": cap.operation_id,
            "summary": cap.summary,
            "description": cap.description,
            "tags": [cap.hive_module],
            "security": [{"bearerAuth": []}],
            "x-hive-module": cap.hive_module,
            "x-hive-ui-routes": list(cap.hive_ui_routes),
            "x-cli-command": f"platform {cap.cli_group} {cap.cli_command}",
            "x-mcp-tool": cap.mcp_tool,
            "x-mcp-annotations": cap.mcp_annotations,
            "responses": {
                "200": {"description": "Operation succeeded"},
                "401": {"description": "Missing or invalid Bearer token"},
                "403": {"description": "Forbidden for caller role or tenant scope"},
                "422": {"description": "Request failed schema or domain validation"},
            },
        }
        if cap.event_type and cap.kafka_topic_pattern:
            op["x-event-gateway"] = {
                "specversion": "1.0",
                "type": cap.event_type,
                "strimziKafkaTopic": cap.kafka_topic_pattern,
            }

        params: list[dict[str, Any]] = []
        path_param_set = set(cap.path_params)
        props = cap.input_schema.get("properties", {})
        required_fields = set(cap.input_schema.get("required", []))

        for pname in cap.path_params:
            params.append(
                {
                    "name": pname,
                    "in": "path",
                    "required": True,
                    "schema": props.get(pname, RESOURCE_ID_SCHEMA),
                }
            )

        if cap.method in ("GET", "DELETE"):
            for fname, fschema in props.items():
                if fname not in path_param_set:
                    params.append(
                        {
                            "name": fname,
                            "in": "query",
                            "required": fname in required_fields,
                            "schema": fschema,
                        }
                    )
        else:
            body_props = {k: v for k, v in props.items() if k not in path_param_set}
            body_req = [r for r in cap.input_schema.get("required", []) if r not in path_param_set]
            body_schema: dict[str, Any] = {
                "type": "object",
                "properties": body_props,
                "additionalProperties": False,
            }
            if body_req:
                body_schema["required"] = body_req
            op["requestBody"] = {
                "required": bool(body_req),
                "content": {"application/json": {"schema": body_schema}},
            }

        if params:
            op["parameters"] = params

        paths.setdefault(cap.path, {})[method_lower] = op

    return {
        "openapi": "3.1.0",
        "info": {
            "title": "Sovereign Platform Developer Portal API",
            "version": version,
            "description": (
                "Single-source-of-truth Developer Portal OpenAPI contract shared by "
                "Reference UI (HIVE), platform-cli, and platform-mcp. Mutating operations "
                "emit CloudEvents 1.0 envelopes routed via Event Gateway to Strimzi Kafka."
            ),
        },
        "components": {
            "securitySchemes": {
                "bearerAuth": {
                    "type": "http",
                    "scheme": "bearer",
                    "bearerFormat": "JWT",
                }
            }
        },
        "paths": paths,
    }

