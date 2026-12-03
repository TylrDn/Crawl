"""Refresh security/advisories.json from OSV. Run by hand; never from tests or CI.

Sends only public package names and versions from uv.lock to api.osv.dev.
"""

import json
import sys
import urllib.request
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from audit import ROOT, locked  # noqa: E402

URL = "https://api.osv.dev/v1/query"


def main() -> None:
    packages = {}
    for name, version in sorted(locked(ROOT).items()):
        query = {"package": {"name": name, "ecosystem": "PyPI"}, "version": version}
        request = urllib.request.Request(URL, data=json.dumps(query).encode())
        with urllib.request.urlopen(request, timeout=30) as response:
            vulns = json.load(response).get("vulns", [])
        packages[f"{name}=={version}"] = sorted(v["id"] for v in vulns)
    snapshot = {
        "schema_version": 1,
        "source": URL,
        "captured_on": datetime.now(UTC).date().isoformat(),
        "packages": packages,
    }
    (ROOT / "security/advisories.json").write_text(json.dumps(snapshot, indent=2) + "\n")
    print(json.dumps(packages, indent=2))


if __name__ == "__main__":
    main()
