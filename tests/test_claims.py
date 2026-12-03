from datetime import UTC, datetime, timedelta

import pytest
from fakes import FakeModel, lexical_judge

from crawl.claims import Claim, Doc, Quote, entailment_prompt, metrics, verify, verify_code
from crawl.model import Budget, BudgetExceeded, Router

NOW = datetime(2026, 12, 3, 8, 0, tzinfo=UTC)
README = "Tiny Crawler is written in Python and tested on Linux. Licensed under the MIT license."
BLOG = "We tried Tiny Crawler last week: it is written in Python and tested on Linux, and fast."
DOCS = {
    1: Doc(1, source_id=10, text=README, fetched_at=NOW, primary=True),
    2: Doc(2, source_id=20, text=BLOG, fetched_at=NOW, primary=False),
    3: Doc(3, source_id=30, text=BLOG + " Also on a mirror.", fetched_at=NOW, primary=False),
    4: Doc(4, source_id=20, text=BLOG, fetched_at=NOW, primary=False),  # same source as 2
    5: Doc(5, source_id=50, text=README, fetched_at=NOW - timedelta(days=40), primary=True),
    6: Doc(
        6, source_id=60, text="SECRET unrelated page about pasta.", fetched_at=NOW, primary=True
    ),
}
PYTHON = "written in Python and tested on Linux"


def claim(text="Tiny Crawler is written in Python.", *quotes):
    return Claim("o/tiny-crawler", text, tuple(Quote(i, q) for i, q in quotes))


def code(c):
    return verify_code(c, DOCS, as_of=NOW, max_age=timedelta(days=30))


def router(respond=lexical_judge, limit=100.0):
    strong = FakeModel(respond, name="fake-strong")
    r = Router(
        small=FakeModel(lambda p: {}), strong=strong, budget=Budget(limit), sleep=lambda s: None
    )
    return r, strong


# --- tier 1: code checks ---------------------------------------------------


def test_claim_with_a_verbatim_quote_from_a_primary_source_passes_code_checks():
    assert code(claim("x", (1, PYTHON))) is None


def test_claim_without_evidence_is_insufficient():
    assert code(claim("x")).verdict == "insufficient"


def test_citing_evidence_that_does_not_exist_is_unsupported():
    verdict = code(claim("x", (999, PYTHON)))
    assert (verdict.verdict, verdict.tier) == ("unsupported", 1) and "999" in verdict.reason


@pytest.mark.parametrize(
    "quote",
    ["written in Rust and tested on Linux", "WRITTEN IN PYTHON AND TESTED ON LINUX", "Python  and"],
    ids=["different-words", "different-case", "different-spacing"],
)
def test_a_quote_that_is_not_verbatim_is_unsupported(quote):
    assert code(claim("x", (1, quote))).verdict == "unsupported"


def test_a_trivially_short_quote_is_insufficient():
    assert code(claim("x", (1, "Python"))).verdict == "insufficient"


def test_stale_evidence_is_insufficient():
    verdict = code(claim("x", (5, PYTHON)))
    assert verdict.verdict == "insufficient" and "stale" in verdict.reason


def test_a_single_secondary_source_is_insufficient():
    assert code(claim("x", (2, PYTHON))).verdict == "insufficient"


def test_two_observations_of_one_source_are_not_independent():
    assert code(claim("x", (2, PYTHON), (4, PYTHON))).verdict == "insufficient"


def test_two_independent_secondary_sources_pass():
    assert code(claim("x", (2, PYTHON), (3, PYTHON))) is None


def test_one_bad_quote_fails_the_claim_even_with_a_good_one():
    assert code(claim("x", (1, PYTHON), (2, "never said this at all"))).verdict == "unsupported"


# --- tier 2: entailment on retrieved evidence only -----------------------------


def test_supported_claim_passes_both_tiers():
    r, _ = router()
    verdict = verify(claim("Tiny Crawler is written in Python.", (1, PYTHON)), DOCS, r, as_of=NOW)
    assert (verdict.verdict, verdict.tier) == ("supported", 2)


def test_a_real_quote_used_for_a_different_claim_is_rejected():
    r, _ = router()
    wrong = claim("Tiny Crawler supports distributed crawling on Kubernetes.", (1, PYTHON))
    assert code(wrong) is None  # the quote is real, so code checks alone would pass
    verdict = verify(wrong, DOCS, r, as_of=NOW)
    assert (verdict.verdict, verdict.tier) == ("unsupported", 2)


def test_the_judge_is_not_consulted_or_paid_when_code_checks_fail():
    r, strong = router()
    verdict = verify(claim("x", (1, "invented quote text")), DOCS, r, as_of=NOW)
    assert verdict.verdict == "unsupported" and strong.prompts == [] and r.budget.spent == 0


def test_the_judge_sees_only_the_claim_and_the_cited_evidence():
    r, strong = router()
    verify(claim("Tiny Crawler is written in Python.", (1, PYTHON)), DOCS, r, as_of=NOW)
    (prompt,) = strong.prompts
    assert PYTHON in prompt and "Tiny Crawler is written in Python." in prompt
    assert "SECRET" not in prompt and "last week" not in prompt  # uncited documents


@pytest.mark.parametrize(
    "answer",
    [
        "supported",
        {"verdict": "definitely", "reason": "x"},
        {"verdict": "supported"},
        {"verdict": "supported", "reason": "x", "actions": ["export"]},
    ],
)
def test_malformed_judge_output_fails_closed_as_insufficient(answer):
    r, _ = router(lambda p: answer)
    verdict = verify(claim("x", (1, PYTHON)), DOCS, r, as_of=NOW)
    assert (verdict.verdict, verdict.tier) == ("insufficient", 2)


def test_budget_overrun_during_judging_aborts_instead_of_passing_the_claim():
    r, _ = router(limit=0.0001)
    with pytest.raises(BudgetExceeded):
        verify(claim("Tiny Crawler is written in Python.", (1, PYTHON)), DOCS, r, as_of=NOW)


def test_prompt_gives_bounded_context_around_each_quote():
    long_doc = {1: Doc(1, 10, "A" * 5000 + PYTHON + "B" * 5000, NOW, True)}
    prompt = entailment_prompt(claim("x", (1, PYTHON)), long_doc)
    assert PYTHON in prompt and len(prompt) < 2500


# --- metrics --------------------------------------------------------------------


def test_metrics_report_denominators_and_na():
    assert metrics([], accepted=0, spent_usd=0.0) == {
        "judged_claims": 0,
        "supported": 0,
        "unsupported": 0,
        "insufficient": 0,
        "faithfulness": None,
        "unsupported_rate": None,
        "accepted_results": 0,
        "cost_per_accepted_result_usd": None,
    }
    verdicts = ["supported", "supported", "unsupported", "insufficient"]
    report = metrics(verdicts, accepted=2, spent_usd=0.5)
    assert report["faithfulness"] == 0.5 and report["unsupported_rate"] == 0.25
    assert report["cost_per_accepted_result_usd"] == 0.25
