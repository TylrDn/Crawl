import json
import sys
from datetime import date
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from audit import check_advisories, check_licenses, locked  # noqa: E402

LOCK = """
version = 1
[[package]]
name = "crawl"
version = "0.1.0"
source = { editable = "." }

[[package]]
name = "alpha"
version = "1.2.3"
source = { registry = "https://pypi.org/simple" }
"""
TODAY = date(2026, 12, 3)


def project(tmp_path, advisories=None, licenses=None):
    (tmp_path / "uv.lock").write_text(LOCK)
    (tmp_path / "security").mkdir()
    if advisories is not None:
        (tmp_path / "security/advisories.json").write_text(json.dumps(advisories))
    if licenses is not None:
        (tmp_path / "security/licenses.json").write_text(json.dumps(licenses))
    return tmp_path


def snapshot(**changes):
    base = {"captured_on": "2026-12-01", "packages": {"alpha==1.2.3": []}}
    return base | changes


def test_locked_lists_registry_packages_not_the_project(tmp_path):
    assert locked(project(tmp_path)) == {"alpha": "1.2.3"}


def test_clean_fresh_snapshot_passes(tmp_path):
    assert check_advisories(project(tmp_path, snapshot()), TODAY) == []


def test_missing_snapshot_fails_closed(tmp_path):
    assert check_advisories(project(tmp_path), TODAY) == ["advisory snapshot missing"]


def test_stale_snapshot_fails_closed(tmp_path):
    errors = check_advisories(project(tmp_path, snapshot(captured_on="2026-11-18")), TODAY)
    assert errors == ["advisory snapshot is 15 days old; limit is 14"]


def test_future_dated_snapshot_fails(tmp_path):
    errors = check_advisories(project(tmp_path, snapshot(captured_on="2026-12-04")), TODAY)
    assert errors == ["advisory snapshot is dated in the future"]


def test_locked_version_absent_from_snapshot_fails(tmp_path):
    errors = check_advisories(project(tmp_path, snapshot(packages={"alpha==1.2.2": []})), TODAY)
    assert errors == ["alpha==1.2.3 is not covered by the advisory snapshot"]


def test_known_advisory_fails(tmp_path):
    root = project(tmp_path, snapshot(packages={"alpha==1.2.3": ["GHSA-xxxx"]}))
    assert check_advisories(root, TODAY) == ["alpha==1.2.3 has advisories: GHSA-xxxx"]


@pytest.mark.parametrize(
    "licenses,expected",
    [
        ({"alpha": "MIT"}, []),
        ({}, ["alpha has no reviewed license"]),
        ({"alpha": "GPL-3.0-only"}, ["alpha license is not allowed: GPL-3.0-only"]),
        ({"alpha": "AGPL-3.0-or-later"}, ["alpha license is not allowed: AGPL-3.0-or-later"]),
        ({"alpha": "MIT OR GPL-2.0"}, ["alpha license is not allowed: MIT OR GPL-2.0"]),
    ],
)
def test_license_review(tmp_path, licenses, expected):
    assert check_licenses(project(tmp_path, licenses={"packages": licenses})) == expected


def test_missing_license_review_fails_closed(tmp_path):
    assert check_licenses(project(tmp_path)) == ["license review missing"]


def test_installed_metadata_overrides_a_wrong_review(tmp_path):
    # pytest is installed here and really is MIT; a review that calls an
    # installed GPL package "MIT" must not pass, so metadata is checked too.
    root = project(tmp_path, licenses={"packages": {"alpha": "MIT"}})
    errors = check_licenses(root, metadata=lambda name: ["GNU General Public License v3 (GPLv3)"])
    assert errors == ["alpha installed metadata declares a disallowed license"]


def test_repository_passes_its_own_audit():
    assert check_licenses(ROOT) == []
    snap = json.loads((ROOT / "security/advisories.json").read_text())
    assert check_advisories(ROOT, date.fromisoformat(snap["captured_on"])) == []


# --- NOTICE attributions (M7) ---------------------------------------------------

RUNTIME_LOCK = """
version = 1
[[package]]
name = "crawl"
version = "0.1.0"
source = { editable = "." }
dependencies = [{ name = "alpha" }]

[package.dev-dependencies]
dev = [{ name = "devtool" }]

[[package]]
name = "alpha"
version = "1.2.3"
source = { registry = "https://pypi.org/simple" }
dependencies = [{ name = "beta" }]

[[package]]
name = "beta"
version = "0.1"
source = { registry = "https://pypi.org/simple" }

[[package]]
name = "devtool"
version = "9"
source = { registry = "https://pypi.org/simple" }
"""


def notice_project(tmp_path, notice):
    (tmp_path / "uv.lock").write_text(RUNTIME_LOCK)
    (tmp_path / "NOTICE").write_text(notice)
    return tmp_path


def test_runtime_closure_follows_dependencies_and_skips_dev_tools(tmp_path):
    from audit import runtime_packages

    assert runtime_packages(notice_project(tmp_path, "")) == ["alpha", "beta"]


def test_every_runtime_package_must_be_attributed_in_notice(tmp_path):
    from audit import check_notice

    assert check_notice(notice_project(tmp_path, "- alpha (MIT)\n- beta (MIT)\n")) == []
    assert check_notice(notice_project(tmp_path, "- alpha (MIT)\n")) == [
        "NOTICE has no attribution for runtime package beta"
    ]
    # A name inside another word is not an attribution.
    assert check_notice(notice_project(tmp_path, "- alphabet (MIT)\n- beta (MIT)\n")) == [
        "NOTICE has no attribution for runtime package alpha"
    ]


def test_repository_notice_attributes_all_runtime_packages():
    from audit import check_notice, runtime_packages

    assert check_notice(ROOT) == []
    assert "httpx" in runtime_packages(ROOT) and "pytest" not in runtime_packages(ROOT)
