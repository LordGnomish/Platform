# ADR-002: Zero-kubectl User Control Plane (Backstage + CLI + Sovereign MCP)

- **Status**: Accepted
- **Date**: 2026-12-22

## Context

Exposing raw `kubectl` access and kubeconfig files to developers and operators increases the risk of credential leakage, misconfigured RBAC, imperative drift outside GitOps, and steep Kubernetes learning curves.

## Decision

End users and tenant teams **do not receive `kubectl` access** to the cluster. All user interactions with the Sovereign Platform are mediated exclusively through three cohesive, audited interfaces backed by a single **Platform Gateway API**:

1. **Backstage Internal Developer Portal (IDP)**:
   - Service catalog, tenant dashboards, health/observability links, and Scaffolder templates (`create-tenant.yaml`, `deploy-workload.yaml`) that open L1/L2 pull requests.
2. **Platform CLI (`platctl`)**:
   - Developer-friendly CLI authenticated via OIDC for inspecting tenant/workload status, tailing scoped logs, and generating L2 deployment/rollback PRs.
3. **Sovereign Rust MCP Server**:
   - Strongly-typed Model Context Protocol server exposing read-only inspection tools and PR-based mutation tools (see `platform-interfaces/cli-mcp-contract.md`) with structured JSON audit logging and strict input validation.

## Consequences

- **Positive**: Zero imperative cluster drift; unified OIDC authentication and audit trail across UI, CLI, and AI/automation agents; dramatically reduced cognitive load for tenant teams.
- **Trade-offs**: Platform engineering must maintain the Backstage templates, CLI, and MCP tool contract as first-class platform products. Break-glass cluster access is restricted strictly to emergency L0 recovery procedures.
