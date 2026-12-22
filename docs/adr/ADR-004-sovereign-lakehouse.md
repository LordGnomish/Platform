# ADR-004: Sovereign Multi-Tenant Lakehouse & Genie-Style Auto-Generated DataSpace MCP

- **Status**: Accepted
- **Date**: 2026-12-22

## Context

Data engineering, BI analytics, and AI/ML workloads require a full Databricks-class Lakehouse (object storage, open Iceberg governance catalog, Spark compute, interactive SQL, notebooks, ML experiment tracking, orchestration, and natural-language AI/BI data rooms like Databricks Genie) without proprietary lock-in or per-DBU licensing.

## Decision

### 1. 100% Open-Source L0 Lakehouse (`l0-platform/bootstrap/lakehouse/`)
- **MinIO**: S3-compatible object storage (ZFS/PVC backed) for Apache Iceberg warehouses & MLflow artifacts.
- **Apache Polaris** (Apache-2.0): Iceberg REST Catalog (Unity Catalog OSS equivalent) with multi-tenant catalog namespaces, credential vending & RBAC.
- **Kubeflow Spark Operator** (Apache-2.0): Declarative batch & streaming `SparkApplication` CRD execution in tenant namespaces.
- **Trino** (Apache-2.0): Distributed interactive SQL engine wired to Apache Iceberg (Polaris REST) + Strimzi Kafka (Kroxylicious) with **Keycloak OSS OIDC**.
- **Zero to JupyterHub**: Keycloak OIDC notebooks spawned strictly under PSA `restricted`.
- **MLflow** (Apache-2.0): Experiment tracking & model registry backed by PostgreSQL + MinIO S3.
- **Dagster** (Apache-2.0): Declarative asset/pipeline orchestration on Kubernetes.

### 2. L1 Multi-Tenant Lakehouse Isolation
Enabling `lakehouse` in `tenants/<id>/tenant.yaml` deterministically generates `08-lakehouse-tenant.yaml`:
- Strictly namespace-scoped `spark-driver` `ServiceAccount`, `Role`, and `RoleBinding` inside `tenant-<id>`.
- `ConfigMap` declaring the tenant's Polaris catalog namespace, MinIO warehouse prefix (`s3://tenant-<id>-lakehouse/warehouse`), storage quota, `maxSparkExecutors`, `trinoMemoryLimit`, and `mlflowExperimentPrefix`.
- Cilium egress allow rule from `tenant-<id>` to `lakehouse`.

### 3. L2 Self-Service `SparkApplication` & Genie-Style `DataSpace` → Auto-Generated MCP
- **`SparkApplication`**: Tenants submit declarative Spark jobs under `tenants/<id>/workloads/`; `validate_l2_change.py` enforces tenant namespace match, pinned image (no `:latest`), non-root execution, and `executor.instances <= lakehouse.maxSparkExecutors`.
- **`DataSpace` → Auto-Generated MCP (Databricks Genie Equivalent)**:
  - Tenants declare a `platform.sovereign.io/v1alpha1` `DataSpace` resource specifying `polarisCatalog`, `allowedTables` (strictly scoped to their tenant catalog/prefix), mandatory `readOnly: true`, bounded `maxRows` and `queryTimeoutSeconds`, `businessGlossary`, `oidcAllowedGroups`, and `aiModelRoute` (via **Envoy AI Gateway**).
  - When `exposeMcp: true`, the Sovereign Platform exposes an isolated, Keycloak OIDC-protected, read-only MCP endpoint behind **Kong OSS** providing four audited tools:
    - `list_tables` (scoped strictly to `allowedTables`)
    - `describe_schema` (Iceberg schema + `businessGlossary` annotations)
    - `ask_data` (natural-language to validated read-only Trino SQL via **Envoy AI Gateway**)
    - `run_validated_sql` (AST-checked `SELECT`-only Trino execution capped by `maxRows` and `queryTimeoutSeconds`)

## Consequences

- **Positive**: Full Databricks + Genie capabilities on sovereign hardware, 100% open-source, with hard multi-tenant isolation enforced in CI, Polaris, Trino, Kong, and Envoy AI Gateway.
- **Trade-offs**: Every `DataSpace` is strictly read-only and bounded to L1-approved tenant catalogs and tables.
