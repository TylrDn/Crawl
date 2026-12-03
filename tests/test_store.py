from datetime import UTC, datetime, timedelta

import pytest

from crawl.blobs import LocalDiskBlobStore
from crawl.db import migrate
from crawl.store import EvidenceConflict, Store

T0 = datetime(2026, 12, 3, 6, 0, tzinfo=UTC)
SHA = "a" * 64


@pytest.fixture
def store(pg, tmp_path):
    migrate(pg)
    return Store(pg, LocalDiskBlobStore(tmp_path / "blobs"))


@pytest.fixture
def run(store):
    return store.create_run("find crawlers", SHA)


def files(store):
    return [p for p in store.blobs.root.rglob("*") if p.is_file()]


def record(store, run, key, body=b"<html>same</html>", url="https://example.com/a", **kw):
    kw.setdefault("fetched_at", T0)
    kw.setdefault("origin", "synthetic")
    return store.record(run, url, key, status=200, headers={"etag": '"v1"'}, body=body, **kw)


def test_two_retrievals_of_identical_bytes_keep_separate_observations(store, run):
    first = record(store, run, "fetch-1")
    second = record(store, run, "fetch-2", fetched_at=T0 + timedelta(hours=1))
    assert first != second
    a, b = store.evidence(first), store.evidence(second)
    assert a.blob_sha256 == b.blob_sha256 and a.fetched_at != b.fetched_at
    assert len(files(store)) == 1
    assert store.conn.run("SELECT count(*) FROM blobs") == [[1]]
    assert store.body(first) == store.body(second) == b"<html>same</html>"


def test_replaying_the_same_request_key_is_idempotent(store, run):
    first = record(store, run, "fetch-1")
    assert record(store, run, "fetch-1") == first
    assert store.conn.run("SELECT count(*) FROM evidence") == [[1]]


def test_replay_after_an_interrupted_write_leaves_one_observation(store, run, monkeypatch):
    real = store.conn.run

    def crash_on_evidence(sql, **params):
        if "INSERT INTO evidence" in sql:
            raise ConnectionError("worker killed")
        return real(sql, **params)

    monkeypatch.setattr(store.conn, "run", crash_on_evidence)
    with pytest.raises(ConnectionError):
        record(store, run, "fetch-1")
    monkeypatch.undo()
    # The blob may already be on disk; the database must hold nothing partial.
    assert store.conn.run("SELECT count(*) FROM evidence") == [[0]]
    assert store.conn.run("SELECT count(*) FROM sources") == [[0]]
    evidence_id = record(store, run, "fetch-1")
    assert store.conn.run("SELECT count(*) FROM evidence") == [[1]]
    assert len(files(store)) == 1 and store.body(evidence_id) == b"<html>same</html>"


def test_same_key_with_different_bytes_is_a_conflict_not_an_overwrite(store, run):
    first = record(store, run, "fetch-1")
    with pytest.raises(EvidenceConflict):
        record(store, run, "fetch-1", body=b"changed")
    assert store.body(first) == b"<html>same</html>"


def test_equivalent_urls_share_one_source(store, run):
    a = record(store, run, "k1", url="HTTPS://Example.com:443/a#top")
    b = record(store, run, "k2", url="https://example.com/a")
    c = record(store, run, "k3", url="https://example.com/b")
    assert store.evidence(a).source_id == store.evidence(b).source_id
    assert store.evidence(a).source_id != store.evidence(c).source_id
    assert store.conn.run("SELECT count(*) FROM sources") == [[2]]


def test_evidence_rows_cannot_be_changed_or_deleted(store, run):
    record(store, run, "fetch-1")
    for sql in ("UPDATE evidence SET status = 500", "DELETE FROM evidence"):
        with pytest.raises(Exception, match="immutable"):
            store.conn.run(sql)


def test_not_modified_keeps_its_own_time_and_headers_and_resolves_prior_bytes(store, run):
    first = record(store, run, "fetch-1")
    later = store.record(
        run,
        "https://example.com/a",
        "fetch-2",
        fetched_at=T0 + timedelta(days=1),
        status=304,
        headers={"etag": '"v1"', "date": "tomorrow"},
        not_modified_of=first,
        origin="synthetic",
    )
    row = store.evidence(later)
    assert row.status == 304 and row.blob_sha256 is None and row.not_modified_of == first
    assert row.fetched_at == T0 + timedelta(days=1) and row.headers["date"] == "tomorrow"
    assert store.body(later) == b"<html>same</html>"


def test_not_modified_must_point_at_bytes_for_the_same_source(store, run):
    other = record(store, run, "k1", url="https://example.com/other")
    with pytest.raises(ValueError, match="same source"):
        store.record(
            run,
            "https://example.com/a",
            "k2",
            fetched_at=T0,
            status=304,
            headers={},
            not_modified_of=other,
            origin="synthetic",
        )


def test_refusals_are_recorded_without_bytes(store, run):
    refused = store.record(
        run,
        "https://example.com/private",
        "k1",
        fetched_at=T0,
        status=None,
        headers={},
        refusal="robots.txt disallows this path",
        origin="synthetic",
    )
    row = store.evidence(refused)
    assert row.refusal == "robots.txt disallows this path" and row.blob_sha256 is None
    with pytest.raises(LookupError):
        store.body(refused)


def test_an_observation_is_exactly_one_of_bytes_pointer_or_refusal(store, run):
    with pytest.raises(ValueError):
        store.record(
            run,
            "https://example.com/a",
            "k",
            fetched_at=T0,
            status=200,
            headers={},
            origin="synthetic",
        )
    with pytest.raises(ValueError):
        record(store, run, "k", refusal="also refused")


def test_origin_is_required_and_checked(store, run):
    with pytest.raises(ValueError, match="origin"):
        record(store, run, "k", origin="real")
    assert store.evidence(record(store, run, "k2", origin="recorded")).origin == "recorded"


def test_near_duplicates_are_flagged_but_sources_stay_separate(store, run):
    text = "a polite web crawler that stores evidence for every claim it makes " * 5
    a = record(store, run, "k1", body=text.encode(), url="https://example.com/a")
    b = record(
        store, run, "k2", body=text.replace("polite", "careful", 1).encode(), url="https://e.org/b"
    )
    c = record(store, run, "k3", body=b"unrelated pasta recipe " * 20, url="https://e.org/c")
    assert store.near_duplicates(a, max_distance=8) == [b]
    assert c not in store.near_duplicates(a, max_distance=8)
    assert store.conn.run("SELECT count(*) FROM sources") == [[3]]
    assert store.conn.run("SELECT count(*) FROM evidence") == [[3]]
