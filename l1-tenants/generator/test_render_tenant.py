from pathlib import Path

import jsonschema
import pytest
import yaml

from render_tenant import render_manifests, render_tenant_file, validate_tenant_data


def _valid_tenant(name: str = "payments") -> dict:
    return {
        "apiVersion": "platform.sovereign.io/v1alpha1",
        "kind": "Tenant",
        "name": name,
        "tier": "production",
        "owners": ["team-payments@example.internal"],
        "quotas": {
            "cpuRequests": "4",
            "cpuLimits": "8",
            "memoryRequests": "8Gi",
            "memoryLimits": "16Gi",
            "pods": 40,
            "persistentVolumeClaims": 10,
        },
        "egressAllowlist": [
            {"fqdn": "api.example.internal", "port": 443, "protocol": "TCP"},
            {"cidr": "192.0.2.0/24", "port": 5432, "protocol": "TCP"},
        ],
        "ingressDomains": ["payments.apps.example.internal"],
        "oidcGroup": "platform:tenant:payments",
        "oidcClientId": "tenant-payments-portal",
        "kafka": {"enabled": True, "maxPartitions": 12},
        "aiGateway": {
            "enabled": True,
            "tokensPerMinute": 100000,
            "allowedModels": ["sovereign-default"],
        },
    }


def test_render_manifests_deterministic_and_isolated():
    tenant = _valid_tenant()
    first = render_manifests(tenant, tenant_dir_name="payments")
    second = render_manifests(tenant, tenant_dir_name="payments")
    assert first == second

    ns = yaml.safe_load(first["00-namespace.yaml"])
    assert ns["metadata"]["name"] == "tenant-payments"
    assert ns["metadata"]["labels"]["pod-security.kubernetes.io/enforce"] == "restricted"
    assert ns["metadata"]["labels"]["platform.sovereign.io/tenant"] == "true"

    quota_docs = list(yaml.safe_load_all(first["01-resource-quota.yaml"]))
    assert [d["kind"] for d in quota_docs] == ["ResourceQuota", "LimitRange"]
    assert quota_docs[0]["spec"]["hard"]["pods"] == "40"

    netpol = yaml.safe_load(first["02-network-policy.yaml"])
    assert netpol["kind"] == "CiliumNetworkPolicy"
    # intra-ns + DNS + event-gateway + ai-gateway + 2 allowlist rules = 6
    assert len(netpol["spec"]["egress"]) == 6

    rbac_docs = list(yaml.safe_load_all(first["03-rbac.yaml"]))
    assert [d["kind"] for d in rbac_docs] == ["Role", "RoleBinding"]
    assert rbac_docs[1]["subjects"][0]["name"] == "platform:tenant:payments"

    argo_docs = list(yaml.safe_load_all(first["04-argocd-appproject.yaml"]))
    assert [d["kind"] for d in argo_docs] == ["AppProject", "Application"]
    assert argo_docs[0]["spec"]["clusterResourceWhitelist"] == []
    assert argo_docs[0]["spec"]["destinations"][0]["namespace"] == "tenant-payments"
    assert argo_docs[1]["spec"]["source"]["path"] == "tenants/payments/workloads"

    kong = yaml.safe_load(first["05-kong-plugin.yaml"])
    assert kong["kind"] == "KongPlugin"
    assert kong["config"]["minute"] == 3000

    kafka_user = yaml.safe_load(first["06-kafka-user.yaml"])
    assert kafka_user["kind"] == "KafkaUser"
    acls = kafka_user["spec"]["authorization"]["acls"]
    assert all(a["resource"]["name"] == "payments." and a["resource"]["patternType"] == "prefix" for a in acls)

    ai_policy = yaml.safe_load(first["07-ai-gateway-policy.yaml"])
    assert ai_policy["kind"] == "BackendTrafficPolicy"
    assert ai_policy["spec"]["rateLimit"]["global"]["rules"][0]["limit"]["requests"] == 100000


def test_rejects_invalid_tier():
    tenant = _valid_tenant()
    tenant["tier"] = "enterprise-unlimited"
    with pytest.raises(jsonschema.ValidationError):
        validate_tenant_data(tenant, tenant_dir_name="payments")


def test_rejects_directory_name_mismatch():
    tenant = _valid_tenant(name="payments")
    with pytest.raises(ValueError, match="does not match"):
        validate_tenant_data(tenant, tenant_dir_name="other-tenant")


def test_rejects_egress_with_both_fqdn_and_cidr():
    tenant = _valid_tenant()
    tenant["egressAllowlist"] = [
        {"fqdn": "api.example.internal", "cidr": "192.0.2.0/24", "port": 443, "protocol": "TCP"}
    ]
    with pytest.raises(jsonschema.ValidationError):
        validate_tenant_data(tenant, tenant_dir_name="payments")


def test_render_and_check_roundtrip(tmp_path: Path):
    tdir = tmp_path / "payments"
    tdir.mkdir()
    tyaml = tdir / "tenant.yaml"
    tyaml.write_text(yaml.safe_dump(_valid_tenant()), encoding="utf-8")

    render_tenant_file(tyaml)
    render_tenant_file(tyaml, check_only=True)

    (tdir / "generated" / "00-namespace.yaml").write_text("tampered: true\n", encoding="utf-8")
    with pytest.raises(RuntimeError, match="Drift detected"):
        render_tenant_file(tyaml, check_only=True)
