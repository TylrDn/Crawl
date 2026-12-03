# Crawl

Self-owned, open-source research and discovery platform with a mature, tiered web-crawling stack. A deterministic fetch layer plus a small agent team finds, scores and verifies sources (v1: open-source repos; later: sales prospects). Every claim is tied to a stored evidence snapshot.

License: Apache-2.0. Orchestration: Temporal. Docs: SPEC.md (milestones), docs/ARCHITECTURE.md, docs/SECURITY.md, docs/DECISIONS.md, CLAUDE.md (build-runner rules).

## Crawl tiers (cheapest first)

1. Existing data: GitHub API/GraphQL, public datasets (Common Crawl, GH Archive), sitemaps, feeds.
2. Static HTTP: httpx + trafilatura/selectolax, conditional requests (ETag/Last-Modified).
3. Bulk crawl: Scrapy for large scheduled crawls of known domains.
4. JS rendering: Crawl4AI (Playwright) for pages that need a browser.
5. Browser agent (Browser Use): last resort for clicks/forms; sandboxed, no write tools.

## Stack

| Layer | Choice | License |
|---|---|---|
| Durable execution | Temporal | MIT |
| System of record | PostgreSQL + pgvector | PostgreSQL |
| Crawl | httpx, Scrapy, Crawl4AI/Playwright | BSD / Apache-2.0 |
| Model gateway | LiteLLM (tiers, spend caps) | MIT |
| Observability | OpenTelemetry + Langfuse (Cloud in v1, self-host in v2) | Apache-2.0 / MIT |
| Blob store | Local disk (v1) -> SeaweedFS via S3 API (v2) | Apache-2.0 |
| Rate limits/politeness | Redis | upstream |

Not used: MinIO (community edition archived Apr 2026), self-hosted Firecrawl (AGPL).

## Principles

1. Deterministic fetch, agentic judgment.
2. Every claim carries a URL and a stored snapshot; verification is code checks first, LLM entailment second.
3. Evals first: nothing ships unless it beats the golden set.
4. Budgets (dollars, tokens, pages) are enforced in the workflow.
5. Idempotent activities; reproducible runs (model versions, prompts, config hash, git SHA recorded).
6. Crawled content is untrusted input (see docs/SECURITY.md).
7. Human approval before any outbound action.
8. Respect robots.txt and site terms; per-host politeness; minimal personal data.

## Quickstart

```
cp .env.template .env
docker compose up -d
uv sync
uv run pytest
uv run python scripts/run_discovery.py --config config/discovery.yaml
```

## Status

Plan complete; build proceeds milestone by milestone per SPEC.md.
