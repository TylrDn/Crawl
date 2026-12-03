# SPEC: Crawl

Build in order. A milestone is done only when its acceptance tests pass, lint is clean, and the golden-set eval has not regressed.

Assumed defaults (change in docs/DECISIONS.md): v1 target is repo discovery for personal/research use; model budget about 50 USD/month; runs on a single Docker host.

## M0 Foundation and evals first
- LICENSE: official Apache-2.0 text (copy from apache.org).
- uv project, src/crawl package, ruff, pytest, pre-commit with secret scanning.
- Pin all dependency and Docker image versions (no latest tags).
- Golden set: 50 labeled repos in tests/golden/ (expected rubric scores, license, activity) and an offline eval script reporting agreement with labels.
- Acceptance: pytest, ruff and eval script run offline in CI.

## M1 Storage and infra
- docker-compose: Postgres+pgvector, Redis, Temporal + UI, optional SeaweedFS profile.
- Migrations: runs, sources, repos, evidence, claims, scores, embeddings, run_manifest.
- BlobStore interface with LocalDisk implementation (content-addressed by SHA-256) and S3 implementation.
- URL normalization and dedup (unique normalized URL); content-hash and SimHash near-duplicate detection.
- Acceptance: integration tests for dedup, blob round-trip on both backends, migration up/down.

## M2 Fetch layer (tiers 1-4)
- GitHub client: REST + GraphQL, token from env, ETag caching, reads X-RateLimit headers; search limited to 30/min (code search 10/min) via shared Redis token bucket; GraphQL batching for metadata.
- Politeness: per-host queue with next-allowed-fetch timer, robots.txt cache, exponential backoff, max page size, max redirect depth, private-IP/SSRF blocking.
- Fetchers: httpx static, Crawl4AI JS tier, Scrapy bulk spider; every fetch stores a snapshot (WARC or content-addressed HTML) and metadata.
- Acceptance: recorded-fixture tests (no live network); rate-limiter proves min interval per host and GitHub search budget; SSRF tests reject 127.0.0.1, 10.0.0.0/8, link-local, metadata IPs.

## M3 Agents, scoring and verification
- lead: expands goal into query variants; planner ranks candidates.
- evaluator: structured-signal score first (license, last push, stars/forks, issue activity, docs/tests); LLM used only for fit/README judgment on a shortlist.
- verifier tier 1 (code): every claim cites evidence IDs that exist; quoted spans appear verbatim in the snapshot.
- verifier tier 2 (LLM entailment): judge sees only retrieved evidence and must say supported/unsupported/insufficient. Claims need >=2 independent sources or a primary source (repo file/API).
- LiteLLM tiers: small model for expansion/extraction, strong model for entailment; per-run budget enforced.
- Metrics: faithfulness (supported claims / total), cost per accepted result.
- Acceptance: fake-LLM unit tests; budget overrun aborts; unsupported claims are rejected; eval agreement threshold set from the golden set.

## M4 Workflows
- DiscoveryWorkflow (expand, discover, fetch, extract, evaluate, verify, export). Network/LLM only in activities; idempotent; retries with backoff; Continue-As-New for large runs; signals for pause/cancel/approve.
- Acceptance: Temporal test env tests for happy path, activity retry, worker-restart resume, cancel, and kill switch.

## M5 Observability and reproducibility
- OpenTelemetry spans around every LLM and tool call; Langfuse SDK; cost per run in Postgres; budget alerts.
- run_manifest records model versions, prompts, config hash, git SHA, dependency lockfile hash.
- Acceptance: nested-span trace test; re-running a manifest on fixtures reproduces the same ranking.

## M6 Export and approval gate
- Exporters: CSV (default), Google Sheets, Notion via adapter interface.
- Outbound actions queue as pending until an approval signal.
- Acceptance: no external write without approval; audit log of approvals.

## M7 CI/CD and hardening
- GitHub Actions: lint, tests, eval regression gate, secret scan, dependency and license audit (fail on AGPL/GPL code dependencies).
- Prompt-injection test suite: pages containing malicious instructions must not change tool use.
- Acceptance: CI green; injection suite passes.

## M8 Scale tier (optional, after v1 is stable)
- SeaweedFS blob store, self-hosted Langfuse, Scrapy bulk crawling with WARC output, Common Crawl/GH Archive ingestion, domain frontier with priority queues.
- Acceptance: load test within budget; crawl politeness metrics dashboard.

## Later (separate spec)
- Sales funnel module: licensed lead data only, Twenty CRM adapter, campaign drafts with mandatory human approval, GDPR/CAN-SPAM checklist.
- Qdrant if pgvector is outgrown; MiroFlow as an alternative agent runtime.

## Non-goals
- Autonomous outbound email. Bypassing anti-bot protections. Retaining personal data beyond what a run needs.
