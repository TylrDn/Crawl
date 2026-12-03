# CLAUDE.md: rules for the autonomous build runner

Read SPEC.md, docs/ARCHITECTURE.md and docs/SECURITY.md first. Work milestone by milestone, in order.

## Commands
- Install: `uv sync --frozen`
- Test: `uv run pytest -q`
- Lint: `uv run ruff check . && uv run ruff format --check .`
- Eval: `uv run python scripts/run_eval.py`
- Infra: `docker compose up -d`

## Rules
- Branch `build/<milestone>`; never commit to main. One commit per milestone with tests green.
- Tests first. No live network in tests; use fixtures and fakes.
- Never commit secrets; only `.env.template` is tracked. Run the secret scan before each commit.
- LLM/network calls only inside Temporal activities or tools, never in workflow code.
- Every LLM call goes through the in-house ModelClient with a per-run budget. Do not add LiteLLM or any multi-provider gateway package.
- Supply chain: add dependencies sparingly, commit the hash-pinned lockfile, pin Docker images by digest, never install versions newer than the cooldown window, and log every new dependency and its license in docs/DECISIONS.md.
- No AGPL/GPL code dependencies. Prefer MIT/Apache-2.0/BSD.
- All fetch code must honor robots.txt, per-host politeness, size/redirect caps and SSRF blocking.
- Agents that read page content have no write or send tools.
- No outbound email or CRM writes without the approval gate.
- Scope: v1 is GitHub + httpx only. Do not add Scrapy, Crawl4AI or a browser agent before M8.
- Do not let the golden-set eval regress; if it does, fix before continuing.
- Ambiguity: choose the simplest option, log it in docs/DECISIONS.md, continue. Blocked: write docs/BLOCKERS.md and stop; do not skip ahead.

## Definition of done (per milestone)
Acceptance tests in SPEC.md pass, lint clean, eval not regressed, audit clean, README quickstart works.
