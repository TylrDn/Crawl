# Architecture

## Flow

Scheduler/API -> Temporal DiscoveryWorkflow:
1. expand: lead agent turns a goal into query variants (small model).
2. discover: GitHub GraphQL/REST (rate-limited), sitemaps, feeds, public datasets.
3. fetch: tiered fetchers (static HTTP, Scrapy, Crawl4AI, browser agent last).
4. extract: schema JSON (CSS/XPath first, LLM extraction only for messy pages).
5. evaluate: structured-signal score, LLM only on shortlist.
6. verify: code checks, then LLM entailment on evidence only.
7. export: ranked table behind approval gate.

## Crawler core (applies to Scrapy/bulk tier)
- Two-tier frontier: priority queues in front, per-host back queues with next-allowed-fetch timers.
- Partition by host hash so one worker owns a host's robots.txt, DNS cache and rate limit.
- Dedup before enqueue: normalized URL + Bloom filter (pair with exact store in Postgres to avoid silent drops); content hash and SimHash after fetch.
- Store snapshots as WARC or content-addressed blobs.

## GitHub-specific constraints
- Search: 30 requests/min authenticated (10/min code search); up to 100 concurrent requests shared across REST and GraphQL.
- Strategy: one shared Redis token bucket; use GraphQL batching for metadata; ETag caching; search only for candidate discovery.

## Data model (Postgres)
runs, run_manifest, sources, repos, evidence (url, snapshot_hash, fetched_at), claims (text, evidence_ids, verdict), scores, embeddings (pgvector).

## Model tiers (LiteLLM)
Small: expansion, extraction. Strong: entailment/verification. Local models optional behind the same gateway.

## Staged deployment
v1: Temporal, Postgres, Redis, local blob disk, Langfuse Cloud or OTel files. v2: SeaweedFS, self-hosted Langfuse (needs Postgres, Redis, ClickHouse), Scrapy bulk crawling.
