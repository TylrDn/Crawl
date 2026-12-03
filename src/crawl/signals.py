"""Structured-signal scoring from repository metadata. No model is involved.

Preferences shape the score; they never remove a candidate. A signal that
cannot be read is None (unknown), which is different from a known zero.
"""

import math
from dataclasses import dataclass
from datetime import date, datetime

# Mirrors config/discovery.yaml, which nothing loads yet.
WEIGHTS = {
    "license": 0.20,
    "maintenance": 0.25,
    "adoption": 0.15,
    "docs_tests": 0.15,
    "stack_fit": 0.25,
}


@dataclass(frozen=True)
class Preferences:
    languages: tuple[str, ...] = ("Python", "TypeScript")
    min_stars: int = 100
    pushed_within_days: int = 365
    licenses: tuple[str, ...] = ("MIT", "Apache-2.0", "BSD-3-Clause", "BSD-2-Clause")


@dataclass(frozen=True)
class Score:
    value: float | None
    known_weight: float
    missing: tuple[str, ...]


def _license(item: dict, prefs: Preferences) -> float | None:
    if "license" not in item:
        return None
    found = item["license"]
    if found is None:
        return 0.0
    if not isinstance(found, dict) or not isinstance(found.get("spdx_id"), str):
        return None
    spdx = found["spdx_id"]
    if spdx in prefs.licenses:
        return 1.0
    return 0.0 if spdx == "NOASSERTION" else 0.5


def _maintenance(item: dict, as_of: date, prefs: Preferences) -> float | None:
    try:
        pushed = datetime.fromisoformat(item["pushed_at"]).date()
    except (KeyError, TypeError, ValueError):
        return None
    if item.get("archived") is True:
        return 0.0
    fresh, dead = prefs.pushed_within_days / 4, prefs.pushed_within_days * 2
    age = (as_of - pushed).days
    return max(0.0, min(1.0, 1 - (age - fresh) / (dead - fresh)))


def _adoption(item: dict, prefs: Preferences) -> float | None:
    stars = item.get("stargazers_count")
    if type(stars) is not int or stars < 0:
        return None
    return min(1.0, math.log10(1 + stars) / math.log10(1 + 100 * prefs.min_stars))


def structured_signals(item: dict, as_of: date, prefs: Preferences) -> dict[str, float | None]:
    """Signals readable from a Search item. docs_tests needs repository contents."""
    return {
        "license": _license(item, prefs),
        "maintenance": _maintenance(item, as_of, prefs),
        "adoption": _adoption(item, prefs),
        "docs_tests": None,
    }


def combine(parts: dict[str, float | None]) -> Score:
    """Weighted mean over known signals; the missing ones are named, not guessed."""
    known = {k: v for k, v in parts.items() if v is not None and k in WEIGHTS}
    weight = sum(WEIGHTS[k] for k in known)
    missing = tuple(k for k in WEIGHTS if k not in known)
    if not known:
        return Score(None, 0.0, missing)
    return Score(sum(WEIGHTS[k] * v for k, v in known.items()) / weight, weight, missing)
