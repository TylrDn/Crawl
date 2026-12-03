"""Rank an offline Search response; never fetch or execute source content."""

import argparse
import csv
import hashlib
import json
import re
import shutil
import tempfile
from pathlib import Path

MAX_BYTES = 5_000_000
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9_.-]+")
FIELDS = ("repository", "term_hits", "input_kind", "snapshot_sha256", "item_pointer")


def build(source: Path, out: Path, terms: list[str]) -> None:
    words = sorted({term.casefold().strip() for term in terms} - {""})
    if not words:
        raise ValueError("at least one non-empty term required")
    with source.open("rb") as handle:
        raw = handle.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError("input exceeds size cap")
    payload = json.loads(raw)
    if not isinstance(payload, dict) or not isinstance(payload.get("items"), list):
        raise ValueError("expected search object with items array")
    total, incomplete = payload.get("total_count"), payload.get("incomplete_results")
    if type(total) is not int or total < len(payload["items"]) or type(incomplete) is not bool:
        raise ValueError("invalid or missing search coverage metadata")
    digest = hashlib.sha256(raw).hexdigest()
    seen, rows = set(), []
    for i, item in enumerate(payload["items"]):
        if not isinstance(item, dict):
            raise ValueError(f"invalid item {i}")
        name, desc = item.get("full_name"), item.get("description")
        if not isinstance(name, str) or not NAME.fullmatch(name):
            raise ValueError(f"invalid repository name at item {i}")
        if desc is not None and not isinstance(desc, str):
            raise ValueError(f"invalid description at item {i}")
        if name.casefold() in seen:
            raise ValueError(f"duplicate repository at item {i}")
        seen.add(name.casefold())
        text = f"{name} {desc or ''}".casefold()
        rows.append((name, sum(w in text for w in words), "offline_input", digest, f"/items/{i}"))
    rows.sort(key=lambda r: (-r[1], r[0].casefold()))
    manifest = {
        "schema_version": 1,
        "ranker": "substring-count-v1",
        "mode": "offline_input",
        "terms": words,
        "snapshot_sha256": digest,
        "reported_total": total,
        "observed_count": len(rows),
        "reported_incomplete": incomplete,
        "partial_response": incomplete or total != len(rows),
    }
    out.parent.mkdir(parents=True, exist_ok=True)
    # Reserve the destination exclusively; never overwrite another run.
    out.mkdir()
    try:
        with tempfile.TemporaryDirectory(dir=out) as tmp:
            stage = Path(tmp)
            (stage / "blobs").mkdir()
            (stage / "blobs" / f"{digest}.json").write_bytes(raw)
            with (stage / "results.csv").open("w", newline="", encoding="utf-8") as handle:
                writer = csv.writer(handle)
                writer.writerow(FIELDS)
                writer.writerows(rows)
            (stage / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
            for name in ("blobs", "results.csv", "manifest.json"):
                (stage / name).rename(out / name)  # manifest last marks a complete run
    except BaseException:
        shutil.rmtree(out)
        raise


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--terms", nargs="+", required=True)
    args = parser.parse_args()
    try:
        build(args.input, args.out, args.terms)
    except (ValueError, OSError) as exc:
        parser.exit(2, f"crawl: {exc}\n")
