"""Offline evaluation against recorded search pools and human labels.

Labels are human judgments stored under tests/golden/. Without them every
quality metric is N/A (None) and the release gate is red; nothing here invents
or infers a label.
"""

import argparse
import csv
import json
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from crawl.signals import Preferences, combine, structured_signals

LABEL_FIELDS = ["split", "query", "repository", "relevant", "labeler", "labeled_on", "notes"]
API_RESULT_LIMIT = 1000  # GitHub Search serves at most the first 1000 results


@dataclass
class Pool:
    order: list[str] = field(default_factory=list)  # frozen raw search order
    items: dict[str, dict] = field(default_factory=dict)
    reported_total: int = 0
    incomplete: bool = False

    @property
    def truncated(self) -> bool:
        return self.incomplete or self.reported_total > len(self.order)


@dataclass
class Labels:
    judged: dict[tuple[str, str], dict[str, int]] = field(default_factory=dict)
    labelers: set[str] = field(default_factory=set)


def load_pool(capture: Path) -> dict[tuple[str, str], Pool]:
    """Return (split, query) -> Pool, joining recorded pages in page order."""
    index = json.loads((capture / "index.json").read_bytes())
    pages = [e for e in index["entries"] if e["status"] == 200 and e["split"] != "edge"]
    pools: dict[tuple[str, str], Pool] = {}
    for entry in sorted(pages, key=lambda e: e["request"]["page"]):
        payload = json.loads((capture / "bodies" / f"{entry['body_sha256']}.json").read_bytes())
        pool = pools.setdefault((entry["split"], entry["request"]["q"]), Pool())
        pool.reported_total = payload["total_count"]
        pool.incomplete = pool.incomplete or payload["incomplete_results"]
        for item in payload["items"]:
            if item["full_name"] not in pool.items:
                pool.order.append(item["full_name"])
                pool.items[item["full_name"]] = item
    return pools


def load_labels(path: Path, pools: dict[tuple[str, str], Pool]) -> Labels:
    labels = Labels()
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames != LABEL_FIELDS:
            raise ValueError(f"label columns must be {LABEL_FIELDS}")
        for line, row in enumerate(reader, start=2):
            key = (row["split"], row["query"])
            if key not in pools or row["repository"] not in pools[key].items:
                raise ValueError(f"line {line}: not in the recorded pool")
            if row["relevant"] not in ("0", "1"):
                raise ValueError(f"line {line}: relevant must be 0 or 1")
            if not row["labeler"].strip():
                raise ValueError(f"line {line}: labeler required")
            try:
                date.fromisoformat(row["labeled_on"])
            except ValueError:
                raise ValueError(f"line {line}: labeled_on must be an ISO date") from None
            judged = labels.judged.setdefault(key, {})
            if row["repository"] in judged:
                raise ValueError(f"line {line}: duplicate label")
            judged[row["repository"]] = int(row["relevant"])
            labels.labelers.add(row["labeler"].strip())
    return labels


def rank_metrics(order: list[str], judged: dict[str, int], k: int) -> dict:
    """Precision@k and recall within the labeled pool; None where undefined."""
    top = order[:k]
    judged_at_k = sum(name in judged for name in top)
    relevant_at_k = sum(judged.get(name, 0) for name in top)
    relevant_in_pool = sum(judged.values())
    complete = len(top) == k and judged_at_k == k
    return {
        "k": k,
        "judged_at_k": judged_at_k,
        "relevant_at_k": relevant_at_k,
        "precision_at_k": relevant_at_k / k if complete else None,
        "relevant_in_pool": relevant_in_pool,
        "recall_in_pool": relevant_at_k / relevant_in_pool if relevant_in_pool else None,
    }


def baseline_report(capture: Path, labels_path: Path | None, k: int = 10) -> dict:
    """Score the frozen plain-search order. The gate needs judged held-out top-k."""
    pools = load_pool(capture)
    labels = load_labels(labels_path, pools) if labels_path else Labels()
    queries, gate = [], bool(labels_path)
    for (split, query), pool in sorted(pools.items()):
        metrics = rank_metrics(pool.order, labels.judged.get((split, query), {}), k)
        if split == "held_out" and metrics["precision_at_k"] is None:
            gate = False
        queries.append(
            {
                "split": split,
                "query": query,
                "pool_size": len(pool.order),
                "reported_total": pool.reported_total,
                "search_truncated": pool.truncated,
                "beyond_api_limit": pool.reported_total > API_RESULT_LIMIT,
                **metrics,
            }
        )
    size = sum(len(p.order) for p in pools.values())
    judged = sum(len(j) for j in labels.judged.values())
    status = "missing" if not judged else "complete" if judged == size else "partial"
    return {
        "system": "plain GitHub Search order (frozen)",
        "labels": {
            "status": status,
            "labelers": sorted(labels.labelers),
            "judged": judged,
            "pool": size,
            "missing_in_pool": size - judged,
        },
        "queries": queries,
        "release_gate": "green" if gate else "red",
    }


