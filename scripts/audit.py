"""Offline dependency audit: dated advisory snapshot and reviewed licenses.

Fails closed. The snapshot is refreshed by hand with scripts/refresh_advisories.py;
this check never uses the network.
"""

import json
import re
import tomllib
from collections.abc import Callable
from datetime import date
from importlib import metadata as importlib_metadata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MAX_AGE_DAYS = 14
DENIED = re.compile(r"\bA?GPL|General Public License", re.IGNORECASE)
LESSER = re.compile(r"LGPL|Lesser General Public License", re.IGNORECASE)


def locked(root: Path) -> dict[str, str]:
    """Return name -> version for every third-party package in uv.lock."""
    lock = tomllib.loads((root / "uv.lock").read_text())
    return {
        p["name"]: p["version"]
        for p in lock.get("package", [])
        if "registry" in p.get("source", {})
    }


def check_advisories(root: Path, today: date) -> list[str]:
    path = root / "security/advisories.json"
    if not path.is_file():
        return ["advisory snapshot missing"]
    snap = json.loads(path.read_text())
    age = (today - date.fromisoformat(snap["captured_on"])).days
    if age < 0:
        return ["advisory snapshot is dated in the future"]
    if age > MAX_AGE_DAYS:
        return [f"advisory snapshot is {age} days old; limit is {MAX_AGE_DAYS}"]
    errors = []
    for name, version in sorted(locked(root).items()):
        key = f"{name}=={version}"
        if key not in snap["packages"]:
            errors.append(f"{key} is not covered by the advisory snapshot")
        elif snap["packages"][key]:
            errors.append(f"{key} has advisories: {', '.join(snap['packages'][key])}")
    return errors


def installed_licenses(name: str) -> list[str]:
    """License strings declared by an installed distribution, or [] if absent."""
    try:
        meta = importlib_metadata.metadata(name)
    except importlib_metadata.PackageNotFoundError:
        return []
    found = [meta.get("License-Expression") or "", (meta.get("License") or "")[:200]]
    found += [c for c in meta.get_all("Classifier") or [] if c.startswith("License ::")]
    return [text for text in found if text]


def _denied(text: str) -> bool:
    return bool(DENIED.search(LESSER.sub("", text)))


def check_licenses(
    root: Path, metadata: Callable[[str], list[str]] = installed_licenses
) -> list[str]:
    path = root / "security/licenses.json"
    if not path.is_file():
        return ["license review missing"]
    reviewed = json.loads(path.read_text())["packages"]
    errors = []
    for name in sorted(locked(root)):
        if name not in reviewed:
            errors.append(f"{name} has no reviewed license")
        elif _denied(reviewed[name]):
            errors.append(f"{name} license is not allowed: {reviewed[name]}")
        elif any(_denied(text) for text in metadata(name)):
            errors.append(f"{name} installed metadata declares a disallowed license")
    return errors


def runtime_packages(root: Path) -> list[str]:
    """Third-party packages the project ships with: its dependencies and theirs, not dev tools."""
    packages = {p["name"]: p for p in tomllib.loads((root / "uv.lock").read_text())["package"]}
    project = next(p for p in packages.values() if "registry" not in p.get("source", {}))
    pending = [d["name"] for d in project.get("dependencies", [])]
    seen: set[str] = set()
    while pending:
        name = pending.pop()
        if name not in seen:
            seen.add(name)
            pending += [d["name"] for d in packages[name].get("dependencies", [])]
    return sorted(seen)


def check_notice(root: Path) -> list[str]:
    notice = (root / "NOTICE").read_text()
    return [
        f"NOTICE has no attribution for runtime package {name}"
        for name in runtime_packages(root)
        if not re.search(rf"(?<![\w.-]){re.escape(name)}(?![\w.-])", notice)
    ]


if __name__ == "__main__":
    problems = check_advisories(ROOT, date.today()) + check_licenses(ROOT) + check_notice(ROOT)
    if problems:
        raise SystemExit("\n".join(problems))
    print(f"Advisory, license and NOTICE audit passed for {len(locked(ROOT))} locked packages.")
