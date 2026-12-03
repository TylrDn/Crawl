"""Approval gate for outbound writes.

Nothing leaves the system unless a named person approved the exact payload
(by SHA-256) and that approval is unexpired and unused. Execution is at most
once: the approval is consumed before the write, so a failed write needs a
new decision rather than a silent retry. Every step is written to an
append-only audit log. Who may approve is not authenticated here.
"""

import json
import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Protocol

from crawl.store import Store

FILE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*\.csv")


class ApprovalError(Exception):
    """The outbound action may not proceed. The message is safe to show."""


class Exporter(Protocol):
    """An outbound destination. Sheets and Notion would implement this; neither exists yet."""

    kind: str

    def write(self, payload: bytes, destination: str) -> str:
        """Send the payload and return a short receipt."""


class CsvFileExporter:
    """Writes a CSV into one local directory. Never overwrites and never leaves it."""

    kind = "csv"

    def __init__(self, directory: Path) -> None:
        self.directory = Path(directory)

    def write(self, payload: bytes, destination: str) -> str:
        if not FILE_NAME.fullmatch(destination):
            raise ValueError("destination must be a plain .csv file name")
        self.directory.mkdir(parents=True, exist_ok=True)
        path = self.directory / destination
        with path.open("xb") as handle:  # exclusive: an existing file is never replaced
            handle.write(payload)
        return f"wrote {len(payload)} bytes to {path.name}"


@dataclass(frozen=True)
class Action:
    id: int
    payload_sha256: str


def _audit(store: Store, at: datetime, actor: str, event: str, action_id: int, **detail) -> None:
    store.conn.run(
        "INSERT INTO audit_log (at, actor, event, action_id, detail) "
        "VALUES (:t, :a, :e, :i, CAST(:d AS jsonb))",
        t=at,
        a=actor,
        e=event,
        i=action_id,
        d=json.dumps(detail),
    )


def _load(store: Store, action_id: int) -> tuple:
    rows = store.conn.run(
        "SELECT kind, destination, payload_sha256, executed_at, rejected_at "
        "FROM outbound_actions WHERE id = :i",
        i=action_id,
    )
    if not rows:
        raise ApprovalError(f"no outbound action {action_id}")
    kind, destination, digest, executed_at, rejected_at = rows[0]
    if executed_at is not None:
        raise ApprovalError("this action was already executed")
    if rejected_at is not None:
        raise ApprovalError("this action was rejected")
    return kind, destination, digest


def request_export(
    store: Store, run_id: str, kind: str, destination: str, payload: bytes, *, now: datetime
) -> Action:
    """Queue a pending outbound action for this exact payload. Repeating it is a no-op."""
    digest = store.blobs.put(payload)
    run = store.conn.run
    run(
        "INSERT INTO blobs (sha256, size_bytes) VALUES (:d, :n) ON CONFLICT DO NOTHING",
        d=digest,
        n=len(payload),
    )
    created = run(
        "INSERT INTO outbound_actions (run_id, kind, destination, payload_sha256, created_at) "
        "VALUES (:r, :k, :dest, :d, :t) ON CONFLICT DO NOTHING RETURNING id",
        r=run_id,
        k=kind,
        dest=destination,
        d=digest,
        t=now,
    )
    if created:
        action_id = created[0][0]
        _audit(store, now, "system", "export_requested", action_id, payload_sha256=digest)
    else:
        action_id = run(
            "SELECT id FROM outbound_actions WHERE run_id = :r AND kind = :k "
            "AND destination = :dest AND payload_sha256 = :d",
            r=run_id,
            k=kind,
            dest=destination,
            d=digest,
        )[0][0]
    return Action(action_id, digest)


def approve(
    store: Store,
    action_id: int,
    payload_sha256: str,
    approver: str,
    *,
    now: datetime,
    ttl: timedelta,
) -> int:
    """Record that `approver` approved exactly this payload, valid until now + ttl."""
    _kind, _destination, digest = _load(store, action_id)
    if payload_sha256 != digest:
        _audit(store, now, approver, "approval_refused", action_id, offered_sha256=payload_sha256)
        raise ApprovalError("the approved payload does not match the pending one")
    approval_id = store.conn.run(
        "INSERT INTO approvals (action_id, payload_sha256, approver, approved_at, expires_at) "
        "VALUES (:i, :d, :a, :t, :x) RETURNING id",
        i=action_id,
        d=digest,
        a=approver,
        t=now,
        x=now + ttl,
    )[0][0]
    expires = (now + ttl).isoformat()
    _audit(
        store,
        now,
        approver,
        "export_approved",
        action_id,
        payload_sha256=digest,
        expires_at=expires,
    )
    return approval_id


def reject(store: Store, action_id: int, approver: str, reason: str, *, now: datetime) -> None:
    _load(store, action_id)
    store.conn.run("UPDATE outbound_actions SET rejected_at = :t WHERE id = :i", t=now, i=action_id)
    _audit(store, now, approver, "export_rejected", action_id, reason=reason[:300])


def execute(store: Store, action_id: int, exporter: Exporter, *, now: datetime) -> str:
    """Send the approved payload once. Raises ApprovalError when it may not be sent."""
    kind, destination, digest = _load(store, action_id)
    if exporter.kind != kind:
        raise ApprovalError(f"exporter kind {exporter.kind!r} does not match action kind {kind!r}")
    payload = store.blobs.get(digest)  # re-read and re-hashed; raises if it changed
    run = store.conn.run
    run("BEGIN")
    try:
        used = run(
            "UPDATE approvals SET used_at = :t WHERE id = (SELECT id FROM approvals "
            "WHERE action_id = :i AND payload_sha256 = :d AND used_at IS NULL "
            "AND expires_at > :t ORDER BY id LIMIT 1 FOR UPDATE) RETURNING id, approver",
            t=now,
            i=action_id,
            d=digest,
        )
        if used:
            run("UPDATE outbound_actions SET executed_at = :t WHERE id = :i", t=now, i=action_id)
    except BaseException:
        run("ROLLBACK")
        raise
    run("COMMIT")
    if not used:
        _audit(store, now, "system", "export_refused", action_id, reason="no valid approval")
        raise ApprovalError("no valid approval for this payload")
    approval_id, approver = used[0]
    try:
        receipt = exporter.write(payload, destination)
    except BaseException as exc:
        _audit(store, now, "system", "export_failed", action_id, error=type(exc).__name__)
        raise
    run("UPDATE outbound_actions SET receipt = :r WHERE id = :i", r=receipt[:300], i=action_id)
    _audit(
        store, now, "system", "export_executed", action_id,
        approval_id=approval_id, approved_by=approver, payload_sha256=digest,
    )  # fmt: skip
    return receipt
