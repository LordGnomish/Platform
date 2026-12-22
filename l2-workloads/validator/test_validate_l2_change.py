from pathlib import Path

import jsonschema
import pytest
import yaml

from validate_l2_change import check_boundary, validate_l2_change


def _setup_tenant(tmp_path: Path, tenant_id: str = "alpha") -> Path:
    tdir = tmp_path / "tenants" / tenant_id
    wdir = tdir / "workloads"
    wdir.mkdir(parents=True)
    (tdir / "tenant.yaml").write_text(
        yaml.safe_dump(
            {
                "apiVersion": "platform.sovereign.io/v1alpha1",
                "kind": "Tenant",
                "name": tenant_id,
                "tier": "standard",
                "owners": ["team-alpha@example.internal"],
                "quotas": {
                    "cpuRequests": "2",
                    "cpuLimits": "4",
                    "memoryRequests": "4Gi",
                    "memoryLimits": "8Gi",
                    "pods": 20,
                    "persistentVolumeClaims": 5,
                },
                "egressAllowlist": [],
                "ingressDomains": ["alpha.apps.example.internal"],
                "oidcGroup": "platform:tenant:alpha",
                "kafka": {"enabled": True, "maxPartitions": 6},
                "lakehouse": {
                    "enabled": True,
                    "storageQuotaGi": 200,
                    "maxSparkExecutors": 4,
                    "trinoMemoryLimit": "4Gi",
                    "polarisCatalog": "alpha_catalog",
                    "mlflowExperimentPrefix": "alpha/",
                },
            }
        ),
        encoding="utf-8",
    )
    return wdir


def _valid_workload(tenant: str = "alpha") -> dict:
    return {
        "apiVersion": "platform.sovereign.io/v1alpha1",
        "kind": "Workload",
        "metadata": {"name": "orders-api", "tenant": tenant},
        "spec": {
            "image": "ghcr.io/example-org/orders-api:1.4.2",
            "replicas": 2,
            "port": 8080,
            "resources": {
                "requests": {"cpu": "100m", "memory": "128Mi"},
                "limits": {"cpu": "500m", "memory": "512Mi"},
            },
            "securityContext": {
                "runAsNonRoot": True,
                "readOnlyRootFilesystem": True,
                "allowPrivilegeEscalation": False,
                "runAsUser": 10001,
                "drop": ["ALL"],
            },
            "ingress": {
                "enabled": True,
                "host": "alpha.apps.example.internal",
                "path": "/",
            },
        },
    }


def _valid_spark_job(tenant: str = "alpha") -> dict:
    return {
        "apiVersion": "sparkoperator.k8s.io/v1beta2",
        "kind": "SparkApplication",
        "metadata": {"name": "daily-etl", "namespace": f"tenant-{tenant}"},
        "spec": {
            "type": "Python",
            "mode": "cluster",
            "image": "apache/spark-py:3.5.3",
            "mainApplicationFile": "local:///opt/spark/work-dir/etl.py",
            "driver": {
                "serviceAccount": "spark-driver",
                "podSecurityContext": {"runAsNonRoot": True, "runAsUser": 1000},
            },
            "executor": {
                "instances": 2,
                "podSecurityContext": {"runAsNonRoot": True, "runAsUser": 1000},
            },
        },
    }


def _valid_dataspace(tenant: str = "alpha") -> dict:
    return {
        "apiVersion": "platform.sovereign.io/v1alpha1",
        "kind": "DataSpace",
        "metadata": {"name": "sales-genie", "tenant": tenant},
        "spec": {
            "polarisCatalog": f"{tenant}_catalog",
            "allowedTables": [f"{tenant}_catalog.analytics.orders_daily"],
            "readOnly": True,
            "maxRows": 500,
            "queryTimeoutSeconds": 30,
            "businessGlossary": [
                {"term": "GMV", "definition": "Gross Merchandise Value excluding cancelled orders."}
            ],
            "exposeMcp": True,
            "oidcAllowedGroups": [f"platform:tenant:{tenant}"],
            "aiModelRoute": "sovereign-default",
        },
    }


