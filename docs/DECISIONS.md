# Decisions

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
