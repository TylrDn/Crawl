# Golden labels

No labels exist yet. The quality gate is red until a person adds them.

1. Copy the candidates from
   `tests/fixtures/github_search/<date>/label_sheet.csv` (leave that file empty).
2. Create `labels-v1.csv` here with exactly these columns:
   `split,query,repository,relevant,labeler,labeled_on,notes`.
   `relevant` is `1` or `0` for "would I want this repository for this query".
   `labeler` is the person who judged it; `labeled_on` is an ISO date.
3. Judge from the repository itself, not from any ranker's output. Do not let a
   model fill this file in.
4. Run:

   ```sh
   uv run --frozen python -m crawl.evals \
     --capture tests/fixtures/github_search/2026-12-03 --as-of 2026-12-03 \
     --labels tests/golden/labels-v1.csv --release
   ```

The gate turns green only when the top 10 of every held-out query is fully
judged. Precision@10 is reported only for fully judged top 10s; recall is
within the labeled pool, never "web recall". The 50 rubric-scored repositories
in `SPEC.md` M0 are a second, still-missing label set for scoring agreement.
