import hashlib
import json
from pathlib import Path

import pytest

from crawl.evals import baseline_report, load_labels, load_pool, rank_metrics

RECORDED = Path(__file__).parent / "fixtures/github_search/2026-12-03"
HEADER = "split,query,repository,relevant,labeler,labeled_on,notes\n"


def capture(tmp_path, pages):
    """Build a capture directory from {(query, split, page): [names]}."""
    (tmp_path / "bodies").mkdir()
    entries = []
    for (query, split, page), names in pages.items():
        body = json.dumps(
            {
                "total_count": 5000,
                "incomplete_results": False,
                "items": [{"full_name": n} for n in names],
            }
        ).encode()
        digest = hashlib.sha256(body).hexdigest()
        (tmp_path / "bodies" / f"{digest}.json").write_bytes(body)
        entries.append(
            {
                "id": f"{split}-{query}-{page}",
                "split": split,
                "request": {"q": query, "page": page, "per_page": 2},
                "status": 200,
                "body_sha256": digest,
            }
        )
    (tmp_path / "index.json").write_text(json.dumps({"entries": entries}))
    return tmp_path


PAGES = {
    ("q", "held_out", 2): ["o/c", "o/d"],
    ("q", "held_out", 1): ["o/a", "o/b"],
    ("dev q", "dev", 1): ["o/a"],
}


def labels(tmp_path, rows):
    path = tmp_path / "labels.csv"
    path.write_text(HEADER + "".join(row + "\n" for row in rows))
    return path


def test_pool_joins_pages_in_rank_order_and_keeps_coverage(tmp_path):
    pool = load_pool(capture(tmp_path, PAGES))
    held = pool[("held_out", "q")]
    assert held.order == ["o/a", "o/b", "o/c", "o/d"]
    assert held.reported_total == 5000 and held.truncated


def test_rank_metrics_report_na_for_zero_denominators():
    assert rank_metrics(["o/a", "o/b"], {}, k=2) == {
        "k": 2,
        "judged_at_k": 0,
        "relevant_at_k": 0,
        "precision_at_k": None,
        "relevant_in_pool": 0,
        "recall_in_pool": None,
    }


def test_rank_metrics_need_every_top_k_judged_for_precision():
    judged = {"o/a": 1, "o/c": 1}
    partial = rank_metrics(["o/a", "o/b", "o/c"], judged, k=2)
    assert partial["judged_at_k"] == 1 and partial["precision_at_k"] is None
    assert partial["recall_in_pool"] == 0.5
    full = rank_metrics(["o/a", "o/b", "o/c"], judged | {"o/b": 0}, k=2)
    assert full["precision_at_k"] == 0.5


def test_labels_must_carry_provenance_and_match_the_pool(tmp_path):
    pool = load_pool(capture(tmp_path, PAGES))
    good = labels(tmp_path, ["held_out,q,o/a,1,taylor,2026-12-04,"])
    assert load_labels(good, pool).judged[("held_out", "q")] == {"o/a": 1}
    for bad in (
        "held_out,q,o/a,1,,2026-12-04,",  # no labeler
        "held_out,q,o/a,yes,taylor,2026-12-04,",  # not 0/1
        "held_out,q,o/zzz,1,taylor,2026-12-04,",  # not in the recorded pool
        "held_out,q,o/a,1,taylor,tomorrow,",  # no date
    ):
        with pytest.raises(ValueError):
            load_labels(labels(tmp_path, [bad]), pool)
    with pytest.raises(ValueError, match="duplicate"):
        row = "held_out,q,o/a,1,taylor,2026-12-04,"
        load_labels(labels(tmp_path, [row, row.replace(",1,", ",0,")]), pool)


def test_report_gate_is_green_only_when_held_out_top_k_is_fully_judged(tmp_path):
    root = capture(tmp_path, PAGES)
    assert baseline_report(root, None, k=2)["release_gate"] == "red"
    some = labels(tmp_path, ["held_out,q,o/a,1,taylor,2026-12-04,"])
    report = baseline_report(root, some, k=2)
    assert report["release_gate"] == "red" and report["labels"]["missing_in_pool"] == 4
    done = labels(
        tmp_path, ["held_out,q,o/a,1,taylor,2026-12-04,", "held_out,q,o/b,0,taylor,2026-12-04,"]
    )
    report = baseline_report(root, done, k=2)
    assert report["release_gate"] == "green"
    assert report["labels"]["labelers"] == ["taylor"]
    held = [q for q in report["queries"] if q["split"] == "held_out"]
    assert held[0]["precision_at_k"] == 0.5


