# SPEC: Crawl

Build in order. A milestone is done only when its acceptance tests pass, lint is clean, and the golden-set eval has not regressed.

Status: M1, M4, M5 and M6 acceptance tests pass on disposable local services.
M0, M2, M3 and M7 are implemented and tested but not complete: M0, M3 and the
M7 eval regression gate lack human labels, and M2 lacks extraction and GraphQL
batching. Everything is proven on recorded and synthetic inputs with stand-in
models; nothing has run live. M8 is not started. See the README table. [Overnight gates and handoff](docs/OVERNIGHT.md) supplement
the acceptance tests below. Do not substitute fixture agreement for relevance.

Assumed defaults (change in docs/DECISIONS.md): v1 target is repo discovery for personal/research use; model budget about 50 USD/month; runs on a single Docker host; Temporal for orchestration.

## M0 Foundation, evals and supply chain
- LICENSE: official Apache-2.0 text (copy from apache.org). NOTICE file kept current.
- uv project, src/crawl package, ruff, pytest, pre-commit with secret scanning.
- Supply chain: hash-pinned lockfile (uv.lock committed; install with --frozen); Docker images pinned by digest, no latest or floating tags; dependency cooldown (do not install versions published in the last 7 days; e.g. uv exclude-newer); CI dependency audit; Dependabot or Renovate with cooldown.
- Build and test only in a sandbox that holds no production keys.
- Golden set: 50 labeled repos in tests/golden/ (expected rubric scores, license, activity) and an offline eval script reporting agreement with labels.
- Acceptance: pytest, ruff and frozen-fixture eval run without live source calls. Audit using a dated advisory snapshot; refresh it separately and fail closed if missing or stale. CI fails on an unpinned dependency or image.

## M1 Storage and infra
- Disposable local Compose: Postgres+pgvector and Valkey (Redis protocol). Add Temporal only for M4; defer optional UI and object storage until needed.
- Migrations: runs, sources, repos, evidence, claims, scores, embeddings, run_manifest.
- BlobStore interface with LocalDisk implementation (content-addressed by SHA-256); S3 implementation deferred to M8.
- URL normalization and dedup (unique normalized URL); content-hash and SimHash near-duplicate detection.
- Acceptance: integration tests for dedup, blob round-trip, migration up/down.

## M2 Fetch layer v1 (tiers 1-2)
- GitHub client: REST + GraphQL, token from env, ETag caching, reads X-RateLimit headers; respect lower server limits and Retry-After with a shared Valkey token bucket; GraphQL batching for metadata.
- httpx static fetcher with trafilatura/selectolax extraction. Politeness: per-host queue with next-allowed-fetch timer, robots.txt cache, exponential backoff, max page size, max redirect depth, private-IP/SSRF blocking.
- Every fetch stores a content-addressed snapshot and metadata.
- Acceptance: recorded-fixture tests (no live network); rate-limiter proves min interval per host and GitHub search budget; SSRF tests reject 127.0.0.1, 10.0.0.0/8, link-local, metadata IPs.

## M3 Agents, scoring and verification
- ModelClient interface (complete, structured output, usage/cost reporting) with thin adapters per provider; no multi-provider gateway library. Tier routing (small vs strong), retries and per-run budget enforcement implemented in-house and unit tested. Provider keys are read from env only and never logged.
- lead: expands goal into query variants; planner ranks candidates.
- evaluator: structured-signal score first (license, last push, stars/forks, issue activity, docs/tests); LLM used only for fit/README judgment on a shortlist.
- verifier tier 1 (code): every claim cites evidence IDs that exist; quoted spans appear verbatim in the snapshot.
- verifier tier 2 (LLM entailment): judge sees only retrieved evidence and must say supported/unsupported/insufficient. Claims need >=2 independent sources or a primary source (repo file/API).
- Metrics: faithfulness (supported claims / total), cost per accepted result.
- Acceptance: fake-ModelClient unit tests; budget overrun aborts; unsupported claims are rejected; eval agreement threshold set from the golden set.

## M4 Workflows (Temporal)
- DiscoveryWorkflow (expand, discover, fetch, extract, evaluate, verify, export). Network/LLM only in activities; idempotent; retries with backoff; Continue-As-New for large runs; signals for pause/cancel/approve.
- Acceptance: Temporal test env tests for happy path, activity retry, worker-restart resume, cancel, and kill switch.

## M5 Observability and reproducibility
- OpenTelemetry spans around every LLM and tool call; Langfuse SDK; cost per run in Postgres; budget alerts.
- run_manifest records model versions, prompts, config hash, git SHA, lockfile hash.
- Acceptance: nested-span trace test; re-running a manifest on fixtures reproduces the same ranking.

## M6 Export and approval gate
- Exporters: CSV (default), Google Sheets, Notion via adapter interface.
- Outbound actions queue as pending until an approval signal.
- Acceptance: no external write without approval; audit log of approvals.

## M7 CI/CD and hardening
- GitHub Actions: lint, tests, eval regression gate, secret scan, dependency and license audit (fail on AGPL/GPL code dependencies and on missing NOTICE attributions), pinned action SHAs.
- Prompt-injection test suite: pages containing malicious instructions must not change tool use.
- Acceptance: CI green; injection suite passes.

## M8 Scale and advanced crawl tiers (after v1 is stable)
- Scrapy bulk spiders with WARC output; Crawl4AI/Playwright JS tier; sandboxed browser agent; domain frontier with priority queues; Common Crawl/GH Archive ingestion.
- SeaweedFS blob store (S3 API); self-hosted Langfuse.
- When Crawl4AI is added, NOTICE and README must carry the required attribution; CI enforces it.
- Acceptance: load test within budget; crawl politeness metrics dashboard; browser tier runs in an isolated container with no secrets.

## Later (separate spec)
- Sales funnel module: licensed lead data only, Twenty CRM adapter, campaign drafts with mandatory human approval, GDPR/CAN-SPAM checklist.
- Qdrant if pgvector is outgrown; MiroFlow as an alternative agent runtime.

## Non-goals
- Autonomous outbound email. Bypassing anti-bot protections. Retaining personal data beyond what a run needs.
