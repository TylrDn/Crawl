-- An outbound action is a request to send one exact payload somewhere. It runs
-- only against an unexpired, unused approval for the same payload hash.
CREATE TABLE outbound_actions (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    run_id uuid NOT NULL REFERENCES runs (id),
    kind text NOT NULL,
    destination text NOT NULL,
    payload_sha256 text NOT NULL REFERENCES blobs (sha256),
    created_at timestamptz NOT NULL,
    executed_at timestamptz,
    rejected_at timestamptz,
    receipt text,
    UNIQUE (run_id, kind, destination, payload_sha256),
    CHECK (executed_at IS NULL OR rejected_at IS NULL)
);

CREATE TABLE approvals (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    action_id bigint NOT NULL REFERENCES outbound_actions (id),
    payload_sha256 text NOT NULL,
    approver text NOT NULL CHECK (approver <> ''),
    approved_at timestamptz NOT NULL,
    expires_at timestamptz NOT NULL,
    used_at timestamptz
);

CREATE TABLE audit_log (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    at timestamptz NOT NULL,
    actor text NOT NULL,
    event text NOT NULL,
    action_id bigint REFERENCES outbound_actions (id),
    detail jsonb NOT NULL DEFAULT '{}'
);
CREATE TRIGGER audit_log_immutable BEFORE UPDATE OR DELETE ON audit_log
    FOR EACH ROW EXECUTE FUNCTION forbid_change();

GRANT SELECT, INSERT ON outbound_actions, approvals, audit_log TO crawl_app;
-- Workers may only mark progress; they cannot alter what was approved or by whom.
GRANT UPDATE (executed_at, rejected_at, receipt) ON outbound_actions TO crawl_app;
GRANT UPDATE (used_at) ON approvals TO crawl_app;
