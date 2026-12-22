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

## Developer Portal 3-Surface Parity Matrix (HIVE UI <-> Core API <-> Event Gateway / Strimzi Kafka <-> CLI <-> MCP)

All **41** Developer Portal capabilities are generated from a single source of truth (`platform-interfaces/portal_core/registry.py`) and verified in CI (`platform-interfaces/tests/test_portal_parity.py`).

| HIVE UI Module | Core API Route | CLI Command | MCP Tool | Annotation | Strimzi Kafka Topic (CloudEvents 1.0) |
| :--- | :--- | :--- | :--- | :--- | :--- |
| Home & Operate | `GET /api/v1/portal/health` | `platform health status` | `portal_health_status` | readOnly | — |
| My Workspace | `GET /api/v1/portal/workspace/summary` | `platform health workspace` | `portal_workspace_summary` | readOnly | — |
| Govern | `GET /api/v1/portal/tenants` | `platform tenant list` | `portal_tenant_list` | readOnly | — |
| Govern | `GET /api/v1/portal/tenants/{tenant_id}` | `platform tenant get` | `portal_tenant_get` | readOnly | — |
| Govern | `POST /api/v1/portal/tenants` | `platform tenant create` | `portal_tenant_create` | mutating | `platform.portal.govern.events.v1` |
| Govern | `GET /api/v1/portal/tenants/{tenant_id}/quota` | `platform tenant quota` | `portal_tenant_quota_get` | readOnly | — |
| Govern | `GET /api/v1/portal/access-requests` | `platform tenant access-requests` | `portal_access_request_list` | readOnly | — |
| Govern | `POST /api/v1/portal/approvals/{approval_id}/decision` | `platform tenant decide-approval` | `portal_approval_decide` | mutating | `platform.portal.govern.events.v1` |
| Discover | `GET /api/v1/portal/catalog/assets` | `platform discover search` | `portal_catalog_search` | readOnly | — |
| Discover | `GET /api/v1/portal/api-gateway/registrations` | `platform discover list-apis` | `portal_api_registration_list` | readOnly | — |
| Discover | `POST /api/v1/portal/api-gateway/registrations` | `platform discover register-api` | `portal_api_registration_create` | mutating | `{tenant_id}.portal.discover.events.v1` |
| Discover | `GET /api/v1/portal/event-gateway/exposures` | `platform discover list-events` | `portal_event_exposure_list` | readOnly | — |
| Discover | `POST /api/v1/portal/event-gateway/exposures` | `platform discover expose-event` | `portal_event_exposure_create` | mutating | `{tenant_id}.portal.discover.events.v1` |
| Discover | `GET /api/v1/portal/data-products` | `platform data-product list` | `portal_data_product_list` | readOnly | — |
| Discover | `POST /api/v1/portal/data-products` | `platform data-product publish` | `portal_data_product_publish` | mutating | `{tenant_id}.portal.dataspace.events.v1` |
| Discover | `POST /api/v1/portal/data-products/{product_id}/grants` | `platform data-product grant-access` | `portal_data_product_grant_access` | mutating | `{tenant_id}.portal.dataspace.events.v1` |
| AI & ML Hub | `GET /api/v1/portal/ai-gateway/routes` | `platform ai-route list` | `portal_ai_route_list` | readOnly | — |
| AI & ML Hub | `POST /api/v1/portal/ai-gateway/routes` | `platform ai-route create` | `portal_ai_route_create` | mutating | `{tenant_id}.portal.ai-gateway.events.v1` |
| AI & ML Hub | `PATCH /api/v1/portal/ai-gateway/routes/{route_id}` | `platform ai-route update` | `portal_ai_route_update` | mutating | `{tenant_id}.portal.ai-gateway.events.v1` |
| AI & ML Hub | `PUT /api/v1/portal/ai-gateway/routes/{route_id}/guardrail` | `platform ai-route set-guardrail` | `portal_ai_route_set_guardrail` | mutating | `{tenant_id}.portal.ai-gateway.events.v1` |
| AI & ML Hub | `GET /api/v1/portal/genie/instances` | `platform genie list` | `portal_genie_list` | readOnly | — |
| AI & ML Hub | `POST /api/v1/portal/genie/instances` | `platform genie provision` | `portal_genie_provision` | mutating | `{tenant_id}.portal.genie.events.v1` |
| AI & ML Hub | `DELETE /api/v1/portal/genie/instances/{instance_id}` | `platform genie revoke` | `portal_genie_revoke` | destructive | `{tenant_id}.portal.genie.events.v1` |
| AI & ML Hub | `GET /api/v1/portal/agents` | `platform genie list-agents` | `portal_ai_agent_list` | readOnly | — |
| AI & ML Hub | `POST /api/v1/portal/agents` | `platform genie register-agent` | `portal_ai_agent_register` | mutating | `{tenant_id}.portal.genie.events.v1` |
| Build | `GET /api/v1/portal/golden-paths` | `platform preview golden-paths` | `portal_golden_path_list` | readOnly | — |
| Build | `POST /api/v1/portal/golden-paths/{template_id}/execute` | `platform preview run-golden-path` | `portal_golden_path_execute` | mutating | `{tenant_id}.portal.build.events.v1` |
| Build | `GET /api/v1/portal/previews` | `platform preview list` | `portal_preview_list` | readOnly | — |
| Build | `POST /api/v1/portal/previews` | `platform preview create` | `portal_preview_create` | mutating | `{tenant_id}.portal.build.events.v1` |
| Build | `DELETE /api/v1/portal/previews/{preview_id}` | `platform preview destroy` | `portal_preview_destroy` | destructive | `{tenant_id}.portal.build.events.v1` |
| FinOps | `GET /api/v1/portal/finops/scorecards/{tenant_id}` | `platform finops scorecard` | `portal_finops_scorecard_get` | readOnly | — |
| FinOps | `GET /api/v1/portal/finops/anomalies` | `platform finops anomalies` | `portal_finops_anomalies_list` | readOnly | — |
| Security | `GET /api/v1/portal/security/posture/{tenant_id}` | `platform security posture` | `portal_security_posture_get` | readOnly | — |
| Security | `GET /api/v1/portal/security/findings` | `platform security findings` | `portal_security_findings_list` | readOnly | — |
| Security | `POST /api/v1/portal/security/findings/{finding_id}/triage` | `platform security triage` | `portal_security_finding_triage` | mutating | `{tenant_id}.portal.security.events.v1` |
| Operate | `GET /api/v1/portal/deployments` | `platform operate deployments` | `portal_deployment_list` | readOnly | — |
| Operate | `POST /api/v1/portal/deployments/{deployment_id}/rollback` | `platform operate rollback` | `portal_deployment_rollback` | destructive | `{tenant_id}.portal.operate.events.v1` |
| Operate | `GET /api/v1/portal/incidents` | `platform operate incidents` | `portal_incident_list` | readOnly | — |
| Operate | `GET /api/v1/portal/dr/drills` | `platform dr list` | `portal_dr_drill_list` | readOnly | — |
| Operate | `POST /api/v1/portal/dr/drills` | `platform dr trigger` | `portal_dr_drill_trigger` | mutating | `platform.portal.dr.events.v1` |
| Operate | `GET /api/v1/portal/dr/drills/{drill_id}` | `platform dr get` | `portal_dr_drill_get` | readOnly | — |
| Build | `GET /api/v1/portal/databases` | `platform database list` | `portal_database_list` | readOnly | — |
| Build | `POST /api/v1/portal/databases` | `platform database provision` | `portal_database_provision` | mutating | `{tenant_id}.portal.database.events.v1` |
| Operate | `POST /api/v1/portal/databases/{database_id}/backup` | `platform database backup` | `portal_database_backup` | mutating | `{tenant_id}.portal.database.events.v1` |
| Operate | `DELETE /api/v1/portal/databases/{database_id}` | `platform database delete` | `portal_database_delete` | destructive | `{tenant_id}.portal.database.events.v1` |
