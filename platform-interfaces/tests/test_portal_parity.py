"""Comprehensive unit, API, CLI, MCP, security, and 1:1 parity tests for Developer Portal."""

from __future__ import annotations

import io
import json
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
INTERFACES_ROOT = REPO_ROOT / "platform-interfaces"
if str(INTERFACES_ROOT) not in sys.path:
    sys.path.insert(0, str(INTERFACES_ROOT))

from platform_cli.cli import build_parser, run_cli  # noqa: E402
from platform_mcp.server import PlatformMcpEngine, create_mcp_server  # noqa: E402
from portal_core.audit import AuditLogger  # noqa: E402
from portal_core.client import PortalApiClient  # noqa: E402
from portal_core.models import PortalError, Principal  # noqa: E402
from portal_core.registry import (  # noqa: E402
    CAPABILITIES_BY_CLI,
    CAPABILITIES_BY_ID,
    CAPABILITIES_BY_MCP_TOOL,
    CAPABILITY_REGISTRY,
    build_openapi_spec,
)
from portal_core.server import create_portal_server  # noqa: E402
from portal_core.store import PortalStore  # noqa: E402

ADMIN_TOKEN = "test-admin-token-ci-local"
TENANT_ADMIN_TOKEN = "test-tenant-admin-token-ci-local"
TENANT_DEV_TOKEN = "test-tenant-dev-token-ci-local"
AUDITOR_TOKEN = "test-auditor-token-ci-local"
MCP_AUTH_TOKEN = "test-mcp-auth-token-ci-local"


@pytest.fixture()
def portal_env():
    """Start isolated loopback Portal API + MCP HTTP servers for end-to-end testing."""
    api_audit_sink: list[dict[str, Any]] = []
    mcp_audit_sink: list[dict[str, Any]] = []
    store = PortalStore()
    tokens = {
        ADMIN_TOKEN: Principal(actor="admin@example.internal", role="platform-admin"),
        TENANT_ADMIN_TOKEN: Principal(
            actor="tadmin-carol@example.internal",
            role="tenant-admin",
            allowed_tenants=frozenset({"example"}),
        ),
        TENANT_DEV_TOKEN: Principal(
            actor="dev-bob@example.internal",
            role="tenant-developer",
            allowed_tenants=frozenset({"example"}),
        ),
        AUDITOR_TOKEN: Principal(
            actor="auditor@example.internal",
            role="auditor",
            allowed_tenants=frozenset({"example"}),
        ),
    }
    api_server = create_portal_server(
        host="127.0.0.1",
        port=0,
        tokens=tokens,
        store=store,
        audit_logger=AuditLogger(surface="portal-api", stream=io.StringIO(), sink=api_audit_sink),
    )
    api_port = api_server.server_address[1]
    api_thread = threading.Thread(target=api_server.serve_forever, daemon=True)
    api_thread.start()

    api_url = f"http://127.0.0.1:{api_port}"
    mcp_server = create_mcp_server(
        host="127.0.0.1",
        port=0,
        api_url=api_url,
        api_token=ADMIN_TOKEN,
        mcp_auth_token=MCP_AUTH_TOKEN,
        read_only=False,
        audit_logger=AuditLogger(surface="platform-mcp", stream=io.StringIO(), sink=mcp_audit_sink),
    )
    mcp_port = mcp_server.server_address[1]
    mcp_thread = threading.Thread(target=mcp_server.serve_forever, daemon=True)
    mcp_thread.start()

    try:
        yield {
            "api_url": api_url,
            "mcp_url": f"http://127.0.0.1:{mcp_port}",
            "store": store,
            "api_audit": api_audit_sink,
            "mcp_audit": mcp_audit_sink,
        }
    finally:
        mcp_server.shutdown()
        mcp_server.server_close()
        api_server.shutdown()
        api_server.server_close()


def _http_json(
    url: str,
    *,
    method: str = "GET",
    headers: dict[str, str] | None = None,
    body: dict[str, Any] | None = None,
) -> tuple[int, dict[str, Any]]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req_headers = dict(headers or {})
    if data is not None:
        req_headers.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        return exc.code, json.loads(raw) if raw else {}


