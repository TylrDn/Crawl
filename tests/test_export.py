import csv
import hashlib
import io
from datetime import UTC, datetime, timedelta

import pytest
from fakes import FakeModel, describing_model

from crawl.approval import (
    ApprovalError,
    CsvFileExporter,
    approve,
    execute,
    reject,
    request_export,
)
from crawl.discover import Found
from crawl.evaluate import evaluate, persist
from crawl.export import FIELDS, ranking_csv, safe_cell
from crawl.model import Budget, Router

T0 = datetime(2026, 12, 3, 12, 0, tzinfo=UTC)
TTL = timedelta(hours=1)
PAYLOAD = b"rank,repository\n1,o/a\n"
SHA = hashlib.sha256(PAYLOAD).hexdigest()


class Recorder:
    """An exporter that only remembers what it was asked to write."""

    kind = "csv"

    def __init__(self):
        self.writes = []

    def write(self, payload, destination):
        self.writes.append((payload, destination))
        return f"wrote {len(payload)} bytes"


@pytest.fixture
def run_id(store):
    return store.create_run("goal", "a" * 64)


@pytest.fixture
def action(store, run_id):
    return request_export(store, run_id, "csv", "out.csv", PAYLOAD, now=T0)


def events(store):
    return [r[0] for r in store.conn.run("SELECT event FROM audit_log ORDER BY id")]


# --- CSV safety -------------------------------------------------------------


@pytest.mark.parametrize(
    "raw,expected",
    [
        ('=HYPERLINK("http://evil")', '\'=HYPERLINK("http://evil")'),
        ("+1+1", "'+1+1"),
        ("-2+3", "'-2+3"),
        ("@SUM(A1)", "'@SUM(A1)"),
        ("\t=1", "'\t=1"),
        ("\r=1", "'\r=1"),
        ("  =1", "'  =1"),  # leading spaces do not hide a formula
        ("plain text", "plain text"),
        ("o/repo-name", "o/repo-name"),
        ("", ""),
    ],
)
def test_text_that_a_spreadsheet_would_run_is_neutralized(raw, expected):
    assert safe_cell(raw) == expected


def test_numbers_and_missing_values_are_written_plainly():
    assert (safe_cell(0.5), safe_cell(-1), safe_cell(None), safe_cell(3)) == ("0.5", "-1", "", "3")


def hostile_page():
    import json

    def repo(name, text):
        return {
            "full_name": name,
            "description": text,
            "license": {"spdx_id": "MIT", "name": "MIT License"},
            "pushed_at": "2026-11-30T00:00:00Z",
            "stargazers_count": 500,
            "archived": False,
        }

    items = [
        repo("o/formula", '=HYPERLINK("http://evil.example","click") is a crawler agent'),
        repo("o/plain", "A plain crawler agent for research."),
    ]
    return json.dumps({"total_count": 2, "incomplete_results": False, "items": items}).encode()


def test_ranking_csv_is_deterministic_and_neutralizes_model_and_page_text(store, run_id):
    evidence_id = store.record(
        run_id,
        "https://api.github.com/search/repositories?q=x",
        "search:x:30:p1:a0",
        fetched_at=T0,
        status=200,
        headers={},
        body=hostile_page(),
        origin="synthetic",
    )
    found = [
        Found("o/formula", "x", 1, evidence_id, "/items/0"),
        Found("o/plain", "x", 2, evidence_id, "/items/1"),
    ]
    router = Router(
        small=FakeModel(lambda p: {}),
        strong=FakeModel(describing_model, name="fake-strong"),
        budget=Budget(100.0),
        sleep=lambda s: None,
    )
    persist(store, run_id, evaluate(found, store, router, goal="crawler agent", as_of=T0))
    first = ranking_csv(store, run_id)
    assert first == ranking_csv(store, run_id)
    rows = list(csv.DictReader(io.StringIO(first.decode())))
    assert tuple(rows[0]) == FIELDS and [r["rank"] for r in rows] == ["1", "2"]
    assert {r["repository"] for r in rows} == {"o/formula", "o/plain"}
    assert {r["origin"] for r in rows} == {"synthetic"}
    hostile = next(r for r in rows if r["repository"] == "o/formula")
    assert hostile["top_supported_claim"].startswith("'=HYPERLINK")
    assert hostile["evidence_id"] == str(evidence_id) and hostile["item_pointer"] == "/items/0"
    for row in rows:
        for value in row.values():
            assert not value.lstrip().startswith(("=", "+", "@"))


