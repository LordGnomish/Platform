# ADR-001: Sovereign L0 / L1 / L2 Platform Model

- **Status**: Accepted
- **Date**: 2026-12-22

## Context

Operating a production-grade Kubernetes platform on sovereign bare-metal/virtualized infrastructure (Proxmox VE) requires repeatable disaster recovery, zero configuration drift, and strict separation of privileges between platform operators and application tenants. Ad-hoc CLI provisioning or manual cluster edits create snowflake clusters that are difficult to audit, upgrade, or rebuild.

## Decision

We adopt a **100% declarative, three-layer GitOps architecture (L0 / L1 / L2)**:

1. **L0 — Platform Foundation (`l0-platform/`)**:
   - Provisions and upgrades virtualized cluster nodes on Proxmox VE using **OpenTofu** (`bpg/proxmox` + `siderolabs/talos`).
   - Runs **Talos Linux** (immutable, API-only, zero SSH, encrypted etcd, Kubernetes API audit logs).
   - Bootstraps **Cilium** (eBPF CNI + `kube-proxy` replacement + Hubble), **MetalLB**, **cert-manager**, **Kyverno**, **ArgoCD** (App-of-Apps), **Observability**, and **Platform Interfaces** (Backstage + Platform Gateway).
   - Executed exclusively via the `l0-platform.yml` pipeline gated by the `platform-prod` GitHub Environment.

2. **L1 — Tenant Provisioning (`l1-tenants/`, `tenants/<id>/tenant.yaml`)**:
   - Onboards and updates tenants declaratively via a strictly schema-validated `tenant.yaml`.
   - A deterministic generator renders the tenant's hard-isolated Kubernetes primitives (Namespace with PSA `restricted`, ResourceQuota, LimitRange, default-deny CiliumNetworkPolicy, scoped OIDC Role/RoleBinding, and locked ArgoCD `AppProject`).
   - Executed via the `l1-tenant-provision.yml` pipeline gated by the `platform-tenants` GitHub Environment.

3. **L2 — Tenant Self-Service (`l2-workloads/`, `tenants/<id>/workloads/**`)**:
   - Enables tenants to deploy and update their own applications independently without platform team intervention for routine releases.
   - Strictly guarded by `validate_l2_change.py` in CI and by ArgoCD `AppProject` + Kyverno in-cluster, ensuring an L2 change can never escape its tenant directory or namespace.

## Consequences

- **Positive**: Full disaster recovery from Git; clear blast-radius boundaries; automated compliance checks on every PR; auditable Git history for every infrastructure, tenant, and workload change.
- **Trade-offs**: Every change requires a PR and pipeline run; direct imperative hotfixes are prohibited.
