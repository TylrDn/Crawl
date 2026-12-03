import csv
import hashlib
import json
import subprocess
from pathlib import Path

import pytest

from crawl.cli import MAX_BYTES, build

SOURCE = Path(__file__).parent / "fixtures/search.json"


def test_console_replay_and_evidence(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    for out in (a, b):
        subprocess.run(
            ["crawl", "--input", str(SOURCE), "--out", str(out), "--terms", "Crawler", "evidence"],
            check=True,
        )
    for name in ("manifest.json", "results.csv"):
        assert (a / name).read_bytes() == (b / name).read_bytes()
    m = json.loads((a / "manifest.json").read_bytes())
    assert m["partial_response"] and m["observed_count"] == 3 and m["reported_total"] == 4
    digest = hashlib.sha256(SOURCE.read_bytes()).hexdigest()
    stored = (a / "blobs" / f"{digest}.json").read_bytes()
    assert stored == SOURCE.read_bytes()
    with (a / "results.csv").open() as f:
        rows = list(csv.DictReader(f))
    assert [r["term_hits"] for r in rows] == ["2", "1", "0"]
    for row in rows:
        _, items, i = row["item_pointer"].split("/")
        assert row["snapshot_sha256"] == digest
        assert json.loads(stored)[items][int(i)]["full_name"] == row["repository"]
    with pytest.raises(FileExistsError):
        build(SOURCE, a, ["test"])


@pytest.mark.parametrize(
    "raw",
    [b"{}", b"bad", b" " * (MAX_BYTES + 1), b'{"items":[],"incomplete_results":false}'],
    ids=["schema", "not-json", "size-limit", "coverage-missing"],
)
def test_rejects_bad_input_without_output(tmp_path, raw):
    p = tmp_path / "source"
    p.write_bytes(raw)
    with pytest.raises(ValueError):
        build(p, tmp_path / "out", ["term"])
    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize("name", ["example/other", "=FORMULA/evil"])
def test_rejects_duplicate_or_unsafe_name(tmp_path, name):
    data = json.loads(SOURCE.read_bytes())
    data["items"][1]["full_name"] = name
    p = tmp_path / "source"
    p.write_text(json.dumps(data))
    with pytest.raises(ValueError):
        build(p, tmp_path / "out", ["term"])
