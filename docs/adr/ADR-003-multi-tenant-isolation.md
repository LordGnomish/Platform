# ADR-003: Hard Multi-Tenant Isolation Boundaries

- **Status**: Accepted
- **Date**: 2026-12-22

## Context

Multiple workloads and teams share the Sovereign Kubernetes cluster, event bus, API ingress, and LLM routing plane. Soft namespace conventions are insufficient to prevent lateral movement, noisy-neighbor resource exhaustion, topic hijacking, or privilege escalation.

## Decision

Every tenant provisioned by the **L1 pipeline** receives defense-in-depth isolation across every platform plane:

1. **Compute & Pod Security**: Dedicated `tenant-<id>` Namespace with Pod Security Admission `restricted` + Kyverno `ClusterPolicy` enforcement (non-root, read-only rootfs, drop `ALL`, no privileged or host namespaces) + `ResourceQuota` & `LimitRange`.
2. **eBPF Network Isolation**: Per-tenant `CiliumNetworkPolicy` enforcing default-deny ingress/egress, allowing only intra-namespace traffic, `kong-system` ingress, DNS, declared `egressAllowlist`, and (when enabled) `event-gateway` / `ai-gateway`.
3. **Identity & RBAC (Keycloak OSS)**: Namespace-scoped `Role`/`RoleBinding` bound exclusively to the tenant's Keycloak OIDC group (`oidcGroup`). Zero `cluster-admin`.
4. **GitOps & CI Boundary**: Dedicated ArgoCD `AppProject` (`tenant-<id>`) with `clusterResourceWhitelist: []` and a blacklist blocking L2 from mutating quotas, RBAC, network policies, or `KafkaUser`s. L2 CI (`validate_l2_change.py`) rejects any file outside `tenants/<id>/workloads/**`.
5. **Event Streaming (Strimzi Kafka + Kroxylicious)**: Per-tenant `KafkaUser` with strict `<tenant-id>.` prefix ACLs on topics and consumer groups; L2 `KafkaTopic` declarations are validated to enforce the `<tenant-id>.` prefix and L1 partition caps.
6. **API & AI Gateways (Kong OSS + Envoy AI Gateway)**: Tenant-scoped `KongPlugin` rate limits, L2 `HTTPRoute` hostname validation against L1 `ingressDomains`, and Envoy AI Gateway `BackendTrafficPolicy` enforcing per-tenant LLM token-per-minute quotas.

## Consequences

- **Positive**: End-to-end multi-tenant containment across Kubernetes, eBPF networking, Kafka events, HTTP APIs, and AI token consumption.
- **Trade-offs**: Expanding quotas, egress targets, ingress domains, Kafka partition caps, or AI token budgets requires an approved L1 PR.
