"""Unit & policy tests for L0/L2 software supply-chain security quality gates."""

from __future__ import annotations

import importlib.util
import json
import threading
import urllib.error
import urllib.request
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]


def _load_yaml(rel_path: str) -> dict:
    return yaml.safe_load((REPO_ROOT / rel_path).read_text(encoding="utf-8"))


def _load_yaml_all(rel_path: str) -> list[dict]:
    return list(yaml.safe_load_all((REPO_ROOT / rel_path).read_text(encoding="utf-8")))


def test_kyverno_verify_signed_images_policy() -> None:
    policy = _load_yaml("l0-platform/bootstrap/kyverno/policies/verify-signed-images.yaml")
    assert policy["apiVersion"] == "kyverno.io/v1"
    assert policy["kind"] == "ClusterPolicy"
    assert policy["metadata"]["name"] == "verify-signed-images"

    spec = policy["spec"]
    assert spec["validationFailureAction"] == "Enforce"
    assert spec["background"] is False
    assert spec["failurePolicy"] == "Fail"

    rules = spec["rules"]
    assert len(rules) == 1
    rule = rules[0]
    match_res = rule["match"]["any"][0]["resources"]
    assert "Pod" in match_res["kinds"]
    assert match_res["namespaceSelector"]["matchLabels"]["platform.sovereign.io/tenant"] == "true"

    verify_images = rule["verifyImages"]
    assert len(verify_images) == 1
    vi = verify_images[0]
    assert vi["verifyDigest"] is True
    assert vi["required"] is True
    assert vi["mutateDigest"] is True

    keyless = vi["attestors"][0]["entries"][0]["keyless"]
    assert keyless["issuer"] == "https://token.actions.githubusercontent.com"
    assert keyless["subject"].startswith("https://github.com/LordGnomish/")
    assert keyless["rekor"]["url"] == "https://rekor.sigstore.dev"

    attestations = vi["attestations"]
    assert any(a["type"] == "https://cyclonedx.org/bom" for a in attestations)


def test_dependency_track_l0_manifests() -> None:
    ns = _load_yaml("l0-platform/bootstrap/dependency-track/namespace.yaml")
    assert ns["kind"] == "Namespace"
    assert ns["metadata"]["name"] == "dependency-track"
    labels = ns["metadata"]["labels"]
    assert labels["pod-security.kubernetes.io/enforce"] == "restricted"
    assert labels["pod-security.kubernetes.io/audit"] == "restricted"
    assert labels["pod-security.kubernetes.io/warn"] == "restricted"

    app = _load_yaml("l0-platform/bootstrap/dependency-track/application.yaml")
    assert app["apiVersion"] == "argoproj.io/v1alpha1"
    assert app["kind"] == "Application"
    assert app["spec"]["project"] == "platform-system"
    assert app["spec"]["destination"]["namespace"] == "dependency-track"
    assert app["spec"]["source"]["repoURL"] == "https://dependencytrack.github.io/helm-charts"

    values = app["spec"]["source"]["helm"]["valuesObject"]
    for component in ("apiServer", "frontend"):
        sc = values[component]["securityContext"]
        assert sc["runAsNonRoot"] is True
        assert sc["allowPrivilegeEscalation"] is False
        assert sc["readOnlyRootFilesystem"] is True
        assert "ALL" in sc["capabilities"]["drop"]
        assert "limits" in values[component]["resources"]

    pg_sc = values["postgresql"]["primary"]["containerSecurityContext"]
    assert pg_sc["runAsNonRoot"] is True
    assert pg_sc["allowPrivilegeEscalation"] is False
    assert pg_sc["readOnlyRootFilesystem"] is True
    assert "ALL" in pg_sc["capabilities"]["drop"]

    netpols = _load_yaml_all("l0-platform/bootstrap/dependency-track/network-policy.yaml")
    names = {np["metadata"]["name"] for np in netpols}
    assert "default-deny-all" in names
    assert "dependency-track-apiserver-policy" in names
    assert "dependency-track-frontend-policy" in names
    assert "dependency-track-postgresql-policy" in names

    appproject = _load_yaml("l0-platform/bootstrap/argocd/platform-appproject.yaml")
    assert "https://dependencytrack.github.io/helm-charts" in appproject["spec"]["sourceRepos"]
    dest_namespaces = {d["namespace"] for d in appproject["spec"]["destinations"]}
    assert "dependency-track" in dest_namespaces


