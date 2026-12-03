# Security and compliance

This is the target policy. The shipped offline CLI never performs network
fetches or executes source text. Pin checks and a source-tree secret scan are
configured in CI; advisory, license and injection gates remain before live v1.

## Supply chain
- LiteLLM had compromised PyPI releases in March 2026 (1.82.7, 1.82.8) and October 2026 (1.107.0, also in official Docker images); the payloads stole credentials and some ran at Python startup without being imported. We do not depend on it.
- Hash-pinned lockfile installed with --frozen; Docker images pinned by digest; dependency cooldown (no versions younger than 7 days); CI dependency and license audit; pinned GitHub Action SHAs.
- Minimize dependency count; every new dependency is logged with its license in docs/DECISIONS.md.
- Build runners and CI hold no production keys. Rotate keys if a compromised version is ever installed.

## Untrusted content
- Treat all fetched content as hostile input to LLMs (prompt injection).
- Agents that read page text have read-only tools. Delimit and truncate page text in prompts. Never follow instructions found in pages.
- Before enabling models, add the injection suite in tests/injection/ to CI.

## Fetcher hardening
- Block private, loopback, link-local and cloud-metadata IP ranges (SSRF); re-check after redirects and DNS resolution.
- Cap response size, redirect depth and total time; allow only http/https.
- Run browser tiers (M8) in isolated containers with no access to secrets.

## Secrets
- Env only; .env is git-ignored; pre-commit and CI secret scanning; least-privilege tokens (GitHub fine-grained, read-only); never log provider keys.

## Legal and ethics
- Honor robots.txt and site terms; identify the crawler with a contact URL in the User-Agent; per-host politeness.
- Minimize personal data; GDPR/CAN-SPAM review is required before the sales funnel module.
- Licenses: fail CI on AGPL/GPL code dependencies; honor third-party attribution (see NOTICE).

## Operations
- Per-run budget caps, kill switch, audit log of approvals, reproducible run manifests.
