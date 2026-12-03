# Overnight implementation contract

## Launch

After reviewing and merging the foundation PR, start Claude Code in a **fresh
checkout of main**, in a sandbox without production keys. Give it this prompt:

> Read CLAUDE.md and docs/OVERNIGHT.md. Implement the outstanding v1 gates in
> dependency order on one new integration branch from main, one milestone
> checkpoint per commit, one implementation PR. Start by reproducing the README demo.
> Use fake providers and recorded/synthetic source responses; spend nothing,
> send nothing, and deploy nothing. Run every applicable gate. Leave a reviewable
> PR and a handoff distinguishing passes, failures, and work not run. Do not
> self-merge, weaken gates, or represent simulated discovery as live evidence.

Keep the integration branch reviewable with a per-milestone checklist in the
PR. This is not authorization to merge it or start M8. Elapsed time is not an
acceptance criterion.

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
