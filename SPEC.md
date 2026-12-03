# SPEC: Crawl

Goal: a self-owned pipeline that discovers, scores, verifies and exports ranked results with evidence. Build in order. Do not start a milestone until the previous one's acceptance tests pass.

## M0 Foundation
- Add the official Apache-2.0 text as LICENSE (copy from apache.org).
- uv project (pyproject.toml), src/crawl package, ruff, pytest.
- Acceptance: `uv run pytest` and `uv run ruff check .` pass on an empty-but-importable package.

## M1 Infra and storage
- docker-compose services: Postgres+pgvector, Redis, MinIO, Temporal + UI.
- Schema/migrations: runs, sources, repos, evidence, scores, embeddings.
- store.py: upsert with URL normalization and dedup (unique normalized URL).
- Acceptance: integration tests create a run, insert duplicate URLs once, and write/read a blob in MinIO.

## M2 Fetch layer (deterministic)
- tools/github_search.py: search_repos, get_repo, read_file via GitHub REST (token from env), with pagination and rate-limit handling.
- tools/fetch.py: Crawl4AI wrapper fetch_markdown(url) honoring robots.txt, per-host rate limit (Redis), content-hash dedup, snapshot to MinIO.
- Acceptance: tests use recorded fixtures (no live network); rate limiter test proves min interval per host.

## M3 Agents and scoring
- agents/lead.py: expands a goal into N query variants.
- agents/evaluator.py: computes rubric score from metadata (license, last commit, stars, docs/tests presence, stack fit) with weights in config.
- agents/verifier.py: requires >=2 independent evidence items per claim; stores evidence URLs.
- All LLM calls go through LiteLLM with per-run budget enforcement.
- Acceptance: unit tests with a fake LLM; budget overrun aborts the run; claims without evidence are rejected.

## M4 Workflows
- Temporal workflow `DiscoveryWorkflow` composing activities (expand, discover, extract, evaluate, verify, export). LLM and network calls live in activities only.
- Retries with backoff; idempotent activities; Continue-As-New for large runs.
- Acceptance: Temporal test environment tests for happy path, activity failure retry, and worker restart resume.

## M5 Observability
- OpenTelemetry tracing and Langfuse SDK on every LLM call and tool call; cost per run recorded in Postgres.
- Acceptance: a run produces a trace with nested spans; cost totals match recorded usage in tests.

## M6 Export and approval gate
- export.py: ranked table to CSV and Google Sheets/Notion (adapter interface; CSV default).
- Approval gate: outbound actions are queued as pending until a human approves (Temporal signal).
- Acceptance: nothing is exported externally without an approval signal.

## M7 Evals and CI
- Golden dataset of 20 known repos with expected scores; eval script reports precision vs. golden labels.
- GitHub Actions: lint, tests, secret scan.
- Acceptance: CI green; eval script runs offline against fixtures.

## Later (separate nights)
- Sales funnel: lead sourcing from licensed providers (no scraping of personal data), CRM (Twenty) adapter, campaign draft agent with mandatory human approval.
- Optional: Qdrant if pgvector is outgrown; MiroFlow as an alternative agent runtime.

## Non-goals
- Fully autonomous outbound email. Bypassing anti-bot protections. Storing personal data beyond what a run needs.
