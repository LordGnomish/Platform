# Sovereign Multi-Tenant Platform & Lakehouse

A production-grade, 100% Infrastructure-as-Code (IaC), 100% Apache-2.0 / CNCF open-source **multi-tenant sovereign Kubernetes platform & Databricks-equivalent Lakehouse** governed by a strict **L0 / L1 / L2** separation-of-duties pipeline model.

The platform core, L1 tenant engine, L2 workload contracts, and CI/CD supply-chain gates are **100% infrastructure-agnostic** — underlying compute providers (bare-metal Proxmox/Talos, Hetzner, or cloud clusters) are pluggable L0 adapters.

Users **never** interact with the cluster via `kubectl`. All platform and data operations flow exclusively through the self-contained **Backstage Internal Developer Portal (IDP)**, the **Platform CLI (`platctl`)**, or the **Sovereign Rust MCP** & **Auto-Generated Genie DataSpace MCP** control planes, backed by declarative GitOps pull requests.

## 100% Open-Source (Apache-2.0 / CNCF) Stack

| Domain | Component | License | Role |
| :--- | :--- | :--- | :--- |
| **OS & Kubernetes** | Talos Linux + OpenTofu (pluggable L0 adapters, e.g. `proxmox-talos`) | MPL-2.0 / Apache-2.0 | Immutable, SSH-less, API-only Kubernetes nodes |
| **Networking** | Cilium eBPF + Hubble + MetalLB | Apache-2.0 | `kube-proxy` replacement, L3/L4/L7 default-deny multi-tenant policies |
| **GitOps & Policy** | ArgoCD + Kyverno + cert-manager | Apache-2.0 | App-of-Apps reconciliation, PSA `restricted`, signed-image & admission enforcement |
| **Supply-Chain Security** | **Gitleaks** + **Semgrep** + **Trivy** + **OWASP ZAP** + **Syft** + **OWASP Dependency-Track** + **Sigstore Cosign** | Apache-2.0 / MIT / LGPL | Secret scan, SAST, IaC/container CVE scan, DAST, continuous CycloneDX SBOM tracking, keyless OIDC image signing & Kyverno verification |
| **Identity Provider** | **Keycloak OSS** | Apache-2.0 | Default OIDC/OAuth2 provider for Backstage, CLI, MCP, Kong, Trino, JupyterHub, ArgoCD, Dependency-Track |
| **Event Streaming** | **Strimzi Kafka (KRaft)** + **Kroxylicious Event Gateway** | Apache-2.0 | Multi-tenant Kafka with `<tenant-id>.` prefix ACLs & virtual Kafka clusters |
| **API & AI Gateways** | **Kong Gateway OSS** (DB-less) + **Envoy AI Gateway** | Apache-2.0 (CNCF) | Gateway API `HTTPRoute`, rate limiting, unified LLM routing & per-tenant token quotas |
| **Sovereign Databases** | **CloudNativePG (`pgvector`)** + **Valkey** + **FerretDB** + **Qdrant** | Apache-2.0 / PostgreSQL / BSD-3-Clause | Multi-tenant RDBMS (+ hybrid vector), KV cache, MongoDB-compatible document proxy & dedicated Rust Vector DB with Barman/MinIO backups |
| **Sovereign Lakehouse** | **MinIO** + **Apache Polaris** + **Kubeflow Spark Operator** + **Trino** + **JupyterHub** + **MLflow** + **Dagster** | Apache-2.0 / OSS | Full Databricks equivalent: Iceberg S3 warehouse, REST catalog, Spark, SQL, notebooks, ML registry & orchestration |
| **Genie Auto-MCP** | Declarative L2 **`DataSpace`** → Trino + Polaris + Envoy AI Gateway + Kong | Apache-2.0 | Self-service read-only natural-language & SQL MCP endpoints per tenant data room |
| **User Control Plane** | **Backstage IDP** + `platctl` CLI + **Sovereign Rust MCP** | Apache-2.0 | Zero-`kubectl` self-service portal, CLI, and audited AI agent interface |

## Three-Layer Separation of Duties (L0 / L1 / L2)

