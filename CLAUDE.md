# CLAUDE.md: rules for the autonomous build runner

Read SPEC.md, docs/ARCHITECTURE.md and docs/SECURITY.md first. Work milestone by milestone, in order.

## Commands
- Install: `uv sync`
- Test: `uv run pytest -q`
- Lint: `uv run ruff check . && uv run ruff format --check .`
- Eval: `uv run python scripts/run_eval.py`
- Infra: `docker compose up -d`

## Rules
- Branch `build/<milestone>`; never commit to main. One commit per milestone with tests green.
- Tests first. No live network in tests; use fixtures and fakes.
- Never commit secrets; only `.env.template` is tracked. Run the secret scan before each commit.
- LLM/network calls only inside Temporal activities or tools, never in workflow code.
- Every LLM call goes through LiteLLM with a per-run budget.
- No AGPL/GPL code dependencies. Prefer MIT/Apache-2.0/BSD. Pin versions.
- All fetch code must honor robots.txt, per-host politeness, size/redirect caps and SSRF blocking.
- Agents that read page content have no write or send tools.
- No outbound email or CRM writes without the approval gate.
- Do not let the golden-set eval regress; if it does, fix before continuing.
- Ambiguity: choose the simplest option, log it in docs/DECISIONS.md, continue. Blocked: write docs/BLOCKERS.md and stop; do not skip ahead.

## Definition of done (per milestone)
Acceptance tests in SPEC.md pass, lint clean, eval not regressed, README quickstart works.
