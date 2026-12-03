# Decisions

- **Offline foundation:** zero Python runtime dependencies; standard library for
  local replay. Dev-only tools: pytest (MIT), Ruff (MIT), uv/uv_build
  (MIT OR Apache-2.0). Introduce the proposed application libraries only in
  the milestones that exercise them. `uv.lock` records resolved Python packages.
- **Secret scan:** Gitleaks CLI (MIT), pinned release archive checked by SHA-256
  before extraction. It scans the tracked tree, not the entire Git history.
- **Advisory audit:** `security/advisories.json` is an OSV snapshot of the
  locked versions, refreshed by hand with `scripts/refresh_advisories.py`. The
  audit fails when it is missing, older than 14 days, or does not cover a
  locked version. pytest moved 8.4.2 -> 9.2.0 for GHSA-6w46-j5rx-g56g.
- **License review:** `security/licenses.json` lists every locked package.
  GPL and AGPL fail; installed metadata is checked as well as the review.
- **Hooks and updates:** pre-commit uses local hooks only (no hook downloads).
  Dependabot proposes uv and Actions updates with a 7-day cooldown; Compose
  image digests are updated by hand.
- **Postgres access (M1):** pg8000 1.31.6 (BSD-3-Clause; pulls asn1crypto MIT,
  python-dateutil BSD-3-Clause, scramp MIT-0, tzdata Apache-2.0). Chosen over
  psycopg (LGPL) and over SQLAlchemy/Alembic to keep the dependency count low;
  migrations are plain paired `.up.sql`/`.down.sql` files run in a transaction.
- **Evidence model (M1):** `evidence` rows are immutable observations with an
  `origin` of live, recorded or synthetic. Each is exactly one of stored bytes,
  a 304 pointer to an earlier observation, or a recorded refusal. SimHash is a
  near-duplicate hint only; sources are never merged on similarity.
- **HTTP and quota clients (M2):** httpx 0.28.1 (BSD-3-Clause; pulls httpcore
  BSD-3-Clause, h11 MIT, anyio MIT, idna BSD-3-Clause, typing-extensions
  PSF-2.0, certifi MPL-2.0, a CA data bundle) and valkey 6.2.0 (MIT). The
  cooldown selected 0.28.1 because 0.29.0 was under seven days old.
- **Fetch policy (M2):** only ports 80 and 443; every hop is re-resolved,
  checked and pinned to the checked address; robots.txt 4xx means no rules,
  anything else (5xx, 429, network error) means do not crawl. The fetcher never
  sleeps through a server block: it records it for all workers and defers.
- **Not built in M2:** HTML extraction (trafilatura/selectolax) and GraphQL
  metadata batching. Neither has an acceptance test in the overnight contract
  and neither has recorded data to test against.
- **Model layer (M3):** no new dependency. `ModelClient` is the only interface;
  budget is reserved before each attempt and every attempt is billed. Models
  have no tools; output outside the schema is rejected. No vendor adapter.
- **Scoring (M3):** structured signals rank every candidate; preferences never
  filter. Unknown signals are named and left out of a renormalized mean, not
  treated as zero. `docs_tests` is always unknown until repository contents are
  fetched. Scoring weights are duplicated from `config/discovery.yaml`, which
  nothing loads yet (no YAML parser dependency).
- **Verification (M3):** a fit score counts only with a supported claim. A
  repository's own description is treated as a primary source, so a claim that
  quotes it verbatim reaches the judge; `tests/injection` keeps that residual
  risk visible as an expected failure.
- **Durable jobs (M4):** temporalio 1.37.0 (MIT; pulls nexus-rpc MIT, protobuf
  BSD-3-Clause, types-protobuf Apache-2.0). Tests run against
  `temporalio/temporal` 1.10.1, the single-process development server, pinned
  by digest. That is a test fixture, not a production deployment: a supported
  production Temporal cluster with its own database roles is still to choose.
- **Job shape (M4):** one workflow per run; only a run id, query strings and
  small summaries cross the workflow boundary. Candidates are rebuilt from
  stored evidence. After `batches_per_run` batches the job continues as new.
  Workers connect as a member of `crawl_app` (SELECT and INSERT only).
