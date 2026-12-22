"""Shared CapabilitySpec model and JSON Schema helpers for portal capabilities."""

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