| Layer | Scope | Owner | Pipeline | Mutates |
| :--- | :--- | :--- | :--- | :--- |
| **L0 — Platform Foundation** | Pluggable Infra Adapter, Talos Linux, Kubernetes, Cilium, MetalLB, cert-manager, Kyverno (incl. Cosign image verification), ArgoCD, **OWASP Dependency-Track**, Keycloak OSS, Strimzi Kafka, Kroxylicious, Kong OSS, Envoy AI Gateway, **Sovereign Lakehouse**, Observability, Backstage & Platform Gateway | Platform Engineering | `.github/workflows/l0-platform.yml` | `l0-platform/**` |
| **L1 — Tenant Provisioning** | Hard-isolated tenant `Namespace` (PSA `restricted`), `ResourceQuota`, `LimitRange`, default-deny `CiliumNetworkPolicy`, Keycloak OIDC `Role`/`RoleBinding`, locked `ArgoCD AppProject`, `KongPlugin`, `KafkaUser`, Envoy AI Gateway token quota, **Lakehouse Tenant RBAC/Catalog Config**, and **Tenant Database Stack (`CNPG+pgvector`, `Valkey`, `FerretDB`, `Qdrant`)** | Platform Engineering (approved PR) | `.github/workflows/l1-tenant-provision.yml` | `tenants/<id>/tenant.yaml` -> `tenants/<id>/generated/**` |
| **L2 — Tenant Self-Service** | Tenant workloads (`Workload`, hardened `Deployment`/`Service`, `<tenant-id>.` `KafkaTopic`, `HTTPRoute`, **`SparkApplication`**, and Genie **`DataSpace`** Auto-MCP) | Tenant Teams | `.github/workflows/l2-tenant-change.yml` & `.github/workflows/tenant-golden-pipeline.yml` | `tenants/<id>/workloads/**` only |

## Supply-Chain Security & Tenant Golden Pipeline

Every PR in this repository runs all platform quality gates on GitHub-hosted `ubuntu-latest` runners:
- **Secret Scanning**: Gitleaks
- **SAST**: Semgrep (`p/python`, `p/dockerfile`, `p/kubernetes`, `p/terraform`, `p/owasp-top-ten`, SARIF artifact)
- **DAST**: OWASP ZAP Baseline against the hardened loopback Platform Gateway & DataSpace MCP OpenAPI smoke target
- **IaC & Manifest Validation**: OpenTofu `fmt`/`validate`, Trivy config scan (`HIGH,CRITICAL`), `kubeconform -strict`
- **SBOM & Continuous CVE Governance**: Syft CycloneDX SBOM artifact + automatic `POST /api/v1/bom` upload to L0 **OWASP Dependency-Track** when `DEPENDENCY_TRACK_URL` and `DEPENDENCY_TRACK_API_KEY` secrets are configured
- **Admission Enforcement**: Kyverno `verify-signed-images` enforces **Sigstore Cosign** keyless OIDC signatures and CycloneDX SBOM attestations on tenant Pods

L2 tenant application repositories enforce all seven gates in one reusable workflow:

```yaml
jobs:
  golden-pipeline:
    uses: LordGnomish/Platform/.github/workflows/tenant-golden-pipeline.yml@main
    with:
      image_name: tenant-payments-api
      run_tests_command: pytest -v
      sign_and_push: ${{ github.ref == 'refs/heads/main' }}
    secrets: inherit
```

## Quickstart

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
pytest -v l0-platform/tests l1-tenants/generator l2-workloads/validator
python3 l1-tenants/generator/render_tenant.py tenants/_example/tenant.yaml --check
python3 l2-workloads/validator/validate_l2_change.py \
  --changed-files \
  tenants/_example/workloads/sample-api.yaml \
  tenants/_example/workloads/sample-api-deployment.yaml \
  tenants/_example/workloads/sample-events-topic.yaml \
  tenants/_example/workloads/sample-httproute.yaml \
  tenants/_example/workloads/sample-spark-job.yaml \
  tenants/_example/workloads/sample-dataspace-mcp.yaml
```

## License

Licensed under the [Apache License 2.0](LICENSE).
