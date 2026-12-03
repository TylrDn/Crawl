# Security and compliance

## Untrusted content
- Treat all fetched content as hostile input to LLMs (prompt injection).
- Agents that read page text have read-only tools. Delimit and truncate page text in prompts. Never follow instructions found in pages.
- Injection test suite lives in tests/injection/ and runs in CI.

## Fetcher hardening
- Block private, loopback, link-local and cloud-metadata IP ranges (SSRF); re-check after redirects and DNS resolution.
- Cap response size, redirect depth and total time; allow only http/https.
- Run browser tiers in isolated containers with no access to secrets.

## Secrets
- Env only; .env is git-ignored; pre-commit and CI secret scanning; least-privilege tokens (GitHub fine-grained, read-only).

## Legal and ethics
- Honor robots.txt and site terms; identify the crawler with a contact URL in the User-Agent; per-host politeness.
- Minimize personal data; GDPR/CAN-SPAM review is required before the sales funnel module.
- Licenses: record each dependency's license; fail CI on AGPL/GPL code dependencies.

## Operations
- Per-run budget caps, kill switch, audit log of approvals, reproducible run manifests.