def test_valid_l2_workload_passes(tmp_path: Path):
    wdir = _setup_tenant(tmp_path)
    (wdir / "orders-api.yaml").write_text(yaml.safe_dump(_valid_workload()), encoding="utf-8")
    assert validate_l2_change(["tenants/alpha/workloads/orders-api.yaml"], repo_root=tmp_path) == "alpha"


def test_valid_spark_and_dataspace_pass(tmp_path: Path):
    wdir = _setup_tenant(tmp_path)
    (wdir / "spark.yaml").write_text(yaml.safe_dump(_valid_spark_job()), encoding="utf-8")
    (wdir / "dataspace.yaml").write_text(yaml.safe_dump(_valid_dataspace()), encoding="utf-8")
    assert (
        validate_l2_change(
            ["tenants/alpha/workloads/spark.yaml", "tenants/alpha/workloads/dataspace.yaml"],
            repo_root=tmp_path,
        )
        == "alpha"
    )


def test_rejects_oversized_spark_executors(tmp_path: Path):
    wdir = _setup_tenant(tmp_path)
    job = _valid_spark_job()
    job["spec"]["executor"]["instances"] = 10
    (wdir / "spark.yaml").write_text(yaml.safe_dump(job), encoding="utf-8")
    with pytest.raises(ValueError, match="exceeds tenant L1 cap"):
        validate_l2_change(["tenants/alpha/workloads/spark.yaml"], repo_root=tmp_path)


def test_rejects_cross_namespace_spark_job(tmp_path: Path):
    wdir = _setup_tenant(tmp_path)
    job = _valid_spark_job()
    job["metadata"]["namespace"] = "tenant-beta"
    (wdir / "spark.yaml").write_text(yaml.safe_dump(job), encoding="utf-8")
    with pytest.raises(ValueError, match="violates tenant boundary"):
        validate_l2_change(["tenants/alpha/workloads/spark.yaml"], repo_root=tmp_path)


def test_rejects_latest_spark_image(tmp_path: Path):
    wdir = _setup_tenant(tmp_path)
    job = _valid_spark_job()
    job["spec"]["image"] = "apache/spark-py:latest"
    (wdir / "spark.yaml").write_text(yaml.safe_dump(job), encoding="utf-8")
    with pytest.raises(ValueError, match="never :latest"):
        validate_l2_change(["tenants/alpha/workloads/spark.yaml"], repo_root=tmp_path)


def test_rejects_writable_dataspace(tmp_path: Path):
    wdir = _setup_tenant(tmp_path)
    ds = _valid_dataspace()
    ds["spec"]["readOnly"] = False
    (wdir / "ds.yaml").write_text(yaml.safe_dump(ds), encoding="utf-8")
    with pytest.raises(jsonschema.ValidationError):
        validate_l2_change(["tenants/alpha/workloads/ds.yaml"], repo_root=tmp_path)


def test_rejects_cross_tenant_dataspace_table(tmp_path: Path):
    wdir = _setup_tenant(tmp_path)
    ds = _valid_dataspace()
    ds["spec"]["allowedTables"].append("beta_catalog.secret.payroll")
    (wdir / "ds.yaml").write_text(yaml.safe_dump(ds), encoding="utf-8")
    with pytest.raises(ValueError, match="outside tenant catalog"):
        validate_l2_change(["tenants/alpha/workloads/ds.yaml"], repo_root=tmp_path)


def test_rejects_unbounded_dataspace_max_rows(tmp_path: Path):
    wdir = _setup_tenant(tmp_path)
    ds = _valid_dataspace()
    ds["spec"]["maxRows"] = 999999
    (wdir / "ds.yaml").write_text(yaml.safe_dump(ds), encoding="utf-8")
    with pytest.raises(jsonschema.ValidationError):
        validate_l2_change(["tenants/alpha/workloads/ds.yaml"], repo_root=tmp_path)


