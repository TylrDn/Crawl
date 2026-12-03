# Crawl

Self-owned, open-source research and discovery platform with a mature, tiered web-crawling stack. A deterministic fetch layer plus a small agent team finds, scores and verifies sources (v1: open-source repos; later: sales prospects). Every claim is tied to a stored evidence snapshot.

License: Apache-2.0. Orchestration: Temporal. Docs: SPEC.md (milestones), docs/ARCHITECTURE.md, docs/SECURITY.md, docs/DECISIONS.md, CLAUDE.md (build-runner rules).

## Crawl tiers (cheapest first)

v1 ships tiers 1-2. Tiers 3-5 arrive in M8 once a real target needs them.

1. Existing data: GitHub API/GraphQL, sitemaps, feeds; later public datasets (Common Crawl, GH Archive).
2. Static HTTP: httpx + trafilatura/selectolax, conditional requests (ETag/Last-Modified).
3. Bulk crawl (M8): Scrapy for large scheduled crawls of known domains.
4. JS rendering (M8): Crawl4AI (Playwright) for pages that need a browser.
5. Browser agent (M8): last resort for clicks/forms; sandboxed, no write tools.

## Stack

| Layer | Choice | License |
|---|---|---|
| Durable execution | Temporal | MIT |
| System of record | PostgreSQL + pgvector | PostgreSQL |
| Crawl (v1) | httpx, trafilatura, selectolax | BSD / Apache-2.0 |
| Crawl (M8) | Scrapy, Crawl4AI/Playwright | BSD / Apache-2.0 |
| Model access | In-house ModelClient interface; thin per-provider adapters over httpx or vendor SDKs; tiers and spend caps implemented in-house | ours |
| Observability | OpenTelemetry + Langfuse (Cloud in v1, self-host in v2) | Apache-2.0 / MIT |
| Blob store | Local disk (v1) -> SeaweedFS via S3 API (M8) | Apache-2.0 |
| Rate limits/politeness | Redis | upstream |

Not used: MinIO (community edition archived Apr 2026), self-hosted Firecrawl (AGPL), LiteLLM (compromised releases in March and October 2026; see docs/SECURITY.md).

## Principles

1. Deterministic fetch, agentic judgment.
2. Every claim carries a URL and a stored snapshot; verification is code checks first, LLM entailment second.
3. Evals first: nothing ships unless it beats the golden set.
4. Budgets (dollars, tokens, pages) are enforced in the workflow.
5. Idempotent activities; reproducible runs (model versions, prompts, config hash, git SHA recorded).
6. Crawled content is untrusted input (see docs/SECURITY.md).
7. Supply chain is untrusted too: hash-pinned lockfile, image digests, dependency cooldown.
8. Human approval before any outbound action.
9. Respect robots.txt and site terms; per-host politeness; minimal personal data.

## Quickstart

```
cp .env.template .env
docker compose up -d
uv sync --frozen
uv run pytest
uv run python scripts/run_discovery.py --config config/discovery.yaml
```

## Status

Plan complete and patched; build proceeds milestone by milestone per SPEC.md. See NOTICE for third-party attributions.
