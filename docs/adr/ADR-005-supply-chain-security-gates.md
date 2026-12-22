# ADR-005: Enterprise Software Supply-Chain Security & Quality Gates

- **Status**: Accepted
- **Date**: 2026-12-22

## Context

A sovereign multi-tenant Kubernetes platform must enforce defense-in-depth across every commit, container image, and runtime deployment—without introducing proprietary SaaS dependencies or infrastructure lock-in.

## Decision

We implement five 100% open-source, infrastructure-agnostic supply-chain quality gates across CI/CD and L0 cluster admission:

1. **SAST (Semgrep)**:
   - Every PR runs `semgrep scan` (`p/python`, `p/dockerfile`, `p/kubernetes`, `p/terraform`, `p/owasp-top-ten`) in `.github/workflows/ci.yml`, failing on `ERROR`-severity findings and archiving `semgrep.sarif`.
2. **DAST (OWASP ZAP Baseline)**:
   - Every PR starts the hardened loopback Platform Gateway & DataSpace MCP OpenAPI smoke server (`platform-interfaces/gateway-smoke/server.py`) and runs `ghcr.io/zaproxy/zaproxy:stable zap-baseline.py`, archiving HTML/JSON/Markdown reports.
3. **Keyless Image Signing & Admission Enforcement (Sigstore Cosign + Kyverno)**:
   - L0 Kyverno `ClusterPolicy` `verify-signed-images` (`l0-platform/bootstrap/kyverno/policies/verify-signed-images.yaml`) requires every tenant Pod image from trusted registries to carry both a verified **Sigstore Cosign keyless OIDC signature** (GitHub Actions issuer `https://token.actions.githubusercontent.com`) and a verified **CycloneDX SBOM attestation**, mutating image tags to immutable digests (`mutateDigest: true`).
4. **Continuous SBOM & CVE Governance (OWASP Dependency-Track)**:
   - L0 deploys self-hosted **OWASP Dependency-Track** (`l0-platform/bootstrap/dependency-track/`: PSA `restricted` namespace, hardened `apiServer` + `frontend` + `postgresql`, and default-deny `NetworkPolicy`).
   - CI generates a **CycloneDX SBOM** via Syft on every build and automatically uploads it (`POST /api/v1/bom`) whenever `DEPENDENCY_TRACK_URL` and `DEPENDENCY_TRACK_API_KEY` secrets are configured, falling back gracefully to workflow artifact retention on unauthenticated PRs.
5. **Reusable Tenant Golden Pipeline (`.github/workflows/tenant-golden-pipeline.yml`)**:
   - L2 tenant repositories call a single `workflow_call` pipeline that enforces all seven gates in order: Lint & Unit Tests → Gitleaks Secret Scan → Semgrep SAST → Trivy Vulnerability/Misconfig Scan → Syft CycloneDX SBOM & Dependency-Track Upload → Immutable GHCR Build + Cosign Keyless Sign & CycloneDX Attestation → OWASP ZAP DAST.

## Consequences

- **Positive**: End-to-end SLSA/supply-chain integrity from source commit to cluster admission using 100% Apache-2.0 / CNCF / OWASP tooling, completely decoupled from underlying L0 hardware or cloud providers.
- **Trade-offs**: Unsigned or unattested tenant container images are rejected by Kyverno admission control in-cluster.