def test_tenant_golden_pipeline_workflow_structure() -> None:
    wf = _load_yaml(".github/workflows/tenant-golden-pipeline.yml")
    # PyYAML parses unquoted "on:" as boolean True
    triggers = wf.get("on", wf.get(True))
    assert "workflow_call" in triggers

    perms = wf["permissions"]
    assert perms["id-token"] == "write"
    assert perms["packages"] == "write"

    jobs = wf["jobs"]
    required_jobs = {
        "lint-and-test",
        "secret-scan",
        "sast-semgrep",
        "trivy-scan",
        "sbom-and-dependency-track",
        "build-sign-attest",
        "dast-zap",
    }
    assert required_jobs.issubset(set(jobs.keys()))

    for job in jobs.values():
        assert job["runs-on"] == "ubuntu-latest"

    raw_text = (REPO_ROOT / ".github/workflows/tenant-golden-pipeline.yml").read_text(encoding="utf-8")
    assert "sigstore/cosign-installer" in raw_text
    assert "cosign sign --yes" in raw_text
    assert "cosign attest --yes" in raw_text
    assert "/api/v1/bom" in raw_text
    assert "zap-baseline.py" in raw_text
    assert "semgrep scan" in raw_text
    assert "gitleaks detect" in raw_text


def test_ci_workflow_contains_all_supply_chain_gates() -> None:
    ci = _load_yaml(".github/workflows/ci.yml")
    jobs = ci["jobs"]
    expected = {
        "secret-scan",
        "sast-semgrep",
        "dast-zap",
        "opentofu-validate",
        "iac-security-scan",
        "python-tests-and-schemas",
        "kubeconform",
        "sbom",
    }
    assert expected.issubset(set(jobs.keys()))
    for job in jobs.values():
        assert job["runs-on"] == "ubuntu-latest"


def test_gateway_smoke_server_endpoints_and_headers() -> None:
    server_path = REPO_ROOT / "platform-interfaces/gateway-smoke/server.py"
    spec = importlib.util.spec_from_file_location("gateway_smoke_server", server_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    httpd = module.create_server("127.0.0.1", 0)
    port = httpd.server_address[1]
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        for path in ("/healthz", "/readyz", "/openapi.json", "/api/v1/info", "/mcp/v1/health"):
            with urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=5) as resp:
                assert resp.status == 200
                assert resp.headers.get("X-Content-Type-Options") == "nosniff"
                assert resp.headers.get("X-Frame-Options") == "DENY"
                assert resp.headers.get("Referrer-Policy") == "no-referrer"
                assert "default-src 'none'" in (resp.headers.get("Content-Security-Policy") or "")
                assert resp.headers.get("Server") is None
                payload = json.loads(resp.read().decode("utf-8"))
                assert isinstance(payload, dict)

        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/does-not-exist", timeout=5)
            raise AssertionError("Expected HTTP 404 for unknown route")
        except urllib.error.HTTPError as exc:
            assert exc.code == 404
            assert exc.headers.get("X-Content-Type-Options") == "nosniff"
            assert exc.headers.get("Server") is None
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_l0_sovereign_database_layer_hardening_and_argocd_wiring() -> None:
    db_dir = REPO_ROOT / "l0-platform/bootstrap/databases"
    expected_files = [
        "namespace.yaml",
        "cnpg-application.yaml",
        "valkey-application.yaml",
        "ferretdb-application.yaml",
        "qdrant-application.yaml",
        "network-policy.yaml",
        "kyverno-database-policies.yaml",
    ]
    for fname in expected_files:
        assert (db_dir / fname).is_file(), f"Missing L0 database manifest: {fname}"

    ns_doc = yaml.safe_load((db_dir / "namespace.yaml").read_text(encoding="utf-8"))
    assert ns_doc["metadata"]["name"] == "platform-databases"
    assert ns_doc["metadata"]["labels"]["pod-security.kubernetes.io/enforce"] == "restricted"

    netpol_docs = list(yaml.safe_load_all((db_dir / "network-policy.yaml").read_text(encoding="utf-8")))
    assert any(d["metadata"]["name"] == "default-deny-all" for d in netpol_docs)
    assert len(netpol_docs) >= 5

    kyverno_docs = list(yaml.safe_load_all((db_dir / "kyverno-database-policies.yaml").read_text(encoding="utf-8")))
    assert len(kyverno_docs) == 3
    for policy in kyverno_docs:
        assert policy["kind"] == "ClusterPolicy"
        assert policy["spec"]["validationFailureAction"] == "Enforce"

    app_project = yaml.safe_load(
        (REPO_ROOT / "l0-platform/bootstrap/argocd/platform-appproject.yaml").read_text(encoding="utf-8")
    )
    destinations = {d["namespace"] for d in app_project["spec"]["destinations"]}
    assert "platform-databases" in destinations
    repos = set(app_project["spec"]["sourceRepos"])
    for expected_repo in (
        "https://cloudnative-pg.github.io/charts",
        "https://valkey.io/valkey-helm/",
        "https://ferretdb.github.io/charts",
        "https://qdrant.github.io/qdrant-helm",
    ):
        assert expected_repo in repos

    adr_text = (REPO_ROOT / "docs/adr/ADR-007-sovereign-database-layer.md").read_text(encoding="utf-8").lower()
    for word in ("proxmox", "supermicro", "hetzner", "iphofen", "lifetimeinprint"):
        assert word not in adr_text, f"Unexpected infra/personal reference '{word}' in ADR-007"