def test_valid_prefixed_kafka_topic_and_httproute_pass(tmp_path: Path):
    wdir = _setup_tenant(tmp_path)
    topic = {
        "apiVersion": "kafka.strimzi.io/v1beta2",
        "kind": "KafkaTopic",
        "metadata": {"name": "alpha.orders.created"},
        "spec": {"partitions": 3, "replicas": 3},
    }
    route = {
        "apiVersion": "gateway.networking.k8s.io/v1",
        "kind": "HTTPRoute",
        "metadata": {"name": "orders-route"},
        "spec": {"hostnames": ["alpha.apps.example.internal"]},
    }
    (wdir / "topic.yaml").write_text(yaml.safe_dump(topic), encoding="utf-8")
    (wdir / "route.yaml").write_text(yaml.safe_dump(route), encoding="utf-8")
    assert (
        validate_l2_change(
            ["tenants/alpha/workloads/topic.yaml", "tenants/alpha/workloads/route.yaml"],
            repo_root=tmp_path,
        )
        == "alpha"
    )


def test_rejects_unprefixed_kafka_topic(tmp_path: Path):
    wdir = _setup_tenant(tmp_path)
    topic = {
        "apiVersion": "kafka.strimzi.io/v1beta2",
        "kind": "KafkaTopic",
        "metadata": {"name": "beta.stolen.topic"},
        "spec": {"partitions": 3, "replicas": 3},
    }
    (wdir / "topic.yaml").write_text(yaml.safe_dump(topic), encoding="utf-8")
    with pytest.raises(ValueError, match="strictly prefixed with 'alpha.'"):
        validate_l2_change(["tenants/alpha/workloads/topic.yaml"], repo_root=tmp_path)


def test_rejects_unapproved_httproute_domain(tmp_path: Path):
    wdir = _setup_tenant(tmp_path)
    route = {
        "apiVersion": "gateway.networking.k8s.io/v1",
        "kind": "HTTPRoute",
        "metadata": {"name": "hijack"},
        "spec": {"hostnames": ["other.apps.example.internal"]},
    }
    (wdir / "route.yaml").write_text(yaml.safe_dump(route), encoding="utf-8")
    with pytest.raises(ValueError, match="approved ingressDomains"):
        validate_l2_change(["tenants/alpha/workloads/route.yaml"], repo_root=tmp_path)


@pytest.mark.parametrize(
    "forbidden_path",
    [
        "l0-platform/infra/proxmox-talos/main.tf",
        "l1-tenants/generator/render_tenant.py",
        "tenants/alpha/tenant.yaml",
        "tenants/alpha/generated/02-network-policy.yaml",
        ".github/workflows/l2-tenant-change.yml",
    ],
)
def test_rejects_escape_outside_workloads(forbidden_path: str):
    with pytest.raises(ValueError, match="L2 boundary violation"):
        check_boundary([forbidden_path])


def test_rejects_cross_tenant_pr():
    with pytest.raises(ValueError, match="cross-tenant"):
        check_boundary(["tenants/alpha/workloads/app.yaml", "tenants/beta/workloads/app.yaml"])


def test_rejects_latest_image_tag(tmp_path: Path):
    wdir = _setup_tenant(tmp_path)
    wl = _valid_workload()
    wl["spec"]["image"] = "ghcr.io/example-org/orders-api:latest"
    (wdir / "orders-api.yaml").write_text(yaml.safe_dump(wl), encoding="utf-8")
    with pytest.raises(jsonschema.ValidationError):
        validate_l2_change(["tenants/alpha/workloads/orders-api.yaml"], repo_root=tmp_path)


def test_rejects_privileged_raw_k8s_deployment(tmp_path: Path):
    wdir = _setup_tenant(tmp_path)
    bad_deploy = {
        "apiVersion": "apps/v1",
        "kind": "Deployment",
        "metadata": {"name": "bad"},
        "spec": {
            "template": {
                "spec": {
                    "containers": [
                        {
                            "name": "app",
                            "image": "ghcr.io/example-org/app:1.0.0",
                            "securityContext": {"privileged": True},
                        }
                    ]
                }
            }
        },
    }
    (wdir / "bad.yaml").write_text(yaml.safe_dump(bad_deploy), encoding="utf-8")
    with pytest.raises(ValueError, match="privileged=true"):
        validate_l2_change(["tenants/alpha/workloads/bad.yaml"], repo_root=tmp_path)
