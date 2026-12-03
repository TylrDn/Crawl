import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fakes import FakeModel, describing_model

from crawl.discover import discover
from crawl.evaluate import evaluate, persist
from crawl.github import GitHubClient
from crawl.model import Budget, Router
from crawl.replay import recorded_transport

RECORDED = Path(__file__).parent / "fixtures/github_search/2026-12-03"
AS_OF = datetime(2026, 12, 3, 12, 0, tzinfo=UTC)
GOAL = "deep research agents for AI research pipelines"


class Quota:
    def acquire(self, key, **limits):
        return 0.0

    def block(self, key, seconds):
        pass


@pytest.fixture
def found(store):
    run_id = store.create_run(GOAL, "a" * 64)
    client = GitHubClient(transport=recorded_transport(RECORDED), quota=Quota())
    results = discover(
        client, store, run_id, ["deep research agent"], origin="recorded", max_pages=2, now=AS_OF
    )
    return run_id, [c for r in results for c in r.candidates]


def router(limit=100.0, strong=describing_model):
    model = FakeModel(strong, name="fake-strong")
    r = Router(
        small=FakeModel(lambda p: {}), strong=model, budget=Budget(limit), sleep=lambda s: None
    )
    return r, model


def run(store, candidates, r, **kw):
    kw.setdefault("shortlist_size", 5)
    return evaluate(candidates, store, r, goal=GOAL, as_of=AS_OF, **kw)


def test_every_candidate_is_ranked_and_none_is_discarded(store, found):
    _, candidates = found
    result = run(store, candidates, router()[0])
    assert sorted(r.full_name for r in result.ranked) == sorted(c.full_name for c in candidates)
    assert all(r.score.value is not None for r in result.ranked)


def test_the_shortlist_is_the_top_of_the_structured_ranking(store, found):
    _, candidates = found
    result = run(store, candidates, router()[0])
    structured = sorted(result.ranked, key=lambda r: (-r.structured.value, r.search_rank))
    assert result.shortlist == [r.full_name for r in structured[:5]]
    assert [r.full_name for r in result.ranked[:5]] != [] and len(result.shortlist) == 5


def test_models_are_used_only_for_the_shortlist(store, found):
    _, candidates = found
    r, strong = router()
    result = run(store, candidates, r)
    fit_prompts = [p for p in strong.prompts if "<repository" in p]
    assert len(fit_prompts) == 5
    named = {p.split('<repository name="')[1].split('"')[0] for p in fit_prompts}
    assert named == set(result.shortlist)
    outside = [x for x in result.ranked if x.full_name not in result.shortlist]
    assert all(x.fit is None and "stack_fit" in x.score.missing for x in outside)


def test_fit_counts_only_with_a_supported_claim_citing_stored_evidence(store, found):
    _, candidates = found
    result = run(store, candidates, router()[0])
    judged = [x for x in result.ranked if x.full_name in result.shortlist]
    accepted = [x for x in judged if x.fit is not None]
    assert accepted, "the stand-in model should support at least one description"
    for x in accepted:
        assert any(v.verdict == "supported" for _, v in x.claims)
        assert "stack_fit" not in x.score.missing
        for claim, _ in x.claims:
            for quote in claim.quotes:
                item = json.loads(store.body(quote.evidence_id))["items"]
                assert any(quote.text in (i.get("description") or "") for i in item)
    for x in judged:
        if x.fit is None:
            assert "stack_fit" in x.score.missing


def test_a_fit_score_without_a_supported_claim_is_ignored(store, found):
    def unsupported(prompt):
        if "<claim>" in prompt:
            return {"verdict": "unsupported", "reason": "stand-in says no"}
        return describing_model(prompt)

    _, candidates = found
    result = run(store, candidates, router(strong=unsupported)[0])
    assert all(x.fit is None for x in result.ranked)
    assert result.metrics["accepted_results"] == 0
    assert result.metrics["cost_per_accepted_result_usd"] is None
    assert result.metrics["faithfulness"] == 0.0


def test_ranking_is_reproducible(store, found):
    _, candidates = found
    first = run(store, candidates, router()[0])
    second = run(store, candidates, router()[0])
    assert [(x.full_name, x.score) for x in first.ranked] == [
        (x.full_name, x.score) for x in second.ranked
    ]


def test_budget_overrun_aborts_model_work_and_keeps_the_structured_ranking(store, found):
    _, candidates = found
    r, strong = router(limit=0.25)
    result = run(store, candidates, r)
    assert result.aborted == "budget" and r.budget.spent <= 0.25
    assert len(result.ranked) == len({c.full_name for c in candidates})
    assert len([p for p in strong.prompts if "<repository" in p]) < 5


def test_metrics_carry_denominators_and_spend(store, found):
    _, candidates = found
    r, _ = router()
    result = run(store, candidates, r)
    m = result.metrics
    assert m["judged_claims"] == m["supported"] + m["unsupported"] + m["insufficient"] > 0
    assert m["accepted_results"] == len([x for x in result.ranked if x.fit is not None])
    assert result.spent_usd == pytest.approx(r.budget.spent) and result.spent_usd > 0


def test_persisting_stores_scores_and_claims_bound_to_their_evidence(store, found):
    run_id, candidates = found
    result = run(store, candidates, router()[0])
    assert persist(store, run_id, result) is True
    conn = store.conn
    repos = conn.run("SELECT count(*) FROM repos")[0][0]
    assert repos == len(result.ranked)
    kinds = dict(conn.run("SELECT kind, count(*) FROM scores GROUP BY kind"))
    assert kinds["final"] == len(result.ranked) and kinds["license"] > 0
    claims = conn.run("SELECT count(*) FROM claims")[0][0]
    assert claims == result.metrics["judged_claims"]
    dangling = conn.run(
        "SELECT count(*) FROM claim_evidence c LEFT JOIN evidence e ON e.id = c.evidence_id "
        "WHERE e.id IS NULL"
    )
    assert dangling == [[0]]
    assert persist(store, run_id, result) is False  # a replay writes nothing twice
    assert conn.run("SELECT count(*) FROM claims")[0][0] == claims
