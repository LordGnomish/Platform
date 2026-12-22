# Security Policy

## Reporting a Vulnerability

If you discover a security vulnerability in this repository, **do not** open a public GitHub issue.

Please report it privately using GitHub's **Private Vulnerability Reporting** feature on the repository's **Security** tab. Include:
- A clear description of the vulnerability and affected layer (L0, L1, L2, or CI/CD).
- Reproduction steps or a proof-of-concept manifest/PR.
- Potential impact on tenant isolation or cluster integrity.

## Public Repository Hygiene

This is a **public** repository. Contributors and maintainers must **never** commit:
- Private or public production IP addresses, internal hostnames, or personal domains.
- API tokens, kubeconfigs, talosconfigs, TLS private keys, or credentials.
- Personal email addresses or hardware MAC addresses.

## Automated Supply-Chain Security Gates

All pull requests are automatically validated on GitHub-hosted `ubuntu-latest` runners with:
- **Gitleaks** (secret scanning)
- **Semgrep** (SAST across Python, Dockerfile, Kubernetes, Terraform, and OWASP Top 10 rules, SARIF artifact)
- **Trivy** (IaC misconfiguration and vulnerability scanning, failing on `HIGH,CRITICAL`)
- **OWASP ZAP Baseline** (DAST against the loopback Platform Gateway & DataSpace MCP OpenAPI smoke target)
- **Syft CycloneDX SBOM** generation + automatic upload to L0 **OWASP Dependency-Track** when configured
- **Sigstore Cosign + Kyverno** (`verify-signed-images` enforces keyless OIDC image signatures and CycloneDX SBOM attestations at cluster admission)
