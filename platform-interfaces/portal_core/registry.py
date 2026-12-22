"""Single-source-of-truth capability registry for UI (HIVE), Core API, CLI, and MCP.

Every Developer Portal capability is declared once under portal_core.capabilities
and drives:
  1. OpenAPI 3.1.0 specification generation (API Gateway / Kong OSS routes)
  2. CloudEvents 1.0 Event Gateway & Strimzi Kafka topic routing for mutations
  3. platform-cli subcommand tree & schema validation
  4. platform-mcp tool definitions & MCP annotations (readOnlyHint/destructiveHint/idempotentHint)
  5. Automated 1:1 parity tests across all surfaces
"""

from __future__ import annotations

from typing import Any

from .capabilities import (
    CAPABILITY_REGISTRY,
    PATH_PARAM_RE,
    RESOURCE_ID_SCHEMA,
    TENANT_ID_SCHEMA,
    CapabilitySpec,
    _obj,
)

CAPABILITIES_BY_ID: dict[str, CapabilitySpec] = {c.operation_id: c for c in CAPABILITY_REGISTRY}
CAPABILITIES_BY_MCP_TOOL: dict[str, CapabilitySpec] = {c.mcp_tool: c for c in CAPABILITY_REGISTRY}
CAPABILITIES_BY_CLI: dict[tuple[str, str], CapabilitySpec] = {
    (c.cli_group, c.cli_command): c for c in CAPABILITY_REGISTRY
}

__all__ = [
    "CAPABILITIES_BY_CLI",
    "CAPABILITIES_BY_ID",
    "CAPABILITIES_BY_MCP_TOOL",
    "CAPABILITY_REGISTRY",
    "PATH_PARAM_RE",
    "RESOURCE_ID_SCHEMA",
    "TENANT_ID_SCHEMA",
    "CapabilitySpec",
    "_obj",
    "build_openapi_spec",
]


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


