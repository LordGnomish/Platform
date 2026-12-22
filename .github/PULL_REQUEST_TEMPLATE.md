## Change Layer

- [ ] **L0 — Platform Foundation** (`l0-platform/**`)
- [ ] **L1 — Tenant Provisioning** (`tenants/<id>/tenant.yaml`)
- [ ] **L2 — Tenant Workload Self-Service** (`tenants/<id>/workloads/**`)
- [ ] **Docs / Tooling / CI**

## Summary

<!-- Describe what this PR changes and why. -->

## Security & Public Hygiene Checklist

- [ ] No real IPs, personal domains, credentials, kubeconfigs, or secrets committed.
- [ ] All workloads run non-root with read-only rootfs, dropped `ALL` capabilities, and explicit resource requests/limits.
- [ ] L2 changes touch **only** `tenants/<tenant-id>/workloads/**`.
- [ ] Local validation (`pytest`, `tofu validate`, `kubeconform`) passes.
