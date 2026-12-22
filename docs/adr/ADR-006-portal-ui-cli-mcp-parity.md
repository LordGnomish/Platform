# ADR-006: Developer Portal 3-Surface Parity (UI / CLI / MCP) & Event-Driven Gateway Contract

- **Status**: Accepted
- **Date**: 2026-12-22

## Context

The Sovereign Platform Developer Portal serves human engineers through a Backstage-based Reference UI (HIVE, covering 10 domain modules: Home/Workspace, Discover, Build, AI & ML Hub, Operate, Govern, Security, FinOps, Learn, and Talk to Hive), terminal/CI automation users through a CLI, and AI/automation agents through the Model Context Protocol (MCP).

Building separate business logic per interface leads to authorization drift, inconsistent validation, missing audit trails, and uneven feature availability. Additionally, every mutating portal action must cleanly integrate with the Platform **API Gateway (Kong OSS)**, **Event Gateway**, and **Strimzi Kafka** so downstream GitOps controllers, notification engines, and compliance consumers react to a single canonical event stream.

## Decision

1. **Single-Source-of-Truth Capability Registry (`platform-interfaces/portal_core/registry.py`)**:
   - Every Developer Portal capability is declared once in `CAPABILITY_REGISTRY` with its canonical HTTP method/path (`/api/v1/portal/...`), JSON Schema Draft 2020-12 input contract, RBAC/tenant scope, CLI group/command, MCP tool name & annotations (`readOnlyHint`, `destructiveHint`, `idempotentHint`), and CloudEvents/Kafka event binding.
   - `build_openapi_spec()` generates the authoritative **OpenAPI 3.1.0** specification consumed by API Gateway (Kong OSS), UI adapters, CLI, and MCP.

2. **Three Cohesive Surfaces Sharing One Typed Client (`PortalApiClient`)**:
   - **Reference UI (Backstage / HIVE)**: Unmodified UI shell wired to `/api/v1/portal/...` through API Gateway.
   - **Platform CLI (`platform-cli`)**: Thin, typed CLI backed 100% by `PortalApiClient`, supporting `--json` / table output, `--api-url`, Bearer token via `PLATFORM_API_TOKEN`, non-zero exit codes, and `--dry-run` on all mutating actions.
   - **Platform MCP Server (`platform-mcp`)**: Hardened non-root Streamable HTTP (`/mcp`) & `stdio` MCP server backed 100% by `PortalApiClient`, enforcing explicit MCP tool annotations, `PLATFORM_MCP_READ_ONLY` safety switch, constant-time Bearer auth, DNS rebinding `Host` validation, `/healthz` observability, and structured JSON audit logging.

3. **API Gateway <-> Event Gateway <-> Strimzi Kafka Alignment**:
   - Every mutating portal operation emits a **CloudEvents 1.0** JSON envelope (`specversion: "1.0"`, `id`, `source: "urn:sovereign-platform:portal:api-gateway"`, `type: "io.sovereign.platform.portal.<domain>.<action>.v1"`, `subject`, `time`, `actor`, `correlationid`, `tenantid`, `kafkatopic`, `data`).
   - **Strimzi Kafka Topic Isolation**:
     - Tenant-scoped mutations publish exclusively to `<tenant_id>.portal.<domain>.events.v1`, preserving L1 Strimzi `KafkaUser` ACL prefix isolation.
     - Platform-scoped mutations (L1 tenant creation, governance approvals, platform DR drills) publish to `platform.portal.<domain>.events.v1`.
   - `--dry-run` validates schema and RBAC and previews the target Kafka topic without mutating state or emitting an event.

4. **CI-Enforced Parity**:
   - `platform-interfaces/tests/test_portal_parity.py` runs in GitHub-hosted `ubuntu-latest` CI and fails the build if any capability lacks OpenAPI, CLI, MCP, annotation, or CloudEvents/Kafka parity.

## Consequences

- **Positive**: Guaranteed 1:1 UI / CLI / MCP parity; zero duplicate authorization or validation logic; clean plug-in point for live Kong OSS API Gateway, Event Gateway, and Strimzi Kafka adapters; 100% infrastructure-agnostic.
- **Trade-offs**: New portal features must be registered in `CAPABILITY_REGISTRY` first before exposing them on any surface.