def test_recorded_capture_has_no_labels_so_the_gate_is_red():
    report = baseline_report(RECORDED, None, k=10)
    assert report["release_gate"] == "red"
    assert report["labels"] == {
        "status": "missing",
        "labelers": [],
        "judged": 0,
        "pool": 300,
        "missing_in_pool": 300,
    }
    held = {q["query"]: q for q in report["queries"] if q["split"] == "held_out"}
    assert held["deep research agent"]["pool_size"] == 60
    assert held["deep research agent"]["search_truncated"] is True
    assert all(q["precision_at_k"] is None for q in report["queries"])


def test_structured_ranker_is_compared_with_plain_search_on_the_same_pool():
    from datetime import date

    from crawl.evals import comparison_report

    report = comparison_report(RECORDED, None, as_of=date(2026, 12, 3), k=10)
    assert report["release_gate"] == "red" and report["labels"]["status"] == "missing"
    held = [q for q in report["queries"] if q["split"] == "held_out"]
    assert len(held) == 4
    for q in held:
        assert set(q["systems"]) == {"plain_search", "structured_ranker"}
        for system in q["systems"].values():
            assert len(system["top_k"]) == 10 and system["precision_at_k"] is None
        assert sorted(q["systems"]["plain_search"]["pool"]) == sorted(
            q["systems"]["structured_ranker"]["pool"]
        )
        outside = q["outside_preferences"]
        assert set(outside) == {"language", "stars", "license", "any"}
        assert 0 <= outside["any"] <= q["pool_size"]
        assert outside["any"] >= max(outside["language"], outside["stars"], outside["license"])


def test_comparison_scores_both_systems_once_labels_exist(tmp_path):
    from datetime import date

    from crawl.evals import comparison_report

    root = capture(tmp_path, PAGES)
    done = labels(
        tmp_path, ["held_out,q,o/a,1,taylor,2026-12-04,", "held_out,q,o/b,0,taylor,2026-12-04,"]
    )
    report = comparison_report(root, done, as_of=date(2026, 12, 3), k=2)
    (held,) = [q for q in report["queries"] if q["split"] == "held_out"]
    assert held["systems"]["plain_search"]["precision_at_k"] == 0.5
    # The pool items here carry no metadata, so the structured ranker cannot
    # reorder them and must fall back to search order rather than invent one.
    assert held["systems"]["structured_ranker"]["top_k"] == ["o/a", "o/b"]


# --- regression gate (M7) -------------------------------------------------------


def gate_report(precisions):
    def system(value):
        return {"precision_at_k": value}

    queries = [
        {"split": "held_out", "query": f"q{i}", "systems": {"structured_ranker": system(p)}}
        for i, p in enumerate(precisions)
    ]
    queries.append({"split": "dev", "query": "d", "systems": {"structured_ranker": system(0.0)}})
    return {"queries": queries}


def test_regression_gate_passes_at_or_above_the_recorded_floor():
    from crawl.evals import regression_errors

    floor = {"structured_ranker": {"mean_precision_at_k": 0.5}}
    assert regression_errors(gate_report([0.4, 0.6]), floor) == []
    assert regression_errors(gate_report([0.9, 0.9]), floor) == []


def test_regression_gate_fails_below_the_floor_and_ignores_dev_queries():
    from crawl.evals import regression_errors

    floor = {"structured_ranker": {"mean_precision_at_k": 0.5}}
    assert regression_errors(gate_report([0.4, 0.5]), floor) == [
        "structured_ranker mean precision@k on held-out queries is 0.450, below the floor 0.500"
    ]


def test_regression_gate_cannot_pass_on_unjudged_queries():
    from crawl.evals import regression_errors

    floor = {"structured_ranker": {"mean_precision_at_k": 0.5}}
    assert regression_errors(gate_report([0.9, None]), floor) == [
        "structured_ranker has held-out queries without a fully judged top k"
    ]
    assert regression_errors(gate_report([]), floor) == [
        "structured_ranker has no held-out queries to evaluate"
    ]
