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

All pull requests are automatically scanned with `gitleaks` and `trivy config`.
