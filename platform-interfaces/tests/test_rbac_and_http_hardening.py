"""Parameterized RBAC (4 roles x 45 capabilities), tenant isolation, and HTTP hardening tests."""

from __future__ import annotations

import http.client
import io
import json
import sys
import threading
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
INTERFACES_ROOT = REPO_ROOT / "platform-interfaces"
if str(INTERFACES_ROOT) not in sys.path:
    sys.path.insert(0, str(INTERFACES_ROOT))

from platform_mcp.server import create_mcp_server  # noqa: E402
from portal_core.audit import AuditLogger  # noqa: E402
from portal_core.capabilities import (  # noqa: E402
    ALL_ROLES,
    ROLE_AUDITOR,
    ROLE_PLATFORM_ADMIN,
    ROLE_TENANT_ADMIN,
    ROLE_TENANT_DEVELOPER,
)
from portal_core.http_base import (  # noqa: E402
    SECURITY_HEADERS,
    SlidingWindowRateLimiter,
    authenticate_bearer_map,
    verify_bearer_token,
)
from portal_core.models import PortalError, Principal  # noqa: E402
from portal_core.registry import CAPABILITY_REGISTRY, CapabilitySpec  # noqa: E402
from portal_core.server import create_portal_server  # noqa: E402
from portal_core.store import PortalStore  # noqa: E402

ROLES_ORDERED = (
    ROLE_PLATFORM_ADMIN,
    ROLE_TENANT_ADMIN,
    ROLE_TENANT_DEVELOPER,
    ROLE_AUDITOR,
)


def _make_principal(role: str, allowed_tenants: frozenset[str] = frozenset({"example"})) -> Principal:
    if role == ROLE_PLATFORM_ADMIN:
        return Principal(actor="platform-admin@example.internal", role=role, allowed_tenants=frozenset())
    return Principal(actor=f"{role}@example.internal", role=role, allowed_tenants=allowed_tenants)


