# Crawl

Self-owned, open-source research and discovery system. A deterministic fetch layer plus a small agent team finds, scores and verifies sources (first target: open-source repos; later: sales prospects), with every claim tied to a stored evidence snapshot.

License: Apache-2.0. Orchestration: Temporal. See SPEC.md for milestones and CLAUDE.md for build rules.

## Architecture

```
Scheduler/API -> Temporal workflows
  |- Activity: query expansion (LLM via LiteLLM)
  |- Activity: discover (GitHub API, Crawl4AI fetch; per-host rate limits in Redis)
  |- Activity: extract -> schema JSON
  |- Activity: evaluate + verify (LLM, 2-source rule)
  `- Activity: export (Google Sheets / Notion / CRM) behind a human approval gate
Postgres + pgvector: runs, URLs, dedup, entities, embeddings
MinIO (S3): raw pages (WARC/HTML snapshots)
Redis: rate limits, short-lived crawl state
Langfuse + OpenTelemetry: traces, cost, evals
```

## Stack

| Layer | Choice | License |
|---|---|---|
| Durable execution | Temporal | MIT |
| System of record | PostgreSQL + pgvector | PostgreSQL |
| Crawl/extract | Crawl4AI (Playwright); Scrapy for bulk | Apache-2.0 / BSD |
| Agent loop | Thin hand-rolled or LangGraph loop inside Temporal activities; MiroFlow optional | MIT / Apache-2.0 |
| Model gateway | LiteLLM (provider-agnostic, spend caps) | MIT |
| Observability | Langfuse (self-hosted) + OpenTelemetry | MIT / Apache-2.0 |
| Object storage | MinIO (S3 API) | AGPL (run as separate service only) |
| Cache/limits | Redis | see upstream |

Avoid AGPL libraries as code dependencies. Self-hosted Firecrawl is AGPL-3.0 and is intentionally excluded.

## Principles

1. Deterministic fetch, agentic judgment.
2. Every claim carries a URL and a stored snapshot.
3. Budgets (tokens, pages, dollars) are first-class config enforced in the workflow.
4. Idempotent activities; safe to retry.
5. Human approval before any outbound action (email, CRM writes).
6. Respect robots.txt and site terms; per-host rate limits; minimal personal data (GDPR/CAN-SPAM).

## Scoring rubric (repo discovery)

License (permissive preferred), maintenance (commit in last 90 days), adoption (stars/forks, discounted for inflation), docs and tests, fit to stack.

## Quickstart

```
cp .env.template .env
docker compose up -d
uv sync
uv run pytest
uv run python scripts/run_discovery.py --config config/discovery.yaml
```

## Status

Spec complete; implementation in progress per SPEC.md milestones.
