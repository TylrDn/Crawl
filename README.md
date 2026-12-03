# Crawl

Find useful open-source repositories and show the evidence behind each result.
The first executable slice ranks a **local, synthetic GitHub Search response**.
It performs no live discovery, model calls, browser automation, or external writes.
It is a reference implementation for the evidence contract, not a production crawler.

## Run from a fresh checkout

Use Python 3.12+ and uv 0.13.4. No tokens, Docker, or `.env` needed.

```sh
uv sync --locked
uv run --frozen crawl --input tests/fixtures/search.json --out data/demo --terms crawler evidence
uv run --frozen pytest -q
uv run --frozen ruff check .
uv run --frozen ruff format --check .
uv run --frozen python scripts/check_policy.py
```

Inspect `data/demo/results.csv`, `manifest.json`, and the exact input bytes in
`blobs/<sha256>.json` under the same directory. The CSV points into those bytes
using JSON Pointers. The score counts distinct query terms found in the candidate's
name or description; ties sort by repository name. This is a baseline ranking,
not a verified relevance judgment. A rerun needs a new output directory.
The demo is deliberately labeled offline, even if you supply different input.

`tests/fixtures/github_search/2026-12-03/` holds real GitHub Search responses
recorded once for tests, plus an unlabeled candidate sheet. Nothing reads GitHub
at run time, and no relevance labels exist yet.

## What exists and what does not

Everything below is proven only on recorded or synthetic inputs. Nothing has
called GitHub, a website or a model provider at run time, and no relevance
labels exist, so there is no quality claim.

| Works now (tested) | Not built or not proven |
|---|---|
| Offline CLI, deterministic ranking, local evidence bundle | A command or configured worker that runs a job for real; live GitHub or web access |
| Advisory, license, NOTICE, pin, cooldown and secret-scan gates in CI | Human relevance labels; the 50 rubric-scored repositories in the spec |
| Postgres migrations (up and down), immutable evidence, content-addressed blobs, a restricted worker role | A production Temporal deployment; tests use the single-process development server |
| Egress (SSRF) policy, polite static fetcher, robots.txt, shared Valkey quota | HTML extraction, GraphQL batching, any fetch over a real socket |
| GitHub Search client with coverage reporting, replayed from recorded responses | A vendor model adapter; any real model call |
| Structured scoring, budgeted model routing, two-tier claim verification, injection suite | Evidence that a real model judges fit or entailment well, or resists injection |
| Durable Temporal job: retry, worker restart, pause, kill switch, cancel, continue-as-new | Authentication of who may approve an export |
| Local tracing, per-run cost in Postgres, run manifest and ranking reproduction | Langfuse or any hosted trace destination |
| CSV export behind an approval bound to the exact payload, with an audit log | Google Sheets and Notion exporters (interface only) |

Integration tests need the disposable services:

```sh
export CRAWL_TEST_PASSWORD="$(openssl rand -hex 24)"
docker compose up --wait
CRAWL_REQUIRE_SERVICES=1 uv run --frozen pytest -q
uv run --frozen python scripts/audit.py
uv run --frozen python -m crawl.evals --capture tests/fixtures/github_search/2026-12-03 --as-of 2026-12-03
docker compose down -v
```

Without `CRAWL_TEST_PASSWORD` those tests skip; CI sets `CRAWL_REQUIRE_SERVICES=1`
so a missing service fails instead.

## Overnight development

Read [CLAUDE.md](CLAUDE.md) first, then [the overnight runbook](docs/OVERNIGHT.md).
The [spec](SPEC.md) defines M0–M8, the [architecture](docs/ARCHITECTURE.md)
defines boundaries, and the [security policy](docs/SECURITY.md) defines
release gates. Optional Compose services are for disposable local integrations
only, not required for the CLI. See [the license](LICENSE) and [NOTICE](NOTICE).
