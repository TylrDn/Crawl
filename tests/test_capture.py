import csv
import hashlib
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from capture_github_search import KEEP_HEADERS, parse_response  # noqa: E402

from crawl.cli import NAME  # noqa: E402

RECORDED = Path(__file__).parent / "fixtures/github_search"


def test_parse_keeps_exact_body_and_only_allowed_headers():
    raw = (
        b"HTTP/1.1 200 OK\n"
        b"Content-Type: application/json\r\n"
        b"X-Ratelimit-Remaining: 29\r\n"
        b"Github-Authentication-Token-Expiration: soon\r\n"
        b"X-Oauth-Client-Id: abc\r\n"
        b"\r\n"
        b'{"items": [],\r\n\r\n "total_count":0}'
    )
    status, headers, body = parse_response(raw)
    assert status == 200
    assert headers == {"content-type": "application/json", "x-ratelimit-remaining": "29"}
    assert body == b'{"items": [],\r\n\r\n "total_count":0}'
    assert set(headers) <= KEEP_HEADERS


def test_parse_rejects_output_without_status_line():
    with pytest.raises(ValueError):
        parse_response(b'{"items": []}')


def _captures():
    return sorted(p for p in RECORDED.iterdir() if (p / "index.json").is_file())


def test_recorded_captures_exist():
    assert _captures(), "no recorded GitHub Search capture is committed"


@pytest.mark.parametrize("capture", _captures(), ids=lambda p: p.name)
def test_recorded_bodies_match_index(capture):
    index = json.loads((capture / "index.json").read_bytes())
    assert index["source"] == "live GitHub REST API" and index["entries"]
    referenced = set()
    for entry in index["entries"]:
        assert set(entry["headers"]) <= KEEP_HEADERS
        body = (capture / "bodies" / f"{entry['body_sha256']}.json").read_bytes()
        assert hashlib.sha256(body).hexdigest() == entry["body_sha256"]
        assert len(body) == entry["body_bytes"]
        referenced.add(entry["body_sha256"])
        if entry["status"] == 200:
            payload = json.loads(body)
            assert type(payload["total_count"]) is int
            assert type(payload["incomplete_results"]) is bool
            assert len(payload["items"]) == entry["item_count"]
    stored = {p.stem for p in (capture / "bodies").iterdir()}
    assert stored == referenced


@pytest.mark.parametrize("capture", _captures(), ids=lambda p: p.name)
def test_label_sheet_is_unlabeled_and_points_into_recorded_bytes(capture):
    index = json.loads((capture / "index.json").read_bytes())
    by_id = {e["id"]: e for e in index["entries"]}
    with (capture / "label_sheet.csv").open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle))
    assert rows
    for row in rows:
        entry = by_id[row["entry_id"]]
        assert row["split"] == entry["split"] and row["query"] == entry["request"]["q"]
        assert NAME.fullmatch(row["repository"])
        body = (capture / "bodies" / f"{entry['body_sha256']}.json").read_bytes()
        item = json.loads(body)["items"][int(row["item_pointer"].split("/")[2])]
        assert item["full_name"] == row["repository"]
        # Labels are a human review task. A capture must never ship invented ones.
        assert (row["relevant"], row["labeler"], row["notes"]) == ("", "", "")
