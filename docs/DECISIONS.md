# Decisions

- Orchestration: Temporal (durable execution, replay recovery) over Prefect.
- License: Apache-2.0 (patent grant; matches ecosystem).
- Storage: Postgres + pgvector first; Qdrant only if outgrown.
- Blob store: local disk v1; SeaweedFS v2. MinIO rejected: community edition archived Apr 25, 2026.
- Crawling: tiered (API -> static -> Scrapy -> Crawl4AI -> browser agent). Self-hosted Firecrawl excluded (AGPL).
- Verification: code checks first, LLM entailment second; evals before features.
- Observability: OTel + Langfuse; Cloud in v1, self-host in v2.
- Assumptions to revisit: v1 goal = repo discovery; budget about 50 USD/month; single Docker host.