def _sample_params_for(spec: CapabilitySpec, tenant_id: str = "example") -> dict[str, Any]:
    """Return valid sample parameters for every capability in CAPABILITY_REGISTRY (using seeded fixtures)."""
    op = spec.operation_id
    samples: dict[str, dict[str, Any]] = {
        "health_status": {},
        "workspace_summary_get": {},
        "tenant_list": {},
        "tenant_get": {"tenant_id": tenant_id},
        "tenant_create": {
            "tenant_id": "rbac-new-tenant",
            "tier": "standard",
            "owner": "team-rbac@example.internal",
        },
        "tenant_quota_get": {"tenant_id": tenant_id},
        "access_request_list": {"tenant_id": tenant_id},
        "approval_decide": {
            "approval_id": "apr-001",
            "decision": "approved",
            "reason": "RBAC dry-run verification",
        },
        "catalog_search": {"tenant_id": tenant_id},
        "api_registration_list": {"tenant_id": tenant_id},
        "api_registration_create": {
            "tenant_id": tenant_id,
            "name": "rbac-api",
            "base_path": "/api/v1/rbac",
            "upstream_service": f"rbac-svc.tenant-{tenant_id}.svc.cluster.local:8080",
            "auth_mode": "oidc-jwt",
            "rate_limit_rpm": 600,
        },
        "event_exposure_list": {"tenant_id": tenant_id},
        "event_exposure_create": {
            "tenant_id": tenant_id,
            "name": "rbac-events",
            "kafka_topic": f"{tenant_id}.rbac.events.v1",
            "schema_format": "cloudevents-json",
            "partitions": 3,
        },
        "data_product_list": {"tenant_id": tenant_id},
        "data_product_publish": {
            "tenant_id": tenant_id,
            "name": "rbac_dp",
            "catalog": f"iceberg_tenant_{tenant_id}",
            "tables": [f"tenant_{tenant_id}.rbac_dp"],
            "classification": "internal",
        },
        "data_product_grant_access": {
            "product_id": "dp-example-orders",
            "tenant_id": tenant_id,
            "consumer_tenant_id": "analytics",
            "purpose": "RBAC verification",
        },
        "ai_route_list": {"tenant_id": tenant_id},
        "ai_route_create": {
            "tenant_id": tenant_id,
            "name": "rbac-route",
            "model": "vllm-llama3-70b",
            "tokens_per_minute": 10000,
            "monthly_budget_usd": 500,
        },
        "ai_route_update": {
            "route_id": "route-example-default",
            "tenant_id": tenant_id,
            "tokens_per_minute": 20000,
        },
        "ai_route_guardrail_update": {
            "route_id": "route-example-default",
            "tenant_id": tenant_id,
            "pii_guardrail": "strict-redact",
            "blocked_entities": ["IBAN", "SSN"],
        },
        "genie_list": {"tenant_id": tenant_id},
        "genie_provision": {
            "tenant_id": tenant_id,
            "name": "rbac-genie",
            "allowed_tables": [f"tenant_{tenant_id}.orders_summary"],
            "ai_model_route": "route-example-default",
            "max_rows": 100,
        },
        "genie_revoke": {
            "instance_id": "genie-example-sales",
            "tenant_id": tenant_id,
        },
        "ai_agent_list": {"tenant_id": tenant_id},
        "ai_agent_register": {
            "tenant_id": tenant_id,
            "name": "rbac-agent",
            "ai_route": "route-example-default",
            "permitted_tools": ["portal_health_status"],
            "access_level": "read-only",
        },
        "golden_path_list": {},
        "golden_path_execute": {
            "template_id": "deploy-workload",
            "tenant_id": tenant_id,
            "service_name": "rbac-svc",
            "repository": "rbac-svc-repo",
        },
        "preview_list": {"tenant_id": tenant_id},
        "preview_create": {
            "tenant_id": tenant_id,
            "repository": "orders-api",
            "pr_number": 77,
        },
        "preview_destroy": {
            "preview_id": "prv-example-42",
            "tenant_id": tenant_id,
        },
        "finops_scorecard_get": {"tenant_id": tenant_id},
        "finops_anomalies_list": {"tenant_id": tenant_id},
        "security_posture_get": {"tenant_id": tenant_id},
        "security_findings_list": {"tenant_id": tenant_id},
        "security_finding_triage": {
            "finding_id": "sec-001",
            "tenant_id": tenant_id,
            "status": "triaged",
            "assignee": "secops@example.internal",
            "note": "RBAC dry-run triage",
        },
        "deployment_list": {"tenant_id": tenant_id},
        "deployment_rollback": {
            "deployment_id": "dep-example-api",
            "tenant_id": tenant_id,
            "target_revision": "deadbee",
            "reason": "RBAC dry-run rollback",
        },
        "incident_list": {"tenant_id": tenant_id},
        "dr_drill_list": {"tenant_id": tenant_id},
        "dr_drill_trigger": {
            "scope": "tenant-state",
            "tenant_id": tenant_id,
            "rto_target_minutes": 30,
        },
        "dr_drill_get": {"drill_id": "dr-2026-001"},
        "database_list": {"tenant_id": tenant_id},
        "database_provision": {
            "tenant_id": tenant_id,
            "name": "rbac-db",
            "engine": "valkey",
            "tier": "sandbox",
            "storage_gb": 5,
        },
        "database_backup": {
            "database_id": "db-example-pg",
            "tenant_id": tenant_id,
            "reason": "RBAC dry-run backup",
        },
        "database_delete": {
            "database_id": "db-example-pg",
            "tenant_id": tenant_id,
            "approved_by": "approver@example.internal",
            "reason": "RBAC dry-run delete",
        },
    }
    assert op in samples, f"Missing sample payload for capability '{op}'"
    return samples[op]


def test_capability_registry_rbac_invariants() -> None:
    assert len(CAPABILITY_REGISTRY) == 45
    for spec in CAPABILITY_REGISTRY:
        assert spec.allowed_roles, f"{spec.operation_id} has empty allowed_roles"
        assert spec.allowed_roles <= ALL_ROLES, f"{spec.operation_id} has unknown roles: {spec.allowed_roles}"
        assert ROLE_PLATFORM_ADMIN in spec.allowed_roles
        if not spec.read_only:
            assert ROLE_AUDITOR not in spec.allowed_roles, f"Auditor permitted on mutating op {spec.operation_id}"
        if spec.destructive:
            assert (
                ROLE_TENANT_DEVELOPER not in spec.allowed_roles
            ), f"Developer permitted on destructive op {spec.operation_id}"


