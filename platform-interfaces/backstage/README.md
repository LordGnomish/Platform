# Sovereign Platform — Backstage Internal Developer Portal

Self-contained Backstage IDP configuration (100% standalone inside `LordGnomish/Platform`, authenticated via Keycloak OSS OIDC).
Users interact exclusively with this portal, the Platform CLI (`platctl`), or the Sovereign Rust MCP server — never `kubectl`.

## Contents

- `app-config.yaml`: Base Backstage configuration (Keycloak OIDC auth, GitHub Scaffolder integration, catalog locations).
- `catalog-info.yaml`: Root catalog entity registering the platform domain, system, and L1/L2 Scaffolder templates.
- `../backstage-templates/`: Scaffolder templates that open L1 (`create-tenant.yaml`) and L2 (`deploy-workload.yaml`) pull requests.
