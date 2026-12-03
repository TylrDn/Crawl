-- One row per billed model call, so cost per run survives worker restarts.
CREATE TABLE model_usage (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    run_id uuid NOT NULL REFERENCES runs (id),
    tier text NOT NULL,
    model text NOT NULL,
    input_tokens integer NOT NULL,
    output_tokens integer NOT NULL,
    cost_usd double precision NOT NULL CHECK (cost_usd >= 0),
    recorded_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX model_usage_run_id ON model_usage (run_id);
GRANT SELECT, INSERT ON model_usage TO crawl_app;