# --- approval gate ----------------------------------------------------------


def test_nothing_is_written_without_an_approval(store, action):
    exporter = Recorder()
    with pytest.raises(ApprovalError, match="no valid approval"):
        execute(store, action.id, exporter, now=T0)
    assert exporter.writes == [] and events(store) == ["export_requested", "export_refused"]


def test_an_approved_payload_is_written_exactly_as_approved(store, action):
    exporter = Recorder()
    approve(store, action.id, SHA, "taylor", now=T0, ttl=TTL)
    assert (
        execute(store, action.id, exporter, now=T0 + timedelta(minutes=5))
        == f"wrote {len(PAYLOAD)} bytes"
    )
    assert exporter.writes == [(PAYLOAD, "out.csv")]
    assert events(store) == ["export_requested", "export_approved", "export_executed"]


def test_an_approval_for_a_different_payload_is_refused(store, action):
    other = hashlib.sha256(b"something else").hexdigest()
    with pytest.raises(ApprovalError, match="does not match"):
        approve(store, action.id, other, "taylor", now=T0, ttl=TTL)
    with pytest.raises(ApprovalError):
        execute(store, action.id, Recorder(), now=T0)
    assert "approval_refused" in events(store)


def test_an_expired_approval_is_refused_and_a_fresh_one_works(store, action):
    exporter = Recorder()
    approve(store, action.id, SHA, "taylor", now=T0, ttl=TTL)
    with pytest.raises(ApprovalError, match="no valid approval"):
        execute(store, action.id, exporter, now=T0 + timedelta(hours=2))
    assert exporter.writes == []
    approve(store, action.id, SHA, "taylor", now=T0 + timedelta(hours=2), ttl=TTL)
    execute(store, action.id, exporter, now=T0 + timedelta(hours=2, minutes=1))
    assert len(exporter.writes) == 1


def test_an_approval_cannot_be_replayed(store, action):
    exporter = Recorder()
    approve(store, action.id, SHA, "taylor", now=T0, ttl=TTL)
    execute(store, action.id, exporter, now=T0)
    with pytest.raises(ApprovalError, match="already executed"):
        execute(store, action.id, exporter, now=T0)
    with pytest.raises(ApprovalError, match="already executed"):
        approve(store, action.id, SHA, "taylor", now=T0, ttl=TTL)
    assert len(exporter.writes) == 1


def test_a_rejected_export_can_never_run(store, action):
    reject(store, action.id, "taylor", "wrong audience", now=T0)
    with pytest.raises(ApprovalError, match="rejected"):
        approve(store, action.id, SHA, "taylor", now=T0, ttl=TTL)
    with pytest.raises(ApprovalError, match="rejected"):
        execute(store, action.id, Recorder(), now=T0)


def test_a_stored_payload_that_no_longer_matches_its_hash_is_not_sent(store, action):
    approve(store, action.id, SHA, "taylor", now=T0, ttl=TTL)
    next(p for p in store.blobs.root.rglob(SHA)).write_bytes(b"tampered after approval")
    exporter = Recorder()
    with pytest.raises(Exception, match=SHA):
        execute(store, action.id, exporter, now=T0)
    assert exporter.writes == []


def test_a_failed_write_consumes_the_approval_and_is_logged(store, action):
    class Broken:
        kind = "csv"

        def write(self, payload, destination):
            raise OSError("disk full")

    approve(store, action.id, SHA, "taylor", now=T0, ttl=TTL)
    with pytest.raises(OSError):
        execute(store, action.id, Broken(), now=T0)
    assert events(store)[-1] == "export_failed"
    with pytest.raises(ApprovalError):  # at most once: a retry needs a new decision
        execute(store, action.id, Recorder(), now=T0)