def structured_order(pool: Pool, as_of: date, prefs: Preferences) -> list[str]:
    """Rank a pool by structured signals alone; unknown scores keep search order."""

    def key(indexed: tuple[int, str]) -> tuple:
        rank, name = indexed
        value = combine(structured_signals(pool.items[name], as_of, prefs)).value
        return (-(value if value is not None else -1.0), rank)

    return [name for _, name in sorted(enumerate(pool.order), key=key)]


def outside_preferences(pool: Pool, prefs: Preferences) -> dict[str, int]:
    """How many pool items a hard filter on each preference would have removed."""
    counts = {"language": 0, "stars": 0, "license": 0, "any": 0}
    for item in pool.items.values():
        stars = item.get("stargazers_count")
        spdx = (item.get("license") or {}).get("spdx_id")
        misses = {
            "language": item.get("language") not in prefs.languages,
            "stars": type(stars) is not int or stars < prefs.min_stars,
            "license": spdx not in prefs.licenses,
        }
        for name, missed in misses.items():
            counts[name] += missed
        counts["any"] += any(misses.values())
    return counts


def comparison_report(
    capture: Path,
    labels_path: Path | None,
    *,
    as_of: date,
    k: int = 10,
    prefs: Preferences = Preferences(),
) -> dict:
    """Plain search and the structured ranker on the same pool and labels.

    The structured ranker uses no model, so its cost is zero. Model-judged
    ranking is not compared here: it has only run against stand-in models.
    """
    report = baseline_report(capture, labels_path, k)
    pools = load_pool(capture)
    labels = load_labels(labels_path, pools) if labels_path else Labels()
    for query in report["queries"]:
        key = (query["split"], query["query"])
        pool, judged = pools[key], labels.judged.get(key, {})
        orders = {
            "plain_search": pool.order,
            "structured_ranker": structured_order(pool, as_of, prefs),
        }
        query["systems"] = {
            name: {"top_k": order[:k], "pool": order, **rank_metrics(order, judged, k)}
            for name, order in orders.items()
        }
        query["outside_preferences"] = outside_preferences(pool, prefs)
    report["system"] = "plain GitHub Search order versus structured-signal ranker"
    return report


def regression_errors(report: dict, floors: dict) -> list[str]:
    """Compare held-out results with recorded floors. Unjudged queries never pass.

    `floors` maps a system to {"mean_precision_at_k": value}. Set a floor from a
    labeled run and raise it deliberately; never lower one to make a change pass.
    """
    errors = []
    for system, floor in sorted(floors.items()):
        held = [q["systems"][system] for q in report["queries"] if q["split"] == "held_out"]
        values = [q["precision_at_k"] for q in held]
        if not values:
            errors.append(f"{system} has no held-out queries to evaluate")
        elif None in values:
            errors.append(f"{system} has held-out queries without a fully judged top k")
        elif (mean := sum(values) / len(values)) < floor["mean_precision_at_k"]:
            errors.append(
                f"{system} mean precision@k on held-out queries is {mean:.3f}, "
                f"below the floor {floor['mean_precision_at_k']:.3f}"
            )
    return errors


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--capture", type=Path, required=True)
    parser.add_argument("--labels", type=Path)
    parser.add_argument("--as-of", type=date.fromisoformat, required=True, help="scoring date")
    parser.add_argument("--floors", type=Path, help="JSON of recorded floors; fail below them")
    parser.add_argument("--release", action="store_true", help="exit 1 unless the gate is green")
    args = parser.parse_args()
    report = comparison_report(args.capture, args.labels, as_of=args.as_of)
    for query in report["queries"]:
        for system in query["systems"].values():
            del system["pool"]  # keep the printed report readable
    print(json.dumps(report, indent=2))
    if args.floors:
        problems = regression_errors(report, json.loads(args.floors.read_text()))
        if problems:
            raise SystemExit("\n".join(problems))
    if args.release and report["release_gate"] != "green":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
