"""Immutable evidence observations over Postgres plus a content-addressed blob store."""

import json
from dataclasses import dataclass
from datetime import datetime

from crawl.blobs import BlobStore
from crawl.urls import normalize_url, simhash

ORIGINS = ("live", "recorded", "synthetic")
COLUMNS = (
    "id, run_id, source_id, request_key, fetched_at, status, headers, "
    "blob_sha256, not_modified_of, refusal, origin"
)


class EvidenceConflict(Exception):
    """A request key was replayed with a different outcome."""


@dataclass(frozen=True)
class Evidence:
    id: int
    run_id: str
    source_id: int
    request_key: str
    fetched_at: datetime
    status: int | None
    headers: dict
    blob_sha256: str | None
    not_modified_of: int | None
    refusal: str | None
    origin: str


def _signed(value: int) -> int:
    return value - 2**64 if value >= 2**63 else value


class Store:
    def __init__(self, conn, blobs: BlobStore) -> None:
        self.conn, self.blobs = conn, blobs

    def create_run(self, goal: str, config_sha256: str, workflow_id: str | None = None) -> str:
        """Create a run. With a workflow_id, a retry returns the run already created."""
        run = self.conn.run
        if workflow_id is None:
            sql = "INSERT INTO runs (goal, config_sha256) VALUES (:g, :c) RETURNING id"
            return str(run(sql, g=goal, c=config_sha256)[0][0])
        run(
            "INSERT INTO runs (goal, config_sha256, workflow_id) VALUES (:g, :c, :w) "
            "ON CONFLICT (workflow_id) DO NOTHING",
            g=goal,
            c=config_sha256,
            w=workflow_id,
        )
        return str(run("SELECT id FROM runs WHERE workflow_id = :w", w=workflow_id)[0][0])

    def upsert_repo(self, full_name: str) -> int:
        """Return the id for a repository, matching names case-insensitively."""
        self.conn.run(
            "INSERT INTO repos (full_name) VALUES (:n) ON CONFLICT DO NOTHING", n=full_name
        )
        sql = "SELECT id FROM repos WHERE lower(full_name) = lower(:n)"
        return self.conn.run(sql, n=full_name)[0][0]

    def evidence(self, evidence_id: int) -> Evidence:
        rows = self.conn.run(f"SELECT {COLUMNS} FROM evidence WHERE id = :i", i=evidence_id)
        if not rows:
            raise LookupError(f"no evidence {evidence_id}")
        row = list(rows[0])
        row[1] = str(row[1])
        return Evidence(*row)

    def body(self, evidence_id: int) -> bytes:
        """Exact bytes for an observation; a 304 resolves to the bytes it confirms."""
        row = self.evidence(evidence_id)
        if row.not_modified_of is not None:
            return self.body(row.not_modified_of)
        if row.blob_sha256 is None:
            raise LookupError(f"evidence {evidence_id} has no bytes: {row.refusal}")
        return self.blobs.get(row.blob_sha256)

    def record(
        self,
        run_id: str,
        url: str,
        request_key: str,
        *,
        fetched_at: datetime,
        status: int | None,
        headers: dict,
        origin: str,
        body: bytes | None = None,
        not_modified_of: int | None = None,
        refusal: str | None = None,
    ) -> int:
        """Record one retrieval. Replaying (run_id, request_key) returns the same row."""
        if origin not in ORIGINS:
            raise ValueError(f"origin must be one of {ORIGINS}")
        if sum(x is not None for x in (body, not_modified_of, refusal)) != 1:
            raise ValueError("give exactly one of body, not_modified_of or refusal")
        normalized = normalize_url(url)
        digest = self.blobs.put(body) if body is not None else None
        run = self.conn.run
        run("BEGIN")
        try:
            run(
                "INSERT INTO sources (normalized_url) VALUES (:u) ON CONFLICT DO NOTHING",
                u=normalized,
            )
            source = run("SELECT id FROM sources WHERE normalized_url = :u", u=normalized)[0][0]
            if not_modified_of is not None:
                prior = self.evidence(not_modified_of)
                if prior.source_id != source or prior.blob_sha256 is None:
                    raise ValueError("a 304 must confirm stored bytes for the same source")
            if digest is not None:
                text = body.decode("utf-8", errors="ignore")
                run(
                    "INSERT INTO blobs (sha256, size_bytes, simhash) VALUES (:d, :n, :s) "
                    "ON CONFLICT DO NOTHING",
                    d=digest,
                    n=len(body),
                    s=_signed(simhash(text)),
                )
            inserted = run(
                "INSERT INTO evidence (run_id, source_id, request_key, fetched_at, status, "
                "headers, blob_sha256, not_modified_of, refusal, origin) VALUES (:r, :s, :k, "
                ":t, :st, CAST(:h AS jsonb), :d, :nm, :rf, :o) "
                "ON CONFLICT (run_id, request_key) DO NOTHING RETURNING id",
                r=run_id,
                s=source,
                k=request_key,
                t=fetched_at,
                st=status,
                h=json.dumps(headers),
                d=digest,
                nm=not_modified_of,
                rf=refusal,
                o=origin,
            )
            if inserted:
                evidence_id = inserted[0][0]
            else:
                evidence_id = run(
                    "SELECT id FROM evidence WHERE run_id = :r AND request_key = :k",
                    r=run_id,
                    k=request_key,
                )[0][0]
                old = self.evidence(evidence_id)
                same = (old.source_id, old.blob_sha256, old.not_modified_of, old.refusal)
                if same != (source, digest, not_modified_of, refusal):
                    raise EvidenceConflict(f"{request_key} was already recorded differently")
        except BaseException:
            run("ROLLBACK")
            raise
        run("COMMIT")
        return evidence_id

    def near_duplicates(self, evidence_id: int, max_distance: int = 3) -> list[int]:
        """Other observations whose text SimHash is close. A hint only; nothing is merged."""
        return [
            row[0]
            for row in self.conn.run(
                "SELECT e.id FROM evidence e JOIN blobs b ON b.sha256 = e.blob_sha256, "
                "evidence me JOIN blobs mine ON mine.sha256 = me.blob_sha256 "
                "WHERE me.id = :i AND e.id <> me.id AND b.simhash <> 0 "
                "AND bit_count((b.simhash # mine.simhash)::bit(64)) <= :d ORDER BY e.id",
                i=evidence_id,
                d=max_distance,
            )
        ]