@pytest.mark.parametrize("role", ROLES_ORDERED)
@pytest.mark.parametrize("spec", CAPABILITY_REGISTRY, ids=[c.operation_id for c in CAPABILITY_REGISTRY])
def test_rbac_matrix_all_roles_x_all_capabilities(role: str, spec: CapabilitySpec) -> None:
    """Every (role, capability) pair (4 x 45 = 180) must enforce declarative allowed_roles."""
    store = PortalStore()
    principal = _make_principal(role)
    params = _sample_params_for(spec, tenant_id="example")

    if role not in spec.allowed_roles:
        with pytest.raises(PortalError) as exc:
            store.execute(spec.operation_id, params, principal, dry_run=True)
        assert exc.value.code == "ERR_FORBIDDEN_ROLE"
        assert exc.value.status_code == 403
    else:
        result, _ = store.execute(spec.operation_id, params, principal, dry_run=True)
        assert isinstance(result, dict)


@pytest.mark.parametrize(
    "spec",
    [c for c in CAPABILITY_REGISTRY if c.tenant_scoped],
    ids=[c.operation_id for c in CAPABILITY_REGISTRY if c.tenant_scoped],
)
@pytest.mark.parametrize("role", (ROLE_TENANT_ADMIN, ROLE_TENANT_DEVELOPER, ROLE_AUDITOR))
def test_tenant_scoped_capabilities_fail_closed_on_missing_or_foreign_tenant(
    spec: CapabilitySpec, role: str
) -> None:
    """Non-platform-admin principals must fail closed when tenant_id is omitted or foreign."""
    if role not in spec.allowed_roles:
        return

    store = PortalStore()
    principal = _make_principal(role, allowed_tenants=frozenset({"example"}))

    # 1. Foreign tenant_id must always be rejected with 403 ERR_FORBIDDEN_TENANT
    foreign_params = _sample_params_for(spec, tenant_id="other-tenant")
    with pytest.raises(PortalError) as exc_foreign:
        store.execute(spec.operation_id, foreign_params, principal, dry_run=True)
    assert exc_foreign.value.code == "ERR_FORBIDDEN_TENANT"
    assert exc_foreign.value.status_code == 403

    # 2. Omitted tenant_id (None) must always fail closed with 403 ERR_FORBIDDEN_TENANT
    missing_tid_params = {k: v for k, v in _sample_params_for(spec, tenant_id="example").items() if k != "tenant_id"}
    with pytest.raises(PortalError) as exc_missing:
        store.execute(spec.operation_id, missing_tid_params, principal, dry_run=True)
    assert exc_missing.value.code == "ERR_FORBIDDEN_TENANT"
    assert exc_missing.value.status_code == 403


def test_platform_admin_can_list_databases_across_tenants_without_tenant_id() -> None:
    store = PortalStore()
    admin = _make_principal(ROLE_PLATFORM_ADMIN)
    res, _ = store.execute("database_list", {}, admin)
    assert res["count"] >= 2


def test_dr_drill_platform_control_plane_restricted_to_platform_admin() -> None:
    store = PortalStore()
    tadmin = _make_principal(ROLE_TENANT_ADMIN)
    with pytest.raises(PortalError) as exc:
        store.execute("dr_drill_trigger", {"scope": "platform-control-plane"}, tadmin, dry_run=True)
    assert exc.value.code == "ERR_FORBIDDEN_ROLE"
    assert exc.value.status_code == 403


def test_verify_bearer_token_rejects_empty_and_whitespace_expected_token() -> None:
    assert verify_bearer_token("Bearer secret", "secret") is True
    assert verify_bearer_token("Bearer secret", "") is False
    assert verify_bearer_token("Bearer ", "") is False
    assert verify_bearer_token("Bearer   ", "   ") is False
    assert verify_bearer_token("Bearer secret", "   ") is False
    assert verify_bearer_token(None, "") is False
    assert authenticate_bearer_map("Bearer anything", {"": "bad", "   ": "bad2"}) is None


def test_sliding_window_rate_limiter_unit_and_bounded_state() -> None:
    limiter = SlidingWindowRateLimiter(max_requests=2, window_seconds=10.0, max_clients=2)
    assert limiter.allow("10.0.0.1", now=100.0) == (True, 0)
    assert limiter.allow("10.0.0.1", now=101.0) == (True, 0)
    allowed, retry_after = limiter.allow("10.0.0.1", now=102.0)
    assert allowed is False
    assert retry_after >= 1

    # After window expires, requests are allowed again
    assert limiter.allow("10.0.0.1", now=111.0) == (True, 0)

    # Bounded client map never exceeds max_clients
    assert limiter.allow("10.0.0.2", now=111.0) == (True, 0)
    assert limiter.allow("10.0.0.3", now=111.0) == (True, 0)
    assert len(limiter._clients) <= 2


