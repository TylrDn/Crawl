# Overnight implementation contract

## Launch

After reviewing and merging the foundation PR, start Claude Code in a **fresh
checkout of main**, in a sandbox without production keys. Give it this prompt:

> Read CLAUDE.md and docs/OVERNIGHT.md. Implement the outstanding gates from
> the baseline through M3, in dependency order, on one new integration branch
> from main, one milestone checkpoint per commit, one implementation PR. Stop
> after M3. Start by reproducing the README demo.
> Use fake providers and recorded/synthetic source responses; spend nothing,
> send nothing, and deploy nothing. Run every applicable gate. Leave a reviewable
> PR and a handoff distinguishing passes, failures, and work not run. Do not
> self-merge, weaken gates, or represent simulated discovery as live evidence.

Keep the integration branch reviewable with a per-milestone checklist in the
PR. This is not authorization to merge it or start M4 or later. Elapsed time is
not an acceptance criterion.

## Tonight's boundary and inputs

- **Stop line: M3.** M4–M7 is a separate later change, started from a fresh
  checkout of main after the M3 PR is reviewed. Their rows below are reference
  only tonight.
- **Docker:** the daemon may not be running in a cloud sandbox. Start `dockerd`
  before `docker compose up --wait`. If it cannot start, record the M1
  integration evidence as not run; do not substitute an in-memory fake.
- **Recorded GitHub Search bytes:** `tests/fixtures/github_search/2026-12-03/`
  holds real responses captured by `scripts/capture_github_search.py`:
  `index.json` (request, status, allow-listed headers, body SHA-256) and exact
  bodies. Use them for M2 parsing, pagination, coverage and the frozen
  plain-search baseline. Do not edit them or re-run the capture from tests.
- **Splits:** `dev` entries may guide implementation. `held_out` entries are for
  the final comparison only; never tune ranking, prompts or thresholds on them.
- **Labels:** `label_sheet.csv` lists the 300 recorded candidates with empty
  label columns and must stay empty. Human labels go in a new versioned file
  under `tests/golden/` with labeler and date. None exist yet, so the quality
  gate stays red.
- **Still synthetic, and must be labeled so:** 429/503 and `Retry-After`,
  `incomplete_results: true`, 304 and conditional requests (the recorded Search
  responses carried no `ETag`), and all repository content such as READMEs and
  per-repository metadata. Tests on these prove handling of a shape we wrote,
  not of GitHub's behavior.
- **Models:** build the `ModelClient` interface, a fake and budget enforcement.
  Write no vendor adapter tonight; one cannot be proven without a paid call.

## Owner decisions before M4–M7

- Tracing: Langfuse Cloud conflicts with the no-hosted-service rule. Default
  until decided: local OpenTelemetry output, with Langfuse as an optional OTLP
  destination later.
- Which single model provider gets the first real adapter and smoke test.
- Sheets and Notion: interfaces only, or one real adapter with a test account.
- Whether the `embeddings` table and SimHash stay in v1; no M0–M7 step reads them.

## Work queue and proof

| Gate | Implementation | Required evidence before moving on |
|---|---|---|
| Baseline | Follow the fresh-checkout README. Re-run into a second directory. | Compare manifests and CSV bytes. Resolve every pointer against the hash-addressed input. |
| M0: trustworthy build and eval | Secret scanning, action/image/dependency pins, dated advisories and license audit. Add versioned labels and held-out queries with a frozen plain GitHub Search baseline. | Reject deliberately bad policy fixtures. No live calls in tests. Report label provenance, review status, missing labels and denominator. Do not invent 50 human labels; request review if unavailable. |
| M1: persistence | Introduce migrations, immutable observations and a blob-store interface. Use only disposable Postgres/Valkey. | Migration up/down on empty local DB; duplicate bytes share a blob; two retrievals retain separate observations; replay after interruption is idempotent. |
| M2: GitHub and HTTP | GitHub Search candidate discovery, paginated results, query coverage and API quotas. API first; static HTTP only when permitted. Add robots and egress policy before enabling arbitrary destinations. | Test partial/truncated search, missing fields, conditional GET and 304 linked to prior bytes, 429/503 and Retry-After, shared host quota, redirect revalidation, private destinations, time/decoded-size caps. Record refusals; never bypass blocks. |
| M3: scoring and claims | Structured signals first; model adapter on shortlist only; per-run budget reserved before calls. Claims have immutable evidence IDs and supported/unsupported/insufficient verdicts. | Fake models only; quote matching is necessary, not sufficient. Reject a real quote used to support a different claim. Reject stale or missing evidence, injected instructions and overspend. |
| M4: durable jobs | Job/batch Temporal workflows, deterministic code, bounded history, separate DB roles, approval/cancel signals. | Disposable integration tests demonstrate retries, worker restart, cancellation and no duplicate output. A mock alone is not restart evidence. |
| M5–M7: release candidate | Local trace and reproducibility manifest; safe CSV; approval-gated adapter interfaces for external exports; CI/injection/license/audit gates. | Reproduce ranking from recorded inputs, verify no secrets in logs; no external write without approval bound to the exact payload. Test expired/replayed approvals and CSV formula handling. No real external writes in acceptance. |
| M8: deferred | Benchmark existing engines or DataTrove archive readers only if v1 misses a measured need. | Separate proposal with a workload, budget and acceptance threshold. No browser, distributed frontier or archive ingestion as an overnight shortcut. |

## Discovery quality, not just scoring agreement

Use held-out queries and a labeled candidate pool built independently of the
ranker. Freeze the raw search order. Compare both systems on the same corpus
and budget. Report precision@10, recall within the labeled pool (not “web
recall”), unsupported claims / judged claims, cost and elapsed time per accepted
result. Report zero denominators as N/A. Split results by language, stars and
license to surface what hard filters would miss. Record search truncation using
the [GitHub Search API contract](https://docs.github.com/en/rest/search/search).
The three synthetic fixture rows are smoke data, not a discovery-quality eval.

## Stop conditions and morning handoff

Stop on a required secret, paid call, hosted DB, unclear permission, failed
security gate, or a repeated non-deterministic failure. If human labels are
missing, block the quality claim, not unrelated offline implementation; keep
the release gate red. Preserve work and report what would unblock it.
Do not “fix” a failing test by changing ground truth or lowering a threshold.
Record: branch/commit, last fully proven milestone, exact reproduction,
test counts, commands not run and why, quality metrics with denominators,
security/operational gaps, next smallest task, and merge/deployment status.