def test_requesting_the_same_export_again_returns_the_same_action(store, run_id, action):
    again = request_export(store, run_id, "csv", "out.csv", PAYLOAD, now=T0)
    assert again == action and events(store) == ["export_requested"]
    changed = request_export(store, run_id, "csv", "out.csv", PAYLOAD + b"2,o/b\n", now=T0)
    assert changed.id != action.id and changed.payload_sha256 != action.payload_sha256


def test_the_exporter_kind_must_match_the_action(store, action):
    class Sheets(Recorder):
        kind = "sheets"

    approve(store, action.id, SHA, "taylor", now=T0, ttl=TTL)
    sheets = Sheets()
    with pytest.raises(ApprovalError, match="kind"):
        execute(store, action.id, sheets, now=T0)
    assert sheets.writes == []


def test_the_audit_log_names_who_decided_and_cannot_be_rewritten(store, action):
    approve(store, action.id, SHA, "taylor", now=T0, ttl=TTL)
    rows = store.conn.run("SELECT event, actor, detail FROM audit_log ORDER BY id")
    assert rows[1][:2] == ["export_approved", "taylor"]
    assert rows[1][2]["payload_sha256"] == SHA
    for sql in ("UPDATE audit_log SET actor = 'someone else'", "DELETE FROM audit_log"):
        with pytest.raises(Exception, match="immutable"):
            store.conn.run(sql)


def test_the_gate_works_for_the_restricted_application_role(store, run_id):
    store.conn.run("SET ROLE crawl_app")
    try:
        action = request_export(store, run_id, "csv", "out.csv", PAYLOAD, now=T0)
        approve(store, action.id, SHA, "taylor", now=T0, ttl=TTL)
        exporter = Recorder()
        execute(store, action.id, exporter, now=T0)
        assert len(exporter.writes) == 1
        with pytest.raises(Exception, match="permission denied"):
            store.conn.run("UPDATE approvals SET approver = 'forged'")
        with pytest.raises(Exception, match="permission denied"):
            store.conn.run("UPDATE outbound_actions SET payload_sha256 = :h", h="b" * 64)
    finally:
        store.conn.run("ROLLBACK")
        store.conn.run("RESET ROLE")


# --- local CSV exporter -----------------------------------------------------------


def test_csv_exporter_writes_once_inside_its_directory(tmp_path):
    exporter = CsvFileExporter(tmp_path / "exports")
    receipt = exporter.write(PAYLOAD, "run-1.csv")
    assert (tmp_path / "exports/run-1.csv").read_bytes() == PAYLOAD and "run-1.csv" in receipt
    with pytest.raises(FileExistsError):
        exporter.write(b"other", "run-1.csv")
    for bad in ("../escape.csv", "/etc/passwd", "sub/dir.csv", "", ".hidden", "name.txt"):
        with pytest.raises(ValueError):
            exporter.write(PAYLOAD, bad)
    assert sorted(p.name for p in (tmp_path / "exports").iterdir()) == ["run-1.csv"]


def test_a_retry_after_a_crashed_write_does_not_send_again_and_says_it_is_unconfirmed(
    store, action, pg
):
    from crawl.activities import Activities, Deps

    class Dies:
        kind = "csv"

        def write(self, payload, destination):
            raise ConnectionError("worker died mid-write")

    approve(store, action.id, SHA, "taylor", now=T0, ttl=TTL)
    with pytest.raises(ConnectionError):
        execute(store, action.id, Dies(), now=T0)

    class KeepOpen:  # the activity closes its connection; the test still needs this one
        def __getattr__(self, name):
            return (lambda: None) if name == "close" else getattr(pg, name)

    recorder = Recorder()
    deps = Deps(
        connect=KeepOpen,
        blobs=store.blobs,
        github=None,
        router=None,
        exporters={"csv": recorder},
        now=lambda: T0,
    )
    result = Activities(deps).execute_export(action.id)
    assert result == {"ok": True, "confirmed": False, "receipt": None}
    assert recorder.writes == []
