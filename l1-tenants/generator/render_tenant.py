#!/usr/bin/env python3
"""Deterministic L1 Multi-Tenant Isolation Manifest Renderer.

Thin orchestrator delegating per-domain Kubernetes manifest generation to
l1-tenants/generator/renderers/ while preserving deterministic YAML output.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import jsonschema
import yaml

# Support both direct CLI execution and pytest imports with l1-tenants/generator on sys.path.
_GENERATOR_DIR = str(Path(__file__).resolve().parent)
if _GENERATOR_DIR not in sys.path:
    sys.path.insert(0, _GENERATOR_DIR)

from renderers import (  # noqa: E402
    DB_TIER_RESOURCES,
    TIER_CONTAINER_LIMITS,
    RenderContext,
    render_argocd_manifests,
    render_core_manifests,
    render_database_manifests,
    render_lakehouse_manifests,
    render_networking_manifests,
    render_security_manifests,
)
from renderers import dump_docs as _dump_docs

REPO_ROOT = Path(__file__).resolve().parents[2]
SCHEMA_PATH = REPO_ROOT / "l1-tenants" / "schema" / "tenant.schema.json"
DEFAULT_REPO_URL = "https://github.com/LordGnomish/Platform.git"

__all__ = [
    "DB_TIER_RESOURCES",
    "DEFAULT_REPO_URL",
    "REPO_ROOT",
    "SCHEMA_PATH",
    "TIER_CONTAINER_LIMITS",
    "_dump_docs",
    "load_schema",
    "main",
    "render_manifests",
    "render_tenant_file",
    "validate_tenant_data",
]


def load_schema() -> dict[str, Any]:
    with SCHEMA_PATH.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def validate_tenant_data(data: dict[str, Any], tenant_dir_name: str | None = None) -> None:
    schema = load_schema()
    jsonschema.validate(instance=data, schema=schema)

    if tenant_dir_name is not None:
        expected_dir = "_example" if data["name"] == "example" and tenant_dir_name == "_example" else data["name"]
        if tenant_dir_name != expected_dir:
            raise ValueError(
                f"Tenant directory '{tenant_dir_name}' does not match tenant name '{data['name']}'."
            )


def render_manifests(
    tenant: dict[str, Any],
    tenant_dir_name: str,
    repo_url: str = DEFAULT_REPO_URL,
) -> dict[str, str]:
    ctx = RenderContext.from_tenant(tenant, tenant_dir_name=tenant_dir_name, repo_url=repo_url)
    manifests: dict[str, str] = {}
    for renderer in (
        render_core_manifests,
        render_networking_manifests,
        render_security_manifests,
        render_argocd_manifests,
        render_lakehouse_manifests,
        render_database_manifests,
    ):
        manifests.update(renderer(ctx))
    return dict(sorted(manifests.items()))


def render_tenant_file(
    tenant_yaml_path: Path,
    output_dir: Path | None = None,
    check_only: bool = False,
    repo_url: str = DEFAULT_REPO_URL,
) -> dict[str, str]:
    with tenant_yaml_path.open("r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh)

    if not isinstance(data, dict):
        raise ValueError(f"{tenant_yaml_path} must contain a YAML mapping.")

    tenant_dir_name = tenant_yaml_path.parent.name
    validate_tenant_data(data, tenant_dir_name=tenant_dir_name)
    manifests = render_manifests(data, tenant_dir_name=tenant_dir_name, repo_url=repo_url)

    target_dir = output_dir or (tenant_yaml_path.parent / "generated")
    if check_only:
        for filename, expected_content in manifests.items():
            target_file = target_dir / filename
            if not target_file.exists():
                raise RuntimeError(f"Drift detected: missing generated file {target_file}")
            actual_content = target_file.read_text(encoding="utf-8")
            if actual_content != expected_content:
                raise RuntimeError(f"Drift detected in {target_file}; re-run render_tenant.py")
    else:
        target_dir.mkdir(parents=True, exist_ok=True)
        for filename, content in manifests.items():
            (target_dir / filename).write_text(content, encoding="utf-8")

    return manifests


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Render L1 isolated tenant Kubernetes manifests.")
    parser.add_argument("tenant_yaml", type=Path, help="Path to tenants/<id>/tenant.yaml")
    parser.add_argument("--output-dir", type=Path, default=None, help="Output directory")
    parser.add_argument("--repo-url", type=str, default=DEFAULT_REPO_URL, help="GitOps repository URL")
    parser.add_argument("--check", action="store_true", help="Fail if generated files differ from deterministic render")
    args = parser.parse_args(argv)

    try:
        manifests = render_tenant_file(
            args.tenant_yaml,
            output_dir=args.output_dir,
            check_only=args.check,
            repo_url=args.repo_url,
        )
    except Exception as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    action = "Verified" if args.check else "Rendered"
    print(f"{action} {len(manifests)} manifests for {args.tenant_yaml}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
