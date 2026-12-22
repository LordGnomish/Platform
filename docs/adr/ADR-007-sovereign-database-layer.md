# ADR-007: Sovereign Multi-Tenant Operational Database Layer (RDBMS, NoSQL & Vector DB)

- **Status**: Accepted
- **Date**: 2026-12-22

## Context

The Sovereign Multi-Tenant Platform provides L0 Streaming (Strimzi Kafka + Kroxylicious Event Gateway) and L0 Lakehouse Analytics (MinIO + Apache Polaris + Trino + Spark + Dagster + MLflow), but previously lacked self-service, multi-tenant operational databases for OLTP relational workloads, low-latency caching/rate-limiting, document storage, and dedicated RAG / AI agent vector search.

To preserve 100% digital sovereignty, open-source licensing (Apache-2.0 / PostgreSQL / BSD-3-Clause), and strict L0/L1/L2 multi-tenant isolation with zero `kubectl` access, the database layer must be operator-managed via ArgoCD, hardened under Kubernetes Pod Security Standards, network-isolated by default-deny Cilium/Kubernetes NetworkPolicies, guarded by Kyverno admission policies, and exposed with 1:1 parity across the Developer Portal API (OpenAPI 3.1), CLI (`platform database`), MCP (`portal_database_*`), and CloudEvents 1.0 / Strimzi Kafka.

## Decision

Adopt a four-engine, 100% open-source, infrastructure-agnostic operational database stack managed under L0 `l0-platform/bootstrap/databases/` and provisioned per tenant through L1 `render_tenant.py` and the Developer Portal:

1. **RDBMS (+ Hybrid Vector) — CloudNativePG (`CNPG`) + `pgvector`** *(Apache-2.0 / PostgreSQL License)*:
   - Per-tenant isolated PostgreSQL clusters deployed inside `tenant-<id>` namespaces.
   - `pgvector` extension enabled by default for hybrid relational + vector similarity queries.
   - Continuous Barman Cloud WAL archiving and scheduled base backups to tenant-scoped MinIO/S3 buckets (`s3://tenant-<id>-backups/cnpg`) enabling automated Point-in-Time Recovery (PITR) and read replicas.
   - TLS enforced for client and replication traffic; no plaintext external exposure.

2. **NoSQL (Cache / Key-Value) — Valkey** *(BSD-3-Clause, Linux Foundation open-source Redis successor)*:
   - Per-tenant isolated instances with TLS-only listener (`--tls-port 6379 --port 0`) and ACL authentication for low-latency application caching, sessions, and AI Gateway / API Gateway rate-limiting.

3. **NoSQL (Document / MongoDB Wire API) — FerretDB** *(Apache-2.0)*:
   - Stateless MongoDB-wire-compatible document proxy backed directly by the tenant's CNPG PostgreSQL cluster via secret-referenced connection URI.
   - Eliminates maintaining a separate document storage engine while inheriting full ACID durability, WAL archiving, and PITR from CNPG.

4. **Dedicated Vector DB (RAG / Agent Memory) — Qdrant** *(Apache-2.0, Rust)*:
   - Dedicated high-scale vector store with low memory footprint, per-tenant collection namespace isolation (`tenant-<id>-*`), API key / JWT RBAC, TLS transport, and automated S3/MinIO snapshots (`s3://tenant-<id>-backups/qdrant`).

### Multi-Tenant Isolation & Security Guardrails

- **Dedicated L0 Namespace**: `platform-databases` with Pod Security Admission `restricted` labels.
- **Zero-Trust Networking**: Default-deny `NetworkPolicy` in `platform-databases` with explicit L4 ingress/egress allowlists; per-tenant `CiliumNetworkPolicy` and `NetworkPolicy` ensuring tenant database pods accept traffic exclusively from pods inside their own `tenant-<id>` namespace.
- **Kyverno Admission Guardrails** (`kyverno-database-policies.yaml`):
  - Enforces Barman S3 backup configuration, explicit storage size, CPU/memory limits, and `platform.sovereign.io/tenant-name` labels on tenant CNPG `Cluster` resources.
  - Enforces non-root execution, `allowPrivilegeEscalation: false`, `capabilities.drop: ["ALL"]`, resource limits, and zero `hostPath` volumes on database pods.
  - Disallows `LoadBalancer` and `NodePort` `Service` types on tenant database services to prevent accidental external plaintext exposure.
- **1:1 Portal API / CLI / MCP Parity**:
  - Four canonical capabilities registered in `CAPABILITY_REGISTRY`: `database_list`, `database_provision`, `database_backup`, and `database_delete`.
  - All mutations support `--dry-run` and emit CloudEvents 1.0 envelopes to `<tenant_id>.portal.database.events.v1`.
  - Destructive `database_delete` enforces separation of duties (`approved_by` must differ from the requesting actor) and respects `PLATFORM_MCP_READ_ONLY`.

## Consequences

- **Positive**: Tenants gain self-service RDBMS, pgvector, KV cache, MongoDB-compatible document API, and high-scale Vector DB with uniform backup, encryption, isolation, and auditability across UI, CLI, and MCP.
- **Trade-offs**: L1 tenant quotas (CPU, memory, PVCs) must be sized to accommodate enabled database engines; FerretDB requires an active tenant CNPG cluster when enabled.
