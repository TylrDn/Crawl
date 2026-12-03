CREATE EXTENSION IF NOT EXISTS vector;

CREATE TABLE runs (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    goal text NOT NULL,
    config_sha256 text NOT NULL CHECK (config_sha256 ~ '^[0-9a-f]{64}$'),
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE run_manifest (
    run_id uuid PRIMARY KEY REFERENCES runs (id),
    manifest jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);

-- One row per distinct normalized URL. Similar text never merges sources.
CREATE TABLE sources (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    normalized_url text NOT NULL UNIQUE,
    first_seen_at timestamptz NOT NULL DEFAULT now()
);

-- Blob identity is the SHA-256 of the exact bytes held in the blob store.
CREATE TABLE blobs (
    sha256 text PRIMARY KEY CHECK (sha256 ~ '^[0-9a-f]{64}$'),
    size_bytes bigint NOT NULL CHECK (size_bytes >= 0),
    simhash bigint
);

-- An observation: one retrieval attempt. A 304 has its own time and headers
-- and points at the earlier observation whose bytes it confirms.
CREATE TABLE evidence (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    run_id uuid NOT NULL REFERENCES runs (id),
    source_id bigint NOT NULL REFERENCES sources (id),
    request_key text NOT NULL,
    fetched_at timestamptz NOT NULL,
    status integer,
    headers jsonb NOT NULL DEFAULT '{}',
    blob_sha256 text REFERENCES blobs (sha256),
    not_modified_of bigint REFERENCES evidence (id),
    refusal text,
    origin text NOT NULL CHECK (origin IN ('live', 'recorded', 'synthetic')),
    UNIQUE (run_id, request_key),
    CHECK (num_nonnulls(blob_sha256, not_modified_of, refusal) = 1)
);

CREATE FUNCTION forbid_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION '% rows are immutable', TG_TABLE_NAME;
END $$;

CREATE TRIGGER evidence_immutable BEFORE UPDATE OR DELETE ON evidence
    FOR EACH ROW EXECUTE FUNCTION forbid_change();

CREATE TABLE repos (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    full_name text NOT NULL,
    first_seen_at timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX repos_full_name_key ON repos (lower(full_name));

CREATE TABLE claims (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    run_id uuid NOT NULL REFERENCES runs (id),
    repo_id bigint NOT NULL REFERENCES repos (id),
    text text NOT NULL,
    verdict text NOT NULL CHECK (verdict IN ('supported', 'unsupported', 'insufficient')),
    reason text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE claim_evidence (
    claim_id bigint NOT NULL REFERENCES claims (id),
    evidence_id bigint NOT NULL REFERENCES evidence (id),
    quote text NOT NULL,
    PRIMARY KEY (claim_id, evidence_id, quote)
);

CREATE TRIGGER claims_immutable BEFORE UPDATE OR DELETE ON claims
    FOR EACH ROW EXECUTE FUNCTION forbid_change();
CREATE TRIGGER claim_evidence_immutable BEFORE UPDATE OR DELETE ON claim_evidence
    FOR EACH ROW EXECUTE FUNCTION forbid_change();

CREATE TABLE scores (
    run_id uuid NOT NULL REFERENCES runs (id),
    repo_id bigint NOT NULL REFERENCES repos (id),
    kind text NOT NULL,
    value double precision NOT NULL,
    detail jsonb NOT NULL DEFAULT '{}',
    PRIMARY KEY (run_id, repo_id, kind)
);

-- Declared by the spec; nothing in M0-M3 reads or writes it.
CREATE TABLE embeddings (
    evidence_id bigint NOT NULL REFERENCES evidence (id),
    model text NOT NULL,
    embedding vector NOT NULL,
    PRIMARY KEY (evidence_id, model)
);
