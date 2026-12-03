# Target architecture

Only the offline baseline described in the README is implemented. Keep its
CSV/snapshot/manifest replay contract when introducing live adapters.

## Flow

Scheduler/API -> Temporal DiscoveryWorkflow:
1. expand: lead agent turns a goal into query variants (small model).
2. discover: GitHub GraphQL/REST (rate-limited), sitemaps, feeds.
3. fetch: httpx static tier in v1; Scrapy, Crawl4AI and a sandboxed browser agent in M8.
4. extract: schema JSON (CSS/XPath first, LLM extraction only for messy pages).
5. evaluate: structured-signal score, LLM only on shortlist.
6. verify: code checks, then LLM entailment on evidence only.
7. export: ranked table behind approval gate.

## Crawler core (applies to the M8 bulk tier; v1 uses the same politeness rules)
- Two-tier frontier: priority queues in front, per-host back queues with next-allowed-fetch timers.
- Partition by host hash so one worker owns a host's robots.txt, DNS cache and rate limit.
- Dedup before enqueue: normalized URL + Bloom filter (pair with exact store in Postgres to avoid silent drops); content hash and SimHash after fetch.
- Store snapshots as WARC or content-addressed blobs.

## GitHub-specific constraints
- Search: 30 requests/min authenticated (10/min code search); up to 100 concurrent requests shared across REST and GraphQL.
- Strategy: shared Valkey token bucket; GraphQL batching for metadata; ETag caching. Record query, page, truncation and `incomplete_results`. Never imply exhaustive coverage.

## Model access
In-house ModelClient interface: complete(), structured output, usage and cost reporting. One thin adapter per provider. Tier routing (small for expansion/extraction, strong for entailment), retries and budget caps live in our code. Local models can sit behind the same interface.

## Data model (Postgres)
runs, run_manifest, sources, repos, evidence (url, snapshot_hash, fetched_at), claims (text, evidence_ids, verdict), scores, embeddings (pgvector).

## Staged deployment
Local: offline CLI, then Postgres/Valkey for integration tests. M4+: Temporal
owns jobs, bounded batches, approvals and recovery, not an unbounded activity
history per URL. Keep observations separate from blob identity: a 304 points to
prior bytes but has its own timestamp and headers. Never merge away a source
because its text was similar. Use local OTel output by default. Evaluate
SeaweedFS, browser rendering and archive ingestion only at M8.