def test_portal_api_server_rejects_disallowed_host_headers_and_enforces_rate_limit() -> None:
    token = "test-hardening-token"
    audit_records: list[dict[str, Any]] = []
    limiter = SlidingWindowRateLimiter(max_requests=3, window_seconds=60.0)
    server = create_portal_server(
        host="127.0.0.1",
        port=0,
        tokens={token: _make_principal(ROLE_PLATFORM_ADMIN)},
        audit_logger=AuditLogger(surface="portal-api-test", stream=io.StringIO(), sink=audit_records),
        max_workers=4,
        request_timeout=5.0,
        rate_limiter=limiter,
    )
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        # Verify bounded pool & timeout settings
        assert server.max_workers == 4
        assert server.request_timeout == 5.0

        # 1. Disallowed Host header rejected with 403 ERR_FORBIDDEN_HOST on all endpoints
        for target_path in ("/healthz", "/openapi.json", "/api/v1/portal/tenants"):
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            conn.request(
                "GET",
                target_path,
                headers={"Host": "evil.attacker.example", "Authorization": f"Bearer {token}"},
            )
            resp = conn.getresponse()
            body = json.loads(resp.read().decode("utf-8"))
            assert resp.status == 403
            assert body["error"]["code"] == "ERR_FORBIDDEN_HOST"
            for hdr, val in SECURITY_HEADERS:
                assert resp.getheader(hdr) == val
            conn.close()

        assert any(r.get("error_code") == "ERR_FORBIDDEN_HOST" for r in audit_records)

        # 2. Allowed Host header succeeds up to rate limit (3), then returns 429 Too Many Requests
        for i in range(3):
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            conn.request("GET", "/healthz", headers={"Host": f"127.0.0.1:{port}"})
            resp = conn.getresponse()
            assert resp.status == 200, f"Request {i + 1} expected 200, got {resp.status}"
            resp.read()
            conn.close()

        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn.request("GET", "/healthz", headers={"Host": f"127.0.0.1:{port}"})
        resp = conn.getresponse()
        body = json.loads(resp.read().decode("utf-8"))
        assert resp.status == 429
        assert body["error"]["code"] == "ERR_RATE_LIMITED"
        assert int(resp.getheader("Retry-After") or "0") >= 1
        for hdr, val in SECURITY_HEADERS:
            assert resp.getheader(hdr) == val
        conn.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_mcp_server_enforces_rate_limit() -> None:
    mcp_token = "test-mcp-rl-token"
    api_server = create_portal_server(
        host="127.0.0.1",
        port=0,
        tokens={"api-tok": _make_principal(ROLE_PLATFORM_ADMIN)},
    )
    api_port = api_server.server_address[1]
    api_thread = threading.Thread(target=api_server.serve_forever, daemon=True)
    api_thread.start()

    mcp_server = create_mcp_server(
        host="127.0.0.1",
        port=0,
        api_url=f"http://127.0.0.1:{api_port}",
        api_token="api-tok",
        mcp_auth_token=mcp_token,
        audit_logger=AuditLogger(surface="mcp-rl-test", stream=io.StringIO(), sink=[]),
    )
    mcp_server.rate_limiter = SlidingWindowRateLimiter(max_requests=2, window_seconds=60.0)
    mcp_port = mcp_server.server_address[1]
    mcp_thread = threading.Thread(target=mcp_server.serve_forever, daemon=True)
    mcp_thread.start()
    try:
        for _ in range(2):
            conn = http.client.HTTPConnection("127.0.0.1", mcp_port, timeout=5)
            conn.request("GET", "/healthz", headers={"Host": f"127.0.0.1:{mcp_port}"})
            resp = conn.getresponse()
            assert resp.status == 200
            resp.read()
            conn.close()

        conn = http.client.HTTPConnection("127.0.0.1", mcp_port, timeout=5)
        conn.request("GET", "/healthz", headers={"Host": f"127.0.0.1:{mcp_port}"})
        resp = conn.getresponse()
        body = json.loads(resp.read().decode("utf-8"))
        assert resp.status == 429
        assert body["error"]["code"] == "ERR_RATE_LIMITED"
        conn.close()
    finally:
        mcp_server.shutdown()
        mcp_server.server_close()
        api_server.shutdown()
        api_server.server_close()
        mcp_thread.join(timeout=2)
        api_thread.join(timeout=2)
