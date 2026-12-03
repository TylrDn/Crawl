"""Record live GitHub Search responses as fixtures. Run by hand; never from tests or CI.

Usage: python scripts/capture_github_search.py tests/fixtures/github_search/<YYYY-MM-DD>

Read-only GETs through the `gh` CLI. Bodies are stored byte-for-byte under their
SHA-256. Only the response headers in KEEP_HEADERS are kept, so no token or
client metadata reaches the repository. Refuses to overwrite a prior capture.
"""

import csv
import hashlib
import json
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

KEEP_HEADERS = {
    "content-length",
    "content-type",
    "date",
    "etag",
    "last-modified",
    "link",
    "retry-after",
    "x-github-api-version-selected",
    "x-github-media-type",
    "x-ratelimit-limit",
    "x-ratelimit-remaining",
    "x-ratelimit-reset",
    "x-ratelimit-resource",
    "x-ratelimit-used",
}
PER_PAGE = 30
# "dev" may be used while building. "held_out" is for the final comparison only:
# never tune ranking, prompts or thresholds against it.
PLAN = [
    ("dev-crawler-python", "dev", "web crawler language:python", 1),
    ("dev-crawler-python-p2", "dev", "web crawler language:python", 2),
    ("dev-agent-framework", "dev", "llm agent framework", 1),
    ("dev-scraping-llm", "dev", "web scraping llm", 1),
    ("dev-topic-crawler", "dev", "topic:crawler topic:python", 1),
    ("held-research-agent", "held_out", "deep research agent", 1),
    ("held-research-agent-p2", "held_out", "deep research agent", 2),
    ("held-html-markdown", "held_out", "html to markdown llm", 1),
    ("held-browser-agent", "held_out", "browser automation ai agent", 1),
    ("held-rag-ingestion", "held_out", "rag document ingestion pipeline", 1),
    ("edge-empty", "edge", "zxqv-nonexistent-crawl-fixture-9f3a", 1),
    ("edge-beyond-1000", "edge", "crawler", 35),
]


def parse_response(raw: bytes) -> tuple[int, dict[str, str], bytes]:
    """Split `gh api -i` output into status, allow-listed headers and exact body."""
    if not raw.startswith(b"HTTP/"):
        raise ValueError("expected an HTTP status line")
    head, sep, body = raw.partition(b"\r\n\r\n")
    if not sep:
        raise ValueError("no header terminator")
    lines = head.decode("iso-8859-1").splitlines()
    headers = {}
    for line in lines[1:]:
        key, _, value = line.partition(":")
        if key.strip().lower() in KEEP_HEADERS:
            headers[key.strip().lower()] = value.strip()
    return int(lines[0].split()[1]), headers, body


def main(out: Path) -> None:
    out.mkdir(parents=True)  # fails if this capture already exists
    (out / "bodies").mkdir()
    entries, sheet = [], []
    for entry_id, split, query, page in PLAN:
        cmd = ["gh", "api", "-i", "-X", "GET", "search/repositories"]
        cmd += ["-f", f"q={query}", "-F", f"per_page={PER_PAGE}", "-F", f"page={page}"]
        raw = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL).stdout
        status, headers, body = parse_response(raw)
        digest = hashlib.sha256(body).hexdigest()
        (out / "bodies" / f"{digest}.json").write_bytes(body)
        entry = {
            "id": entry_id,
            "split": split,
            "request": {"path": "search/repositories", "q": query, "per_page": PER_PAGE},
            "status": status,
            "headers": headers,
            "body_sha256": digest,
            "body_bytes": len(body),
        }
        entry["request"]["page"] = page
        if status == 200:
            items = json.loads(body)["items"]
            entry["item_count"] = len(items)
            if split != "edge":
                for i, item in enumerate(items):
                    sheet.append([split, query, entry_id, f"/items/{i}", item["full_name"]])
        entries.append(entry)
        time.sleep(3)  # stay well under the 30 requests/minute search budget
    index = {
        "schema_version": 1,
        "source": "live GitHub REST API",
        "captured_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "sort": "best match (API default); recorded item order is the frozen baseline",
        "entries": entries,
    }
    (out / "index.json").write_text(json.dumps(index, indent=2) + "\n")
    with (out / "label_sheet.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(
            ["split", "query", "entry_id", "item_pointer", "repository", "relevant", "labeler"]
            + ["notes"]
        )
        writer.writerows(row + ["", "", ""] for row in sheet)


if __name__ == "__main__":
    main(Path(sys.argv[1]))
