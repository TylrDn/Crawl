# Crawl

Agentic pipeline for discovering and ranking open-source repos (and later, sales prospects) using a deterministic crawl layer plus a small agent team.

## Architecture

Lead agent -> discovery workers -> evaluator -> verifier -> ranked export

- Fetch layer (deterministic): GitHub API/MCP + Crawl4AI, per-host rate limits, dedup, cache
- Agents: lead (query expansion), workers (search), evaluator (scoring), verifier (claim checks)
- Storage: SQLite + raw page cache
- Output: ranked table (Google Sheets / Notion)

## Dependencies

- [MiroFlow](https://github.com/MiroMindAI/MiroFlow) (agent framework, Apache-2.0)
- [Crawl4AI](https://github.com/unclecode/crawl4ai) (crawling)
- [GitHub MCP server](https://github.com/github/github-mcp-server)

## Scoring rubric (draft)

License, maintenance (commit in last 90 days), adoption, docs/tests, stack fit.

## Status

Planning. Next: scaffold src/, config/, and a first discovery run.

## Rules

Respect robots.txt and site terms, rate-limit per host, keep personal data minimal.