def test_full_three_surface_parity_and_cloudevents_contract() -> None:
    """Every registered Portal capability must exist in OpenAPI, CLI, MCP, and Kafka contract."""
    assert len(CAPABILITY_REGISTRY) == len(CAPABILITIES_BY_ID)
    assert len(CAPABILITY_REGISTRY) == len(CAPABILITIES_BY_CLI)
    assert len(CAPABILITY_REGISTRY) == len(CAPABILITIES_BY_MCP_TOOL)
    assert len(CAPABILITY_REGISTRY) >= 35

    spec = build_openapi_spec("1.0.0")
    assert spec["openapi"] == "3.1.0"

    parser = build_parser()
    cli_commands: set[tuple[str, str]] = set()
    for action in parser._actions:
        if hasattr(action, "choices") and isinstance(action.choices, dict):
            for group_name, group_parser in action.choices.items():
                for sub_action in group_parser._actions:
                    if hasattr(sub_action, "choices") and isinstance(sub_action.choices, dict):
                        for cmd_name in sub_action.choices:
                            cli_commands.add((group_name, cmd_name))

    dummy_client = PortalApiClient("http://127.0.0.1:8780", ADMIN_TOKEN)
    mcp_engine = PlatformMcpEngine(dummy_client)
    mcp_resp = mcp_engine.handle_jsonrpc({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    assert mcp_resp is not None
    mcp_tools = {t["name"]: t for t in mcp_resp["result"]["tools"]}

    for cap in CAPABILITY_REGISTRY:
        assert cap.path in spec["paths"], f"Missing OpenAPI path {cap.path}"
        op = spec["paths"][cap.path][cap.method.lower()]
        assert op["operationId"] == cap.operation_id
        assert op["x-cli-command"] == f"platform {cap.cli_group} {cap.cli_command}"
        assert op["x-mcp-tool"] == cap.mcp_tool

        assert (cap.cli_group, cap.cli_command) in cli_commands, (
            f"Missing CLI command for {cap.operation_id}"
        )

        assert cap.mcp_tool in mcp_tools, f"Missing MCP tool for {cap.operation_id}"
        tool = mcp_tools[cap.mcp_tool]
        ann = tool["annotations"]
        assert ann["readOnlyHint"] is cap.read_only
        assert ann["destructiveHint"] is cap.destructive
        assert "idempotentHint" in ann
        assert ann["openWorldHint"] is False

        if not cap.read_only:
            assert cap.event_type and cap.event_type.startswith("io.sovereign.platform.portal.")
            assert cap.kafka_topic_pattern
            assert (
                cap.kafka_topic_pattern.startswith("{tenant_id}.")
                or cap.kafka_topic_pattern.startswith("platform.")
            ), f"Invalid Kafka topic pattern: {cap.kafka_topic_pattern}"
            assert "x-event-gateway" in op


def test_api_auth_rbac_and_tenant_isolation(portal_env: dict[str, Any]) -> None:
    api_url = portal_env["api_url"]

    status, body = _http_json(f"{api_url}/api/v1/portal/tenants")
    assert status == 401
    assert body["error"]["code"] == "ERR_UNAUTHORIZED"

    h_status, h_body = _http_json(f"{api_url}/healthz")
    assert h_status == 200
    assert h_body["status"] == "ok"
    assert h_body["capability_count"] == len(CAPABILITY_REGISTRY)
    assert h_body["upstream"]["event_gateway"] == "connected"

    admin = PortalApiClient(api_url, ADMIN_TOKEN)
    created = admin.invoke(
        "tenant_create",
        {"tenant_id": "beta", "tier": "dedicated", "owner": "beta-team@example.internal"},
    )
    assert created["tenant"]["tenant_id"] == "beta"
    assert created["event"]["specversion"] == "1.0"
    assert created["event"]["kafkatopic"] == "platform.portal.govern.events.v1"

    dev = PortalApiClient(api_url, TENANT_DEV_TOKEN)
    with pytest.raises(PortalError) as exc:
        dev.invoke("tenant_get", {"tenant_id": "beta"})
    assert exc.value.status_code == 403
    assert exc.value.code == "ERR_FORBIDDEN_TENANT"

    with pytest.raises(PortalError) as exc2:
        dev.invoke(
            "tenant_create",
            {"tenant_id": "gamma", "tier": "sandbox", "owner": "gamma@example.internal"},
        )
    assert exc2.value.status_code == 403

    auditor = PortalApiClient(api_url, AUDITOR_TOKEN)
    with pytest.raises(PortalError) as exc3:
        auditor.invoke(
            "preview_create",
            {"tenant_id": "example", "repository": "orders", "pr_number": 99},
        )
    assert exc3.value.status_code == 403
    assert exc3.value.code == "ERR_FORBIDDEN_ROLE"


def test_api_validation_kafka_prefix_dry_run_and_all_domains(portal_env: dict[str, Any]) -> None:
    admin = PortalApiClient(portal_env["api_url"], ADMIN_TOKEN)

    with pytest.raises(PortalError) as exc:
        admin.invoke("tenant_get", {"tenant_id": "INVALID_UPPER"})
    assert exc.value.status_code == 422
    assert exc.value.code == "ERR_SCHEMA_VALIDATION"

    with pytest.raises(PortalError) as exc_topic:
        admin.invoke(
            "event_exposure_create",
            {
                "tenant_id": "example",
                "name": "bad-topic",
                "kafka_topic": "other.events.v1",
                "schema_format": "cloudevents-json",
            },
        )
    assert exc_topic.value.status_code == 422
    assert exc_topic.value.code == "ERR_INVALID_TOPIC_PREFIX"

    before_events = admin.list_events()["count"]
    dry = admin.invoke(
        "preview_destroy",
        {"preview_id": "prv-example-42", "tenant_id": "example"},
        dry_run=True,
    )
    assert dry["dry_run"] is True
    assert admin.list_events()["count"] == before_events
    assert admin.invoke("preview_list", {"tenant_id": "example"})["count"] == 1

    api_reg = admin.invoke(
        "api_registration_create",
        {
            "tenant_id": "example",
            "name": "billing-api",
            "base_path": "/api/v1/billing",
            "upstream_service": "billing.tenant-example.svc:8080",
            "auth_mode": "oidc-jwt",
        },
    )
    assert api_reg["event"]["kafkatopic"] == "example.portal.discover.events.v1"

    evt_exp = admin.invoke(
        "event_exposure_create",
        {
            "tenant_id": "example",
            "name": "billing-events",
            "kafka_topic": "example.billing.events.v1",
            "schema_format": "cloudevents-json",
        },
    )
    assert evt_exp["event"]["kafkatopic"] == "example.portal.discover.events.v1"

    dp = admin.invoke(
        "data_product_publish",
        {
            "tenant_id": "example",
            "name": "billing-ledger",
            "catalog": "example_catalog",
            "tables": ["finance.ledger"],
            "classification": "confidential",
        },
    )
    assert dp["event"]["kafkatopic"] == "example.portal.dataspace.events.v1"

    grant = admin.invoke(
        "data_product_grant_access",
        {
            "product_id": dp["data_product"]["product_id"],
            "tenant_id": "example",
            "consumer_tenant_id": "example",
            "purpose": "Monthly FinOps reconciliation",
        },
    )
    assert grant["grant"]["access_mode"] == "read-only"

    route = admin.invoke(
        "ai_route_create",
        {
            "tenant_id": "example",
            "name": "analytics-llm",
            "model": "sovereign-llm-70b",
            "tokens_per_minute": 80000,
            "monthly_budget_usd": 1200,
            "pii_guardrail": "strict-redact",
        },
    )
    assert route["event"]["kafkatopic"] == "example.portal.ai-gateway.events.v1"

    guard = admin.invoke(
        "ai_route_guardrail_update",
        {
            "route_id": route["route"]["route_id"],
            "tenant_id": "example",
            "pii_guardrail": "block",
            "blocked_entities": ["IBAN", "SSN", "CREDIT_CARD"],
        },
    )
    assert guard["route"]["pii_guardrail"] == "block"

    genie = admin.invoke(
        "genie_provision",
        {
            "tenant_id": "example",
            "name": "finance-genie",
            "allowed_tables": ["finance.ledger"],
            "ai_model_route": route["route"]["route_id"],
        },
    )
    assert genie["instance"]["mode"] == "read-only"
    assert genie["event"]["kafkatopic"] == "example.portal.genie.events.v1"

    revoked = admin.invoke(
        "genie_revoke",
        {"instance_id": genie["instance"]["instance_id"], "tenant_id": "example"},
    )
    assert revoked["revoked"]["status"] == "revoked"

    dr = admin.invoke("dr_drill_trigger", {"scope": "platform-control-plane", "rto_target_minutes": 20})
    assert dr["event"]["kafkatopic"] == "platform.portal.dr.events.v1"
    fetched_dr = admin.invoke("dr_drill_get", {"drill_id": dr["drill"]["drill_id"]})
    assert fetched_dr["drill"]["status"] == "running"

    scorecard = admin.invoke("finops_scorecard_get", {"tenant_id": "example"})
    assert scorecard["tenant_id"] == "example"
    assert scorecard["mtd_spend"] > 0

    mutating_audits = [a for a in portal_env["api_audit"] if a["mutating"] and a["outcome"] == "success"]
    assert len(mutating_audits) >= 8


def test_cli_json_table_dry_run_and_exit_codes(portal_env: dict[str, Any]) -> None:
    api_url = portal_env["api_url"]
    env = {"PLATFORM_API_TOKEN": ADMIN_TOKEN}

    err_buf = io.StringIO()
    rc = run_cli(["--api-url", api_url, "health", "status"], stdout=io.StringIO(), stderr=err_buf, env={})
    assert rc == 2
    assert "PLATFORM_API_TOKEN" in err_buf.getvalue()

    out_buf = io.StringIO()
    rc = run_cli(["--api-url", api_url, "--json", "tenant", "list"], stdout=out_buf, stderr=io.StringIO(), env=env)
    assert rc == 0
    parsed = json.loads(out_buf.getvalue())
    assert parsed["count"] == 1
    assert parsed["tenants"][0]["tenant_id"] == "example"

    out_table = io.StringIO()
    rc = run_cli(
        ["--api-url", api_url, "finops", "scorecard", "--tenant-id", "example"],
        stdout=out_table,
        stderr=io.StringIO(),
        env=env,
    )
    assert rc == 0
    assert "mtd_spend" in out_table.getvalue()

    out_dry = io.StringIO()
    rc = run_cli(
        [
            "--api-url",
            api_url,
            "--json",
            "preview",
            "destroy",
            "--preview-id",
            "prv-example-42",
            "--tenant-id",
            "example",
            "--dry-run",
        ],
        stdout=out_dry,
        stderr=io.StringIO(),
        env=env,
    )
    assert rc == 0
    assert json.loads(out_dry.getvalue())["dry_run"] is True

    err_404 = io.StringIO()
    rc = run_cli(
        ["--api-url", api_url, "--json", "tenant", "get", "--tenant-id", "missing-tenant"],
        stdout=io.StringIO(),
        stderr=err_404,
        env=env,
    )
    assert rc == 1
    assert json.loads(err_404.getvalue())["error"]["code"] == "ERR_NOT_FOUND"


def test_mcp_http_healthz_tools_auth_and_dns_rebinding(portal_env: dict[str, Any]) -> None:
    mcp_url = portal_env["mcp_url"]
    auth_headers = {"Authorization": f"Bearer {MCP_AUTH_TOKEN}"}

    status, health = _http_json(f"{mcp_url}/healthz")
    assert status == 200
    assert health["status"] == "ok"
    assert health["tool_count"] == len(CAPABILITY_REGISTRY)
    assert health["upstream"]["status"] == "ok"

    status_401, _ = _http_json(
        f"{mcp_url}/mcp",
        method="POST",
        body={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
    )
    assert status_401 == 401

    status_403, _ = _http_json(
        f"{mcp_url}/mcp",
        method="POST",
        headers={**auth_headers, "Host": "evil.attacker.invalid"},
        body={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
    )
    assert status_403 == 403

    status_list, list_resp = _http_json(
        f"{mcp_url}/mcp",
        method="POST",
        headers=auth_headers,
        body={"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
    )
    assert status_list == 200
    assert len(list_resp["result"]["tools"]) == len(CAPABILITY_REGISTRY)

    status_call, call_resp = _http_json(
        f"{mcp_url}/mcp",
        method="POST",
        headers=auth_headers,
        body={
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {
                "name": "portal_preview_create",
                "arguments": {
                    "tenant_id": "example",
                    "repository": "checkout-svc",
                    "pr_number": 77,
                    "ttl_hours": 12,
                },
            },
        },
    )
    assert status_call == 200
    assert call_resp["result"]["isError"] is False
    payload = json.loads(call_resp["result"]["content"][0]["text"])
    assert payload["preview"]["preview_id"] == "prv-example-77"
    assert any(a["operation"] == "preview_create" and a["outcome"] == "success" for a in portal_env["mcp_audit"])


def test_mcp_read_only_safety_switch(portal_env: dict[str, Any]) -> None:
    audit_sink: list[dict[str, Any]] = []
    client = PortalApiClient(portal_env["api_url"], ADMIN_TOKEN)
    ro_engine = PlatformMcpEngine(
        client,
        read_only=True,
        audit_logger=AuditLogger(surface="platform-mcp", stream=io.StringIO(), sink=audit_sink),
    )

    ok = ro_engine.handle_jsonrpc(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "portal_tenant_list", "arguments": {}},
        }
    )
    assert ok is not None and ok["result"]["isError"] is False

    blocked = ro_engine.handle_jsonrpc(
        {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {
                "name": "portal_preview_destroy",
                "arguments": {"preview_id": "prv-example-42", "tenant_id": "example"},
            },
        }
    )
    assert blocked is not None and blocked["result"]["isError"] is True
    err_payload = json.loads(blocked["result"]["content"][0]["text"])
    assert err_payload["error"]["code"] == "ERR_READ_ONLY_MODE"
    assert any(a["outcome"] == "blocked_read_only" for a in audit_sink)


def test_mcp_dockerfile_hardening_and_zero_personal_refs() -> None:
    dockerfile = (INTERFACES_ROOT / "platform_mcp" / "Dockerfile").read_text(encoding="utf-8")
    assert "USER 65532:65532" in dockerfile
    assert "PLATFORM_MCP_HOST=127.0.0.1" in dockerfile
    assert "HEALTHCHECK" in dockerfile
    assert "/healthz" in dockerfile
    assert "--no-cache-dir" in dockerfile

    forbidden = ("iphofen", "supermicro", "lifetimeinprint", "proxmox-home")
    for path in (
        list((INTERFACES_ROOT / "portal_core").rglob("*.py"))
        + list((INTERFACES_ROOT / "platform_cli").rglob("*.py"))
        + list((INTERFACES_ROOT / "platform_mcp").rglob("*.py"))
        + [
            REPO_ROOT / "docs" / "adr" / "ADR-006-portal-ui-cli-mcp-parity.md",
            REPO_ROOT / "docs" / "adr" / "ADR-007-sovereign-database-layer.md",
        ]
    ):
        text = path.read_text(encoding="utf-8").lower()
        for word in forbidden:
            assert word not in text, f"Forbidden personal reference '{word}' found in {path}"


def test_database_capabilities_api_cli_mcp_rbac_sod_and_cloudevents(portal_env: dict[str, Any]) -> None:
    admin_client = PortalApiClient(portal_env["api_url"], ADMIN_TOKEN)
    tenant_admin_client = PortalApiClient(portal_env["api_url"], TENANT_ADMIN_TOKEN)
    dev_client = PortalApiClient(portal_env["api_url"], TENANT_DEV_TOKEN)
    auditor_client = PortalApiClient(portal_env["api_url"], AUDITOR_TOKEN)

    # 1. List seeded databases & filter by engine
    listed = dev_client.invoke("database_list", {"tenant_id": "example"})
    assert listed["count"] >= 2
    pg_only = dev_client.invoke("database_list", {"tenant_id": "example", "engine": "postgres-pgvector"})
    assert pg_only["count"] == 1
    assert pg_only["databases"][0]["pgvector_enabled"] is True

    # 2. Auditor cannot provision
    with pytest.raises(PortalError) as exc_auditor:
        auditor_client.invoke(
            "database_provision",
            {
                "tenant_id": "example",
                "name": "audit-denied",
                "engine": "valkey",
                "tier": "sandbox",
                "storage_gb": 5,
            },
        )
    assert exc_auditor.value.code == "ERR_FORBIDDEN_ROLE"

    # 2b. Tenant developer cannot provision databases (least-privilege RBAC)
    with pytest.raises(PortalError) as exc_dev:
        dev_client.invoke(
            "database_provision",
            {
                "tenant_id": "example",
                "name": "dev-denied",
                "engine": "valkey",
                "tier": "sandbox",
                "storage_gb": 5,
            },
        )
    assert exc_dev.value.code == "ERR_FORBIDDEN_ROLE"

    # 3. Provision with --dry-run (no state mutation, no event emitted)
    events_before = len(admin_client.list_events("example")["events"])
    dry_res = tenant_admin_client.invoke(
        "database_provision",
        {
            "tenant_id": "example",
            "name": "orders-cache",
            "engine": "valkey",
            "tier": "standard",
            "storage_gb": 10,
            "backup_enabled": True,
        },
        dry_run=True,
    )
    assert dry_res["dry_run"] is True
    assert dry_res["kafka_topic"] == "example.portal.database.events.v1"
    assert len(admin_client.list_events("example")["events"]) == events_before

    # 4. Provision via CLI with --json and boolean flag
    stdout_buf = io.StringIO()
    stderr_buf = io.StringIO()
    rc = run_cli(
        [
            "--api-url",
            portal_env["api_url"],
            "--json",
            "database",
            "provision",
            "--tenant-id",
            "example",
            "--name",
            "rag-pg",
            "--engine",
            "postgres-pgvector",
            "--tier",
            "standard",
            "--storage-gb",
            "40",
            "--pgvector-enabled",
            "true",
            "--backup-enabled",
            "true",
        ],
        stdout=stdout_buf,
        stderr=stderr_buf,
        env={"PLATFORM_API_TOKEN": TENANT_ADMIN_TOKEN},
    )
    assert rc == 0, stderr_buf.getvalue()
    prov_payload = json.loads(stdout_buf.getvalue())
    db_id = prov_payload["database"]["database_id"]
    assert prov_payload["database"]["pgvector_enabled"] is True
    assert prov_payload["event"]["kafkatopic"] == "example.portal.database.events.v1"
    assert prov_payload["event"]["type"] == "io.sovereign.platform.portal.database.provisioned.v1"

    # 5. On-demand backup rejects cross-tenant bucket override, succeeds for tenant bucket
    with pytest.raises(PortalError) as exc_bucket:
        tenant_admin_client.invoke(
            "database_backup",
            {
                "database_id": db_id,
                "tenant_id": "example",
                "target_bucket": "s3://tenant-other-backups/cnpg",
            },
        )
    assert exc_bucket.value.code == "ERR_FORBIDDEN_TENANT"

    bkp_res = tenant_admin_client.invoke(
        "database_backup",
        {
            "database_id": db_id,
            "tenant_id": "example",
            "reason": "pre-migration snapshot",
        },
    )
    assert bkp_res["backup"]["encryption"] == "AES256"
    assert bkp_res["event"]["kafkatopic"] == "example.portal.database.events.v1"

    # 6. Destructive delete blocks tenant-developer and enforces separation of duties for tenant-admin
    with pytest.raises(PortalError) as exc_dev_del:
        dev_client.invoke(
            "database_delete",
            {
                "database_id": db_id,
                "tenant_id": "example",
                "approved_by": "lead-alice@example.internal",
                "reason": "cleanup test",
            },
        )
    assert exc_dev_del.value.code == "ERR_FORBIDDEN_ROLE"

    with pytest.raises(PortalError) as exc_sod:
        tenant_admin_client.invoke(
            "database_delete",
            {
                "database_id": db_id,
                "tenant_id": "example",
                "approved_by": "tadmin-carol@example.internal",
                "reason": "cleanup test",
            },
        )
    assert exc_sod.value.code == "ERR_SEPARATION_OF_DUTIES"

    # 7. MCP read-only mode blocks destructive portal_database_delete
    ro_engine = PlatformMcpEngine(
        PortalApiClient(portal_env["api_url"], ADMIN_TOKEN),
        read_only=True,
        audit_logger=AuditLogger(surface="platform-mcp", stream=io.StringIO(), sink=[]),
    )
    ro_blocked = ro_engine.handle_jsonrpc(
        {
            "jsonrpc": "2.0",
            "id": 99,
            "method": "tools/call",
            "params": {
                "name": "portal_database_delete",
                "arguments": {
                    "database_id": db_id,
                    "tenant_id": "example",
                    "approved_by": "lead-alice@example.internal",
                    "reason": "decommission test",
                },
            },
        }
    )
    assert ro_blocked is not None and ro_blocked["result"]["isError"] is True
    assert json.loads(ro_blocked["result"]["content"][0]["text"])["error"]["code"] == "ERR_READ_ONLY_MODE"

    # 8. Delete with valid peer approver succeeds and emits CloudEvent
    del_res = tenant_admin_client.invoke(
        "database_delete",
        {
            "database_id": db_id,
            "tenant_id": "example",
            "approved_by": "lead-alice@example.internal",
            "reason": "decommission after verification",
        },
    )
    assert del_res["deleted"]["status"] == "decommissioned"
    assert del_res["deleted"]["approved_by"] == "lead-alice@example.internal"
    assert del_res["event"]["kafkatopic"] == "example.portal.database.events.v1"
    assert del_res["event"]["type"] == "io.sovereign.platform.portal.database.deleted.v1"


def test_repository_protocols_and_custom_repository_injection() -> None:
    from portal_core.http_base import (
        authenticate_bearer_map,
        is_host_header_allowed,
        verify_bearer_token,
    )
    from portal_core.protocols import (
        DatabaseRepository,
        EventGatewayPublisher,
        InMemoryEventGatewayPublisher,
        InMemoryStateRepository,
        StateRepository,
        TenantRepository,
        WorkloadRepository,
    )

    repo = InMemoryStateRepository()
    pub = InMemoryEventGatewayPublisher()
    assert isinstance(repo, TenantRepository)
    assert isinstance(repo, DatabaseRepository)
    assert isinstance(repo, WorkloadRepository)
    assert isinstance(repo, StateRepository)
    assert isinstance(pub, EventGatewayPublisher)

    store = PortalStore(publisher=pub, repository=repo)
    assert store.repository is repo
    assert repo.get_tenant("example") is not None
    assert len(repo.list_databases()) >= 2
    assert len(repo.list_deployments()) >= 1

    # Verify shared http_base auth & host allowlist helpers
    assert verify_bearer_token("Bearer secret-123", "secret-123") is True
    assert verify_bearer_token("Bearer wrong", "secret-123") is False
    assert verify_bearer_token("Basic abc", "secret-123") is False
    assert authenticate_bearer_map("Bearer tok-a", {"tok-a": "alice", "tok-b": "bob"}) == "alice"
    assert authenticate_bearer_map("Bearer tok-z", {"tok-a": "alice"}) is None
    allowed = frozenset({"127.0.0.1", "localhost", "[::1]"})
    assert is_host_header_allowed("127.0.0.1:8790", allowed) is True
    assert is_host_header_allowed("[::1]:8790", allowed) is True
    assert is_host_header_allowed("evil.example.com", allowed) is False
