import json
from datetime import date
from pathlib import Path

import pytest

from crawl.signals import WEIGHTS, Preferences, combine, structured_signals

AS_OF = date(2026, 12, 3)
PREFS = Preferences()
RECORDED = Path(__file__).parent / "fixtures/github_search/2026-12-03"


def item(**changes):
    base = {
        "full_name": "o/r",
        "license": {"spdx_id": "MIT"},
        "pushed_at": "2026-11-20T10:00:00Z",
        "stargazers_count": 10_000,
        "forks_count": 500,
        "archived": False,
        "language": "Python",
    }
    return base | changes


def test_healthy_preferred_repo_scores_full_marks_on_known_signals():
    parts = structured_signals(item(), AS_OF, PREFS)
    assert parts == {"license": 1.0, "maintenance": 1.0, "adoption": 1.0, "docs_tests": None}


@pytest.mark.parametrize(
    "license,expected",
    [
        ({"spdx_id": "Apache-2.0"}, 1.0),
        ({"spdx_id": "MPL-2.0"}, 0.5),  # a real license outside the preferred list
        ({"spdx_id": "GPL-3.0"}, 0.5),  # a preference for discovery, not a filter
        ({"spdx_id": "NOASSERTION"}, 0.0),
        (None, 0.0),  # GitHub found no license
        ("MIT", None),  # unexpected shape: unknown, not zero
    ],
)
def test_license_signal(license, expected):
    assert structured_signals(item(license=license), AS_OF, PREFS)["license"] == expected


@pytest.mark.parametrize(
    "pushed_at,archived,expected",
    [
        ("2026-12-02T00:00:00Z", False, 1.0),
        ("2026-09-03T00:00:00Z", False, 1.0),  # 91 days: inside a quarter of the window
        ("2025-12-03T00:00:00Z", False, pytest.approx(0.571, abs=0.01)),  # one year
        ("2024-12-03T00:00:00Z", False, 0.0),  # two years
        ("2026-12-02T00:00:00Z", True, 0.0),  # archived wins
        ("not a date", False, None),
        (None, False, None),
    ],
)
def test_maintenance_signal(pushed_at, archived, expected):
    parts = structured_signals(item(pushed_at=pushed_at, archived=archived), AS_OF, PREFS)
    assert parts["maintenance"] == expected


@pytest.mark.parametrize(
    "stars,expected",
    [(0, 0.0), (99, 0.5), (100_000, 1.0), ("many", None), (None, None), (-5, None), (True, None)],
)
def test_adoption_signal_is_logarithmic_in_stars(stars, expected):
    value = structured_signals(item(stargazers_count=stars), AS_OF, PREFS)["adoption"]
    assert value == (expected if expected is None else pytest.approx(expected, abs=0.01))


def test_missing_fields_are_unknown_and_never_crash():
    assert structured_signals({"full_name": "o/r"}, AS_OF, PREFS) == {
        "license": None,
        "maintenance": None,
        "adoption": None,
        "docs_tests": None,
    }


def test_combine_renormalizes_over_known_signals_and_names_the_missing_ones():
    score = combine({"license": 1.0, "maintenance": 0.5, "adoption": None, "docs_tests": None})
    assert score.value == pytest.approx((0.20 * 1.0 + 0.25 * 0.5) / 0.45)
    assert score.known_weight == pytest.approx(0.45)
    assert score.missing == ("adoption", "docs_tests", "stack_fit")


def test_combine_with_nothing_known_has_no_score():
    score = combine({"license": None})
    assert score.value is None and score.known_weight == 0


def test_combine_includes_fit_when_given():
    full = {
        "license": 1.0,
        "maintenance": 1.0,
        "adoption": 1.0,
        "docs_tests": 1.0,
        "stack_fit": 0.0,
    }
    assert combine(full).value == pytest.approx(0.75) and combine(full).missing == ()
    assert sum(WEIGHTS.values()) == pytest.approx(1.0)


def test_every_recorded_item_scores_without_error_and_stays_in_range():
    index = json.loads((RECORDED / "index.json").read_bytes())
    seen = 0
    for entry in index["entries"]:
        if entry["status"] != 200:
            continue
        body = json.loads((RECORDED / "bodies" / f"{entry['body_sha256']}.json").read_bytes())
        for found in body["items"]:
            parts = structured_signals(found, AS_OF, PREFS)
            assert all(v is None or 0.0 <= v <= 1.0 for v in parts.values())
            assert parts["maintenance"] is not None and parts["adoption"] is not None
            seen += 1
    assert seen == 300
