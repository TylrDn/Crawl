-- A run started by a workflow is created once, however often the step is retried.
ALTER TABLE runs ADD COLUMN workflow_id text UNIQUE;

-- Workers connect as a member of crawl_app: they record data but cannot change
-- or drop the schema, and cannot rewrite history. Migrations run as the owner.
DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'crawl_app') THEN
        CREATE ROLE crawl_app NOLOGIN;
    END IF;
END $$;

GRANT USAGE ON SCHEMA public TO crawl_app;
GRANT SELECT, INSERT ON
    runs, run_manifest, sources, blobs, evidence, repos, claims, claim_evidence, scores, embeddings
    TO crawl_app;
