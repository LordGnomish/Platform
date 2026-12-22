# Platform CLI (`platctl`) & Sovereign Rust MCP Contract

This document defines the exclusive, zero-`kubectl` user-facing control plane contract shared by **Platform CLI (`platctl`)**, the **Sovereign Rust MCP Server**, and **Auto-Generated DataSpace MCP Endpoints** (Databricks Genie equivalent), all authenticated via **Keycloak OSS OIDC**.

## Core Principles

1. **Zero `kubectl`**: Neither CLI users nor MCP agents ever receive cluster admin kubeconfigs.
2. **GitOps-Only Mutations**: Every state-changing tool opens a schema-validated Pull Request against `LordGnomish/Platform` (L1 or L2); direct cluster mutations are forbidden.
3. **Keycloak OIDC & Tenant Scoping**: Every request carries a short-lived Keycloak OIDC JWT mapped to the tenant's `oidcGroup`.
4. **Structured JSON Audit Trail**: Every read, query, and write call emits a structured JSON audit event (`timestamp`, `actor`, `oidc_group`, `tool`, `tenant`, `outcome`, `pr_url`).

## Platform Control Plane Tool Surface

| MCP Tool Name | CLI Command | Layer | Annotation | Description |
| :--- | :--- | :--- | :--- | :--- |
| `platform_status` | `platctl status` | L0 | `readOnlyHint: true` | Returns cluster, Talos/K8s, Cilium, ArgoCD, Kyverno, Keycloak, Kafka, Kong, AI Gateway, and Lakehouse health. |
| `tenant_list` | `platctl tenant list` | L1 | `readOnlyHint: true` | Lists tenants visible to the authenticated actor's Keycloak OIDC groups. |
| `tenant_get` | `platctl tenant get <id>` | L1 | `readOnlyHint: true` | Returns tenant quotas, tier, egress/ingress, Kafka ACLs, AI token quota, and Lakehouse catalog config. |
| `tenant_create_pr` | `platctl tenant create` | L1 | `destructiveHint: false` | Validates `tenant.yaml` against `tenant.schema.json` and opens an L1 PR. |
| `tenant_update_quota_pr` | `platctl tenant quota` | L1 | `destructiveHint: false` | Opens an L1 PR proposing quota, Kafka, AI Gateway, or Lakehouse updates. |
| `workload_list` | `platctl workload list -t <id>` | L2 | `readOnlyHint: true` | Lists workloads deployed inside `tenant-<id>`. |
| `workload_status` | `platctl workload status -t <id> <name>` | L2 | `readOnlyHint: true` | Returns ArgoCD sync state, pod readiness, and sanitized events. |
| `workload_logs` | `platctl workload logs -t <id> <name>` | L2 | `readOnlyHint: true` | Streams bounded, secret-redacted container logs scoped to `tenant-<id>`. |
| `workload_deploy_pr` | `platctl workload deploy -t <id>` | L2 | `destructiveHint: false` | Validates workload/KafkaTopic/HTTPRoute and opens an L2 PR under `tenants/<id>/workloads/`. |
| `workload_rollback_pr` | `platctl workload rollback -t <id> <name>` | L2 | `destructiveHint: false` | Opens an L2 PR reverting a workload manifest to a prior audited Git commit SHA. |
| `lakehouse_catalog_list` | `platctl lakehouse catalogs -t <id>` | L2 | `readOnlyHint: true` | Lists Apache Polaris Iceberg catalogs/schemas authorized for `tenant-<id>`. |
| `spark_submit_pr` | `platctl spark submit -t <id>` | L2 | `destructiveHint: false` | Validates a `SparkApplication` against L1 `maxSparkExecutors` and opens an L2 PR. |
| `spark_job_status` | `platctl spark status -t <id> <name>` | L2 | `readOnlyHint: true` | Returns Kubeflow Spark Operator run state, driver/executor status, and metrics. |
| `mlflow_experiments_list` | `platctl mlflow list -t <id>` | L2 | `readOnlyHint: true` | Lists MLflow experiments under the tenant's L1 `mlflowExperimentPrefix`. |

## Auto-Generated DataSpace MCP Surface (Databricks Genie Equivalent)

When a tenant declares a `kind: DataSpace` resource with `exposeMcp: true` under `tenants/<id>/workloads/`, the platform provisions an isolated, read-only, Keycloak OIDC-protected MCP endpoint behind **Kong OSS** (`https://<tenant-domain>/mcp/dataspace/<name>`) backed by **Trino** + **Apache Polaris** + **Envoy AI Gateway**:

| Auto-Generated MCP Tool | Annotation | Guardrails |
| :--- | :--- | :--- |
| `list_tables` | `readOnlyHint: true` | Returns only tables explicitly listed in `spec.allowedTables`. |
| `describe_schema` | `readOnlyHint: true` | Returns Iceberg column types from Polaris merged with `spec.businessGlossary`. |
| `ask_data` | `readOnlyHint: true` | Translates natural language to read-only Trino SQL via `spec.aiModelRoute` (Envoy AI Gateway), validates AST, executes with `maxRows` + `queryTimeoutSeconds`. |
| `run_validated_sql` | `readOnlyHint: true` | Parses SQL AST (strictly `SELECT` only, zero DDL/DML, zero unapproved tables) and executes via Trino under `maxRows` + `queryTimeoutSeconds`. |

## Error Codes

- `ERR_UNAUTHORIZED_TENANT` (403): Actor's Keycloak OIDC group does not grant access to the requested tenant or DataSpace.
- `ERR_SCHEMA_VALIDATION` (422): Payload failed `tenant.schema.json`, `workload.schema.json`, or `dataspace.schema.json`.
- `ERR_BOUNDARY_VIOLATION` (403): L2 operation attempted to reference a path outside `tenants/<id>/workloads/**`.
- `ERR_UNAPPROVED_DOMAIN` (422): Declared ingress/HTTPRoute host is not in the tenant's L1 `ingressDomains`.
- `ERR_INVALID_TOPIC_PREFIX` (422): Declared `KafkaTopic` does not start with `<tenant-id>.`.
- `ERR_LAKEHOUSE_GUARDRAIL` (422): `SparkApplication` exceeds L1 `maxSparkExecutors` or `DataSpace` references cross-tenant catalog/tables or non-read-only mode.