- **Tracing (M5):** opentelemetry-sdk 1.45.2 (Apache-2.0, with
  opentelemetry-api and semantic-conventions). Output is a local JSON-lines
  file; nothing is uploaded and Langfuse is not wired in. Spans carry hashes,
  sizes and outcomes only: attribute names that could hold a secret, prompt or
  body are refused in code.
- **Cost and manifest (M5):** each billed model call is a `model_usage` row, and
  a step's budget starts from what the run already spent. Usage from an
  attempt that crashes before it records is lost. The run manifest stores the
  commit, lockfile hash, model names, prompt hashes, input blob hashes, scoring
  date and ranking hash; `reproduce` recomputes the ranking from stored
  evidence. Reproduction is exact only with deterministic models.
- **Exports and approval (M6):** CSV is the only exporter, writing into one
  local directory. Sheets and Notion are an `Exporter` interface with no
  implementation. An export runs only against an unexpired, unused approval
  bound to the payload's SHA-256, and is at most once: the approval is consumed
  before the write, so a failed or interrupted write needs a new decision.
  Approver names are recorded as given; nothing authenticates who sends the
  approve signal, which is a deployment decision still to make.
- **CI hardening (M7):** the audit also fails when a runtime package is missing
  from NOTICE. The eval step applies `tests/golden/floors.json` once it exists;
  no floor is recorded because there are no labels to derive one from. A
  manually triggered `release-gate` job fails until every held-out top 10 is
  judged. The injection suite runs as its own CI step.
- **Lint rules:** `select` in `pyproject.toml` names the rule groups (the ruff
  0.14 defaults), so upgrading ruff does not silently change them.
- **Known friction:** a Dependabot bump of a locked Python package always fails
  the audit until `scripts/refresh_advisories.py` is run on that branch, because
  the snapshot must cover the new version. That is the fail-closed rule; it
  means such bumps need a manual refresh commit.
- **Entry point:** `crawl-job` runs and steers jobs offline only. The worker
  requires a recording and uses stand-in models (fixed rules, zero cost, named
  `stand-in-*` in the manifest). A live mode needs a model adapter and an owner
  decision, so the command has no switch for it.
- **Services:** Valkey (BSD-3-Clause) for the shared quota service. Remove
  legacy Temporal auto-setup and optional UI/storage images from the default
  stack. Add supported, digest-pinned Temporal deployment at M4 with its own roles.
- **Coverage:** language, popularity and license are scoring preferences for
  discovery, not dependency-admission rules. A discovered project's license
  does not grant permission to import its code.

- **Build order (2026-12-03):** overnight change covers baseline through M3;
  M4–M7 follows as a separate change from a fresh checkout.
- **Recorded fixtures:** exact GitHub Search bodies with an allow-list of
  response headers. They include public owner logins, numeric IDs and avatar
  URLs (192 of 300 results are user-owned), and no email addresses.

- Orchestration: Temporal (durable execution, replay recovery, signals for human approval) chosen for long-term growth over Prefect or a Postgres job queue. Accepted cost: determinism rules and more services to operate.
- License: Apache-2.0 (patent grant; matches ecosystem). Crawl4AI adds an attribution condition; tracked in NOTICE.
- Model access: in-house ModelClient with thin adapters. LiteLLM rejected after compromised releases in March and October 2026.
- Storage: Postgres + pgvector first; Qdrant only if outgrown.
- Blob store: local disk v1; SeaweedFS in M8. MinIO rejected: community edition archived Apr 25, 2026.
- Crawling: v1 = GitHub API + httpx; Scrapy, Crawl4AI and browser agent deferred to M8. Self-hosted Firecrawl excluded (AGPL).
- Verification: code checks first, LLM entailment second; evals before features.
- Observability: OTel + Langfuse; Cloud in v1, self-host in M8.
- Supply chain: hash-pinned lockfile, digest-pinned images, 7-day cooldown.
- Assumptions to revisit: v1 goal = repo discovery; budget about 50 USD/month; single Docker host.
