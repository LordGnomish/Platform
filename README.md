# Sovereign Multi-Tenant Platform

A production-grade, 100% Infrastructure-as-Code (IaC), 100% Apache-2.0 / CNCF open-source **multi-tenant sovereign Kubernetes platform** governed by a strict **L0 / L1 / L2** separation-of-duties pipeline model.

Users **never** interact with the cluster via `kubectl`. All platform operations flow exclusively through the self-contained **Backstage Internal Developer Portal (IDP)**, the **Platform CLI (`platctl`)**, or the **Sovereign Rust MCP** control plane, backed by declarative GitOps pull requests.

## 100% Open-Source (Apache-2.0 / CNCF) Stack

| Domain | Component | License | Role |
| :--- | :--- | :--- | :--- |
| **OS & Kubernetes** | Talos Linux + OpenTofu (`bpg/proxmox`, `siderolabs/talos`) | MPL-2.0 / Apache-2.0 | Immutable, SSH-less, API-only Kubernetes nodes on Proxmox VE |
| **Networking** | Cilium eBPF + Hubble + MetalLB | Apache-2.0 | `kube-proxy` replacement, L3/L4/L7 default-deny multi-tenant policies |
| **GitOps & Policy** | ArgoCD + Kyverno + cert-manager | Apache-2.0 | App-of-Apps reconciliation, PSA `restricted`, cluster-wide admission enforcement |
| **Identity Provider** | **Keycloak OSS** | Apache-2.0 | Default OIDC/OAuth2 provider for Backstage, CLI, MCP, Kong, and ArgoCD |
| **Event Streaming** | **Strimzi Kafka (KRaft mode)** | Apache-2.0 | Multi-tenant Kafka with per-tenant `KafkaUser` prefix ACLs (`<tenant-id>.`) |
| **Event Gateway** | **Kroxylicious** (Strimzi ecosystem) | Apache-2.0 | Virtual multi-tenant Kafka clusters, topic/schema policy enforcement & TLS |
| **API Gateway** | **Kong Gateway OSS** (DB-less KIC) | Apache-2.0 | Gateway API `HTTPRoute` ingress & tenant-scoped `KongPlugin` rate limiting |
| **AI Gateway** | **Envoy Gateway + Envoy AI Gateway** | Apache-2.0 (CNCF) | Unified LLM routing, model fallback & per-tenant token rate limiting |
| **User Control Plane** | **Backstage IDP** + `platctl` CLI + **Sovereign Rust MCP** | Apache-2.0 | Zero-`kubectl` self-service portal, CLI, and audited AI agent interface |

## Three-Layer Separation of Duties (L0 / L1 / L2)

| Layer | Scope | Owner | Pipeline | Mutates |
| :--- | :--- | :--- | :--- | :--- |
| **L0 — Platform Foundation** | Proxmox VMs, Talos Linux, Kubernetes, Cilium, MetalLB, cert-manager, Kyverno, ArgoCD, Keycloak OSS, Strimzi Kafka, Kroxylicious, Kong OSS, Envoy AI Gateway, Observability, Backstage & Platform Gateway | Platform Engineering | `.github/workflows/l0-platform.yml` | `l0-platform/**` |
| **L1 — Tenant Provisioning** | Hard-isolated tenant `Namespace` (PSA `restricted`), `ResourceQuota`, `LimitRange`, default-deny `CiliumNetworkPolicy`, Keycloak OIDC `Role`/`RoleBinding`, locked `ArgoCD AppProject`, `KongPlugin`, `KafkaUser` (`<tenant-id>.` ACLs), and Envoy AI Gateway token quota | Platform Engineering (approved PR) | `.github/workflows/l1-tenant-provision.yml` | `tenants/<id>/tenant.yaml` -> `tenants/<id>/generated/**` |
| **L2 — Tenant Self-Service** | Tenant workloads (`Workload`, hardened `Deployment`/`Service`, `<tenant-id>.`-prefixed `KafkaTopic`, approved-domain `HTTPRoute`) | Tenant Teams | `.github/workflows/l2-tenant-change.yml` | `tenants/<id>/workloads/**` only |

## Quickstart

### 1. Local Validation

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
pytest -v
python3 l1-tenants/generator/render_tenant.py tenants/_example/tenant.yaml --check
python3 l2-workloads/validator/validate_l2_change.py \
  --changed-files tenants/_example/workloads/sample-api.yaml \
  tenants/_example/workloads/sample-api-deployment.yaml \
  tenants/_example/workloads/sample-events-topic.yaml \
  tenants/_example/workloads/sample-httproute.yaml
```

### 2. Configure GitHub Environments & Secrets for L0

Create GitHub Environments `platform-prod` (with required reviewers) and `platform-tenants`, then configure:
- **Secrets**: `PROXMOX_API_TOKEN`, `TF_BACKEND_ACCESS_KEY`, `TF_BACKEND_SECRET_KEY`, `ARGOCD_AUTH_TOKEN`
- **Variables**: `PROXMOX_ENDPOINT`, `PROXMOX_NODE`, `CLUSTER_NAME`, `CLUSTER_VIP`, `NETWORK_GATEWAY`, `CONTROLPLANE_NODES_JSON`, `WORKER_NODES_JSON`, `TF_STATE_BUCKET`, `TF_STATE_ENDPOINT`, `ARGOCD_SERVER`

### 3. Run L0, L1, and L2

- **L0**: Trigger **L0 — Platform Foundation** (`workflow_dispatch` with `action=plan`, then `action=apply`).
- **L1**: Use Backstage **Create Isolated Tenant (L1)** (or open a PR adding `tenants/<id>/tenant.yaml`).
- **L2**: Use Backstage **Deploy Tenant Workload (L2)**, `platctl`, or Sovereign MCP to open a PR under `tenants/<id>/workloads/`.

## License

Licensed under the [Apache License 2.0](LICENSE).
