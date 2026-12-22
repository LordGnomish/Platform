#!/usr/bin/env python3
"""L2 Tenant Self-Service Boundary & Workload Security Validator.

Enforces strict multi-tenant isolation on pull requests across:
- platform.sovereign.io/v1alpha1 Workload
- platform.sovereign.io/v1alpha1 DataSpace (Genie-style Auto-Generated MCP)
- sparkoperator.k8s.io/v1beta2 SparkApplication (Kubeflow Spark Operator)
- kafka.strimzi.io/v1beta2 KafkaTopic (<tenant-id>. prefix & partition caps)
- gateway.networking.k8s.io/v1 HTTPRoute (approved ingressDomains)
- Hardened raw Kubernetes workloads (non-root, read-only rootfs, drop ALL, pinned images)
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

import jsonschema
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
WORKLOAD_SCHEMA_PATH = REPO_ROOT / "l2-workloads" / "schema" / "workload.schema.json"
DATASPACE_SCHEMA_PATH = REPO_ROOT / "l2-workloads" / "schema" / "dataspace.schema.json"

WORKLOAD_PATH_RE = re.compile(r"^tenants/([a-z0-9_-]+)/workloads/.+$")
FORBIDDEN_K8S_KINDS = {
    "Namespace",
    "ResourceQuota",
    "LimitRange",
    "Role",
    "RoleBinding",
    "ClusterRole",
    "ClusterRoleBinding",
    "NetworkPolicy",
    "CiliumNetworkPolicy",
    "AppProject",
    "Application",
    "PersistentVolume",
    "ClusterPolicy",
    "KafkaUser",
    "Kafka",
    "KafkaNodePool",
    "GatewayClass",
    "KongClusterPlugin",
}
POD_TEMPLATE_KINDS = {"Deployment", "StatefulSet", "DaemonSet", "Job", "ReplicaSet"}


def load_workload_schema() -> dict[str, Any]:
    with WORKLOAD_SCHEMA_PATH.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def load_dataspace_schema() -> dict[str, Any]:
    with DATASPACE_SCHEMA_PATH.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def check_boundary(changed_files: list[str], allowed_tenant: str | None = None) -> str:
    if not changed_files:
        raise ValueError("No changed files provided for L2 validation.")

    tenants_touched: set[str] = set()
    for raw_path in changed_files:
        norm = raw_path.strip().lstrip("./")
        match = WORKLOAD_PATH_RE.match(norm)
        if not match:
            raise ValueError(
                f"L2 boundary violation: '{norm}' is outside tenants/<tenant-id>/workloads/**."
            )
        tenants_touched.add(match.group(1))

    if len(tenants_touched) > 1:
        raise ValueError(
            f"L2 boundary violation: cross-tenant modification detected ({sorted(tenants_touched)})."
        )

    tenant_dir = next(iter(tenants_touched))
    if allowed_tenant and tenant_dir != allowed_tenant:
        raise ValueError(
            f"L2 boundary violation: actor restricted to tenant '{allowed_tenant}', tried to modify '{tenant_dir}'."
        )
    return tenant_dir


def _check_pinned_image(image: str, source: str) -> None:
    if not image or image.endswith(":latest") or (":" not in image and "@sha256:" not in image):
        raise ValueError(
            f"{source}: image '{image}' must use a pinned tag or sha256 digest (never :latest)."
        )


def _validate_pod_spec(pod_spec: dict[str, Any], source: str) -> None:
    for field in ("hostNetwork", "hostPID", "hostIPC"):
        if pod_spec.get(field) is True:
            raise ValueError(f"{source}: {field}=true is prohibited in L2 workloads.")

    for vol in pod_spec.get("volumes") or []:
        if "hostPath" in vol:
            raise ValueError(f"{source}: hostPath volumes are prohibited in L2 workloads.")

    containers = list(pod_spec.get("containers") or []) + list(pod_spec.get("initContainers") or [])
    if not containers:
        raise ValueError(f"{source}: pod spec must declare at least one container.")

    for c in containers:
        cname = c.get("name", "<unnamed>")
        _check_pinned_image(c.get("image", ""), f"{source} container '{cname}'")

        sc = c.get("securityContext") or {}
        if sc.get("privileged") is True:
            raise ValueError(f"{source} container '{cname}': privileged=true is prohibited.")
        if sc.get("runAsNonRoot") is not True:
            raise ValueError(f"{source} container '{cname}': securityContext.runAsNonRoot must be true.")
        if sc.get("readOnlyRootFilesystem") is not True:
            raise ValueError(f"{source} container '{cname}': securityContext.readOnlyRootFilesystem must be true.")
        if sc.get("allowPrivilegeEscalation") is not False:
            raise ValueError(f"{source} container '{cname}': securityContext.allowPrivilegeEscalation must be false.")
        drops = (sc.get("capabilities") or {}).get("drop") or []
        if "ALL" not in drops:
            raise ValueError(f"{source} container '{cname}': securityContext.capabilities.drop must include ALL.")

        res = c.get("resources") or {}
        reqs = res.get("requests") or {}
        lims = res.get("limits") or {}
        if not (reqs.get("cpu") and reqs.get("memory") and lims.get("cpu") and lims.get("memory")):
            raise ValueError(f"{source} container '{cname}': explicit cpu/memory requests and limits are required.")


def _validate_spark_application(doc: dict[str, Any], tenant_config: dict[str, Any], source: str) -> None:
    tenant_name = tenant_config["name"]
    expected_ns = f"tenant-{tenant_name}"
    lh_cfg = tenant_config.get("lakehouse") or {"enabled": False}
    if not lh_cfg.get("enabled"):
        raise ValueError(f"{source}: Lakehouse is not enabled in tenant '{tenant_name}' L1 config.")

    ns = (doc.get("metadata") or {}).get("namespace")
    if ns and ns != expected_ns:
        raise ValueError(
            f"{source}: SparkApplication namespace '{ns}' violates tenant boundary (expected '{expected_ns}')."
        )

    spec = doc.get("spec") or {}
    _check_pinned_image(spec.get("image", ""), source)

    driver = spec.get("driver") or {}
    executor = spec.get("executor") or {}

    sa = driver.get("serviceAccount")
    if sa and sa != "spark-driver":
        raise ValueError(
            f"{source}: SparkApplication driver.serviceAccount must be 'spark-driver' (got '{sa}')."
        )

    for role_name, role_spec in (("driver", driver), ("executor", executor)):
        pod_sc = role_spec.get("podSecurityContext") or {}
        sc = role_spec.get("securityContext") or {}
        if pod_sc.get("runAsNonRoot") is not True and sc.get("runAsNonRoot") is not True:
            raise ValueError(
                f"{source}: SparkApplication {role_name} must enforce runAsNonRoot: true."
            )

    max_exec = int(lh_cfg.get("maxSparkExecutors", 4))
    instances = int(executor.get("instances", 1))
    if instances > max_exec:
        raise ValueError(
            f"{source}: SparkApplication executor.instances ({instances}) exceeds tenant L1 cap ({max_exec})."
        )


def _validate_dataspace(
    doc: dict[str, Any],
    tenant_config: dict[str, Any],
    dataspace_schema: dict[str, Any],
    source: str,
) -> None:
    jsonschema.validate(instance=doc, schema=dataspace_schema)

    tenant_name = tenant_config["name"]
    lh_cfg = tenant_config.get("lakehouse") or {"enabled": False}
    if not lh_cfg.get("enabled"):
        raise ValueError(f"{source}: Lakehouse is not enabled in tenant '{tenant_name}' L1 config.")

    if doc["metadata"]["tenant"] != tenant_name:
        raise ValueError(
            f"{source}: DataSpace metadata.tenant '{doc['metadata']['tenant']}' does not match tenant '{tenant_name}'."
        )

    expected_catalog = lh_cfg.get("polarisCatalog") or f"{tenant_name}_catalog"
    spec = doc["spec"]
    if spec["polarisCatalog"] != expected_catalog:
        raise ValueError(
            f"{source}: DataSpace polarisCatalog '{spec['polarisCatalog']}' violates tenant catalog boundary (expected '{expected_catalog}')."
        )

    for table in spec["allowedTables"]:
        if not table.startswith(f"{expected_catalog}."):
            raise ValueError(
                f"{source}: DataSpace table '{table}' is outside tenant catalog '{expected_catalog}.*'."
            )


def validate_yaml_file(
    file_path: Path,
    tenant_config: dict[str, Any],
    workload_schema: dict[str, Any],
    dataspace_schema: dict[str, Any],
) -> None:
    docs = [d for d in yaml.safe_load_all(file_path.read_text(encoding="utf-8")) if d is not None]
    if not docs:
        raise ValueError(f"{file_path}: YAML file contains no documents.")

    tenant_name = tenant_config["name"]
    allowed_domains = set(tenant_config.get("ingressDomains") or [])
    kafka_cfg = tenant_config.get("kafka") or {"enabled": False}

    for idx, doc in enumerate(docs):
        source = f"{file_path}[{idx}]"
        if not isinstance(doc, dict):
            raise ValueError(f"{source}: document must be a YAML mapping.")

        api_version = doc.get("apiVersion")
        kind = doc.get("kind")

        if api_version == "platform.sovereign.io/v1alpha1" and kind == "Workload":
            jsonschema.validate(instance=doc, schema=workload_schema)
            if doc["metadata"]["tenant"] != tenant_name:
                raise ValueError(
                    f"{source}: Workload metadata.tenant '{doc['metadata']['tenant']}' "
                    f"does not match tenant '{tenant_name}'."
                )
            ingress = doc["spec"].get("ingress")
            if ingress and ingress.get("enabled"):
                host = ingress.get("host")
                if host not in allowed_domains:
                    raise ValueError(
                        f"{source}: ingress host '{host}' is not in tenant's approved ingressDomains {sorted(allowed_domains)}."
                    )
            continue

        if api_version == "platform.sovereign.io/v1alpha1" and kind == "DataSpace":
            _validate_dataspace(doc, tenant_config, dataspace_schema, source)
            continue

        if kind == "SparkApplication":
            _validate_spark_application(doc, tenant_config, source)
            continue

        if kind == "KafkaTopic":
            if not kafka_cfg.get("enabled"):
                raise ValueError(f"{source}: Kafka is not enabled in tenant '{tenant_name}' L1 config.")
            topic_name = (doc.get("spec") or {}).get("topicName") or (doc.get("metadata") or {}).get("name", "")
            expected_prefix = f"{tenant_name}."
            if not topic_name.startswith(expected_prefix):
                raise ValueError(
                    f"{source}: KafkaTopic '{topic_name}' must be strictly prefixed with '{expected_prefix}'."
                )
            max_parts = int(kafka_cfg.get("maxPartitions", 12))
            parts = int((doc.get("spec") or {}).get("partitions", 1))
            if parts > max_parts:
                raise ValueError(
                    f"{source}: KafkaTopic partitions ({parts}) exceeds tenant L1 cap ({max_parts})."
                )
            continue

        if kind == "HTTPRoute":
            hostnames = (doc.get("spec") or {}).get("hostnames") or []
            if not hostnames:
                raise ValueError(f"{source}: HTTPRoute must declare at least one approved hostname.")
            for host in hostnames:
                if host not in allowed_domains:
                    raise ValueError(
                        f"{source}: HTTPRoute hostname '{host}' is not in tenant's approved ingressDomains {sorted(allowed_domains)}."
                    )
            continue

        if kind in FORBIDDEN_K8S_KINDS:
            raise ValueError(f"{source}: Kubernetes kind '{kind}' is forbidden in L2 tenant workloads.")

        if kind == "Pod":
            _validate_pod_spec(doc.get("spec") or {}, source)
        elif kind in POD_TEMPLATE_KINDS:
            pod_spec = ((doc.get("spec") or {}).get("template") or {}).get("spec") or {}
            _validate_pod_spec(pod_spec, source)
        elif kind == "CronJob":
            pod_spec = (
                ((((doc.get("spec") or {}).get("jobTemplate") or {}).get("spec") or {}).get("template") or {}).get("spec")
                or {}
            )
            _validate_pod_spec(pod_spec, source)


def validate_l2_change(
    changed_files: list[str],
    repo_root: Path = REPO_ROOT,
    allowed_tenant: str | None = None,
) -> str:
    tenant_dir = check_boundary(changed_files, allowed_tenant=allowed_tenant)
    tenant_yaml_path = repo_root / "tenants" / tenant_dir / "tenant.yaml"
    if not tenant_yaml_path.exists():
        raise ValueError(f"Tenant definition not found: {tenant_yaml_path}")

    tenant_config = yaml.safe_load(tenant_yaml_path.read_text(encoding="utf-8"))
    workload_schema = load_workload_schema()
    dataspace_schema = load_dataspace_schema()

    for rel_path in changed_files:
        full_path = repo_root / rel_path.lstrip("./")
        if not full_path.exists():
            continue
        if full_path.suffix in {".yaml", ".yml"}:
            validate_yaml_file(full_path, tenant_config, workload_schema, dataspace_schema)

    return tenant_dir


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate L2 tenant workload changes and isolation boundaries.")
    parser.add_argument("--changed-files", nargs="+", required=True, help="Relative paths of changed files in the PR")
    parser.add_argument("--tenant", type=str, default=None, help="Optional expected tenant directory ID")
    parser.add_argument("--repo-root", type=Path, default=REPO_ROOT, help="Repository root path")
    args = parser.parse_args(argv)

    try:
        tenant_dir = validate_l2_change(args.changed_files, repo_root=args.repo_root, allowed_tenant=args.tenant)
    except Exception as exc:
        print(f"L2 VALIDATION FAILED: {exc}", file=sys.stderr)
        return 1

    print(f"L2 validation passed for tenant '{tenant_dir}' ({len(args.changed_files)} file(s)).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
