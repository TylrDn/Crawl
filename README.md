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

| Works now | Still to build and prove |
|---|---|
| Offline CLI, deterministic ranking, local evidence bundle, fixture tests | Live GitHub discovery, retrieval evaluation, static HTTP, real observations |
| Frozen Python environment, CI checks, digest-pinned optional local service definitions | Database migrations, shared quotas, workflows, model verification, approvals |
| Synthetic regression cases | Independently labeled held-out queries and candidate pools; no quality or scale claim yet |

## Overnight development

Read [CLAUDE.md](CLAUDE.md) first, then [the overnight runbook](docs/OVERNIGHT.md).
The [spec](SPEC.md) defines M0–M8, the [architecture](docs/ARCHITECTURE.md)
defines boundaries, and the [security policy](docs/SECURITY.md) defines
release gates. Optional Compose services are for disposable local integrations
only, not required for the CLI. See [the license](LICENSE) and [NOTICE](NOTICE).
