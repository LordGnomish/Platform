"""Production Developer Portal CLI backed 100% by PortalApiClient and CAPABILITY_REGISTRY."""

from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Any, TextIO

from portal_core.client import PortalApiClient
from portal_core.models import PortalError
from portal_core.registry import (
    CAPABILITIES_BY_CLI,
    CAPABILITY_REGISTRY,
    CapabilitySpec,
)

DEFAULT_API_URL = "http://127.0.0.1:8780"



def _parse_bool(raw: str) -> bool:
    lowered = raw.strip().lower()
    if lowered in ("true", "1", "yes"):
        return True
    if lowered in ("false", "0", "no"):
        return False
    raise argparse.ArgumentTypeError(f"Expected boolean ('true' or 'false'), got '{raw}'.")


def _add_schema_arguments(parser: argparse.ArgumentParser, spec: CapabilitySpec) -> None:
    props: dict[str, Any] = spec.input_schema.get("properties", {})
    required = set(spec.input_schema.get("required", []))
    for field_name, fschema in props.items():
        flag = "--" + field_name.replace("_", "-")
        ftype = fschema.get("type", "string")
        help_text = fschema.get("description", f"{field_name} ({ftype})")
        kwargs: dict[str, Any] = {
            "dest": field_name,
            "required": field_name in required,
            "help": help_text,
        }
        if "enum" in fschema:
            kwargs["choices"] = fschema["enum"]
        if ftype == "integer":
            kwargs["type"] = int
        elif ftype == "number":
            kwargs["type"] = float
        elif ftype == "boolean":
            kwargs["type"] = _parse_bool
        elif ftype == "array":
            kwargs["help"] = f"{help_text} (comma-separated values)"
            kwargs["type"] = str
        else:
            kwargs["type"] = str
        parser.add_argument(flag, **kwargs)

    if not spec.read_only:
        parser.add_argument(
            "--dry-run",
            action="store_true",
            default=False,
            help="Validate and preview mutation without modifying state or emitting Kafka events.",
        )


def build_parser() -> argparse.ArgumentParser:
    """Build the complete CLI parser from the single-source CAPABILITY_REGISTRY."""
    parser = argparse.ArgumentParser(
        prog="platform",
        description="Sovereign Platform Developer Portal CLI (1:1 parity with Portal API & MCP).",
    )
    parser.add_argument(
        "--api-url",
        default=os.environ.get("PLATFORM_API_URL", DEFAULT_API_URL),
        help="Platform Portal API base URL (or env PLATFORM_API_URL).",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        default=False,
        dest="as_json",
        help="Emit machine-readable JSON output.",
    )

    group_subparsers = parser.add_subparsers(dest="cli_group", required=True)
    groups: dict[str, list[CapabilitySpec]] = {}
    for spec in CAPABILITY_REGISTRY:
        groups.setdefault(spec.cli_group, []).append(spec)

    for group_name in sorted(groups):
        gparser = group_subparsers.add_parser(
            group_name,
            help=f"Manage {group_name} capabilities",
        )
        cmd_subparsers = gparser.add_subparsers(dest="cli_command", required=True)
        for spec in groups[group_name]:
            cparser = cmd_subparsers.add_parser(
                spec.cli_command,
                help=spec.summary,
                description=spec.description,
            )
            _add_schema_arguments(cparser, spec)

    return parser


def _format_table(rows: list[dict[str, Any]]) -> str:
    if not rows:
        return "(empty)"
    cols = list(rows[0].keys())[:6]
    widths = {c: max(len(c), *(len(str(r.get(c, ""))) for r in rows)) for c in cols}
    header = "  ".join(c.upper().ljust(widths[c]) for c in cols)
    sep = "  ".join("-" * widths[c] for c in cols)
    lines = [header, sep]
    for row in rows:
        lines.append("  ".join(str(row.get(c, "")).ljust(widths[c]) for c in cols))
    return "\n".join(lines)


def format_human(payload: dict[str, Any]) -> str:
    """Render Portal API JSON payloads into concise human-readable tables or key-value blocks."""
    for key, value in payload.items():
        if isinstance(value, list) and value and all(isinstance(v, dict) for v in value):
            return _format_table(value)
        if isinstance(value, list) and not value:
            return f"{key}: (empty)"
    lines = []
    for k, v in payload.items():
        if isinstance(v, (dict, list)):
            lines.append(f"{k}: {json.dumps(v, sort_keys=True)}")
        else:
            lines.append(f"{k}: {v}")
    return "\n".join(lines)


def _extract_params(args: argparse.Namespace, spec: CapabilitySpec) -> dict[str, Any]:
    params: dict[str, Any] = {}
    props: dict[str, Any] = spec.input_schema.get("properties", {})
    for field_name, fschema in props.items():
        val = getattr(args, field_name, None)
        if val is None:
            continue
        if fschema.get("type") == "array" and isinstance(val, str):
            params[field_name] = [item.strip() for item in val.split(",") if item.strip()]
        else:
            params[field_name] = val
    return params


def run_cli(
    argv: list[str] | None = None,
    *,
    stdout: TextIO | None = None,
    stderr: TextIO | None = None,
    env: dict[str, str] | None = None,
) -> int:
    """Run platform-cli and return an OS exit code."""
    out = stdout or sys.stdout
    err = stderr or sys.stderr
    environ = env if env is not None else dict(os.environ)

    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else 2

    spec = CAPABILITIES_BY_CLI.get((args.cli_group, args.cli_command))
    if spec is None:
        err.write(f"Unknown command: {args.cli_group} {args.cli_command}\n")
        return 2

    token = environ.get("PLATFORM_API_TOKEN", "").strip()
    if not token:
        err.write("ERROR [ERR_UNAUTHORIZED]: PLATFORM_API_TOKEN environment variable is required.\n")
        return 2

    try:
        client = PortalApiClient(base_url=args.api_url, token=token)
        params = _extract_params(args, spec)
        dry_run = bool(getattr(args, "dry_run", False))
        result = client.invoke(spec.operation_id, params, dry_run=dry_run)
    except PortalError as pe:
        if args.as_json:
            err.write(json.dumps(pe.to_dict()) + "\n")
        else:
            err.write(f"ERROR [{pe.code}] ({pe.status_code}): {pe.message}\n")
        return 1
    except ValueError as ve:
        err.write(f"ERROR [ERR_CONFIG]: {ve}\n")
        return 2

    if args.as_json:
        out.write(json.dumps(result, indent=2, sort_keys=True) + "\n")
    else:
        out.write(format_human(result) + "\n")
    return 0


def main() -> int:
    return run_cli()
