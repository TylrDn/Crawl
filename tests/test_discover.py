import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest

from crawl.blobs import LocalDiskBlobStore
from crawl.db import migrate
from crawl.discover import discover
from crawl.github import GitHubClient
from crawl.replay import recorded_transport
from crawl.store import Store

RECORDED = Path(__file__).parent / "fixtures/github_search/2026-12-03"
T0 = datetime(2026, 12, 3, 7, 0, tzinfo=UTC)


class Quota:
    def __init__(self, waits=()):
        self.waits, self.blocked = list(waits), []

    def acquire(self, key, **limits):
        return self.waits.pop(0) if self.waits else 0.0

    def block(self, key, seconds):
        self.blocked.append((key, seconds))


@pytest.fixture
def store(pg, tmp_path):
    migrate(pg)
    return Store(pg, LocalDiskBlobStore(tmp_path / "blobs"))


def github(transport, quota=None):
    return GitHubClient(transport=transport, quota=quota or Quota(), sleep=lambda s: None)


def count(store):
    return store.conn.run("SELECT count(*) FROM evidence")[0][0]


def test_recorded_pages_become_evidence_and_candidates_resolve_into_them(store):
    run_id = store.create_run("research agents", "a" * 64)
    client = github(recorded_transport(RECORDED))
    (found,) = discover(
        client, store, run_id, ["deep research agent"], origin="recorded", max_pages=2, now=T0
    )
    index = json.loads((RECORDED / "index.json").read_bytes())
    wanted = [e["body_sha256"] for e in index["entries"] if e["id"].startswith("held-research")]
    rows = [store.evidence(i) for i in found.evidence_ids]
    assert [r.blob_sha256 for r in rows] == wanted
    assert {r.origin for r in rows} == {"recorded"} and {r.status for r in rows} == {200}
    assert len(found.candidates) == 60 - found.search.duplicates
    for candidate in found.candidates:
        body = store.body(candidate.evidence_id)
        item = json.loads(body)["items"][int(candidate.pointer.split("/")[2])]
        assert item["full_name"] == candidate.full_name
        assert hashlib.sha256(body).hexdigest() in wanted
    assert found.search.coverage["truncated"] is True


def test_replaying_discovery_adds_no_observations(store):
    run_id = store.create_run("goal", "a" * 64)
    args = (store, run_id, ["html to markdown llm", "deep research agent"])
    first = discover(github(recorded_transport(RECORDED)), *args, origin="recorded", now=T0)
    before = count(store)
    again = discover(github(recorded_transport(RECORDED)), *args, origin="recorded", now=T0)
    assert count(store) == before == 2
    assert [f.evidence_ids for f in first] == [f.evidence_ids for f in again]
    assert [f.candidates for f in first] == [f.candidates for f in again]


def test_a_throttled_response_is_kept_as_evidence_and_a_later_attempt_is_separate(store):
    run_id = store.create_run("goal", "a" * 64)
    throttled = httpx.MockTransport(lambda r: httpx.Response(429, headers={"retry-after": "30"}))
    (first,) = discover(github(throttled), store, run_id, ["x"], origin="synthetic", now=T0)
    assert first.search.stop_reason == "rate_limited" and first.candidates == []
    assert store.evidence(first.evidence_ids[0]).status == 429
    ok = httpx.MockTransport(
        lambda r: httpx.Response(
            200,
            json={"total_count": 1, "incomplete_results": False, "items": [{"full_name": "o/a"}]},
        )
    )
    (second,) = discover(github(ok), store, run_id, ["x"], origin="synthetic", now=T0, attempt=1)
    assert [c.full_name for c in second.candidates] == ["o/a"]
    assert count(store) == 2 and first.evidence_ids != second.evidence_ids


def test_a_quota_refusal_before_any_request_is_recorded_as_a_refusal(store):
    run_id = store.create_run("goal", "a" * 64)

    def never(request):
        raise AssertionError("no request may be sent while the quota says wait")

    client = github(httpx.MockTransport(never), Quota(waits=[900.0]))
    (found,) = discover(client, store, run_id, ["x"], origin="synthetic", now=T0)
    row = store.evidence(found.evidence_ids[0])
    assert row.blob_sha256 is None and "rate_limited" in row.refusal and "900" in row.refusal
