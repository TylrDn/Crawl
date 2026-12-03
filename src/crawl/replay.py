"""Replay recorded GitHub responses. Unknown requests fail; nothing reaches the network."""

import json
from pathlib import Path

import httpx

DROP = {"content-length", "content-encoding", "transfer-encoding"}


def recorded_transport(capture: Path) -> httpx.MockTransport:
    index = json.loads((capture / "index.json").read_bytes())
    table = {}
    for entry in index["entries"]:
        request = entry["request"]
        key = (request["path"], request["q"], str(request["page"]), str(request["per_page"]))
        table[key] = entry

    def handler(request: httpx.Request) -> httpx.Response:
        params = request.url.params
        key = (
            request.url.path.lstrip("/"),
            params.get("q"),
            params.get("page", "1"),
            params.get("per_page", "30"),
        )
        entry = table.get(key)
        if request.method != "GET" or entry is None:
            raise LookupError(f"not recorded: {request.method} {request.url}")
        body = (capture / "bodies" / f"{entry['body_sha256']}.json").read_bytes()
        headers = {k: v for k, v in entry["headers"].items() if k not in DROP}
        return httpx.Response(entry["status"], headers=headers, content=body)

    return httpx.MockTransport(handler)
