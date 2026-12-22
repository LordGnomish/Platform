# Platform CLI (`platctl`) & Sovereign Rust MCP Contract

This document defines the exclusive, zero-`kubectl` user-facing control plane contract shared by **Platform CLI (`platctl`)** and the **Sovereign Rust MCP Server**, authenticated via **Keycloak OSS OIDC**.

## Core Principles

1. **Zero `kubectl`**: Neither CLI users nor MCP agents ever receive cluster admin kubeconfigs.
2. **GitOps-Only Mutations**: Every state-changing tool opens a schema-validated Pull Request against `LordGnomish/Platform` (L1 or L2); direct cluster mutations are forbidden.
3. **Keycloak OIDC & Tenant Scoping**: Every request carries a short-lived Keycloak OIDC JWT mapped to the tenant's `oidcGroup`.
4. **Structured JSON Audit Trail**: Every read and write call emits a structured JSON audit event (`timestamp`, `actor`, `oidc_group`, `tool`, `tenant`, `outcome`, `pr_url`).

## Tool & CLI Surface

| MCP Tool Name | CLI Command | Layer | Annotation | Description |
| :--- | :--- | :--- | :--- | :--- |
| `platform_status` | `platctl status` | L0 | `readOnlyHint: true` | Returns cluster health, Talos/K8s versions, Cilium/ArgoCD/Kyverno/Keycloak/Kafka/Kong/AI-Gateway readiness. |
| `tenant_list` | `platctl tenant list` | L1 | `readOnlyHint: true` | Lists tenants visible to the authenticated actor's Keycloak OIDC groups. |
| `tenant_get` | `platctl tenant get <id>` | L1 | `readOnlyHint: true` | Returns tenant quotas, tier, approved egress/ingress, Kafka ACLs, AI token quota, and ArgoCD sync health. |
| `tenant_create_pr` | `platctl tenant create` | L1 | `destructiveHint: false` | Validates a `tenant.yaml` payload against `tenant.schema.json` and opens an L1 PR. |
| `tenant_update_quota_pr` | `platctl tenant quota` | L1 | `destructiveHint: false` | Opens an L1 PR proposing quota, Kafka, AI Gateway, or egress/ingress allowlist updates. |
| `workload_list` | `platctl workload list -t <id>` | L2 | `readOnlyHint: true` | Lists workloads deployed inside `tenant-<id>` with replica/health status. |
| `workload_status` | `platctl workload status -t <id> <name>` | L2 | `readOnlyHint: true` | Returns ArgoCD sync state, pod readiness, and recent sanitized events for a workload. |
| `workload_logs` | `platctl workload logs -t <id> <name>` | L2 | `readOnlyHint: true` | Streams bounded, secret-redacted container logs scoped to `tenant-<id>`. |
| `workload_deploy_pr` | `platctl workload deploy -t <id>` | L2 | `destructiveHint: false` | Validates workload/KafkaTopic/HTTPRoute and opens an L2 PR under `tenants/<id>/workloads/`. |
| `workload_rollback_pr` | `platctl workload rollback -t <id> <name>` | L2 | `destructiveHint: false` | Opens an L2 PR reverting a workload manifest to a prior audited Git commit SHA. |

## Error Codes

- `ERR_UNAUTHORIZED_TENANT` (403): Actor's Keycloak OIDC group does not grant access to the requested tenant.
- `ERR_SCHEMA_VALIDATION` (422): Payload failed `tenant.schema.json` or `workload.schema.json`.
- `ERR_BOUNDARY_VIOLATION` (403): L2 operation attempted to reference a path outside `tenants/<id>/workloads/**`.
- `ERR_UNAPPROVED_DOMAIN` (422): Declared ingress/HTTPRoute host is not in the tenant's L1 `ingressDomains`.
- `ERR_INVALID_TOPIC_PREFIX` (422): Declared `KafkaTopic` does not start with `<tenant-id>.`.
