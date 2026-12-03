# CLAUDE.md: rules for the autonomous build runner

Read SPEC.md first. Work milestone by milestone, in order.

## Commands
- Install: `uv sync`
- Test: `uv run pytest -q`
- Lint: `uv run ruff check . && uv run ruff format --check .`
- Infra: `docker compose up -d`

## Rules
- Work on a branch named `build/<milestone>`; never commit to main. Commit after each milestone with its tests green.
- Write tests first. No live network in tests: use recorded fixtures and fakes.
- Never commit secrets. Only `.env.template` is tracked. Run a secret scan before each commit.
- LLM and network calls only inside Temporal activities or tools, never in workflow code.
- Every LLM call goes through the LiteLLM gateway with a per-run budget.
- Do not add AGPL code dependencies. Prefer MIT/Apache-2.0/BSD.
- Respect robots.txt and per-host rate limits in all fetch code.
- Do not implement outbound email or CRM writes without the approval gate (M6).
- If a requirement is ambiguous, choose the simplest option, document it in docs/DECISIONS.md, and continue.
- If a milestone is blocked, stop, write the blocker in docs/BLOCKERS.md, and do not skip ahead.

## Definition of done (per milestone)
Acceptance tests in SPEC.md pass, lint passes, README quickstart still works.
