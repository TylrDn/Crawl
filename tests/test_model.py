import pytest
from fakes import FakeModel

from crawl.model import Budget, BudgetExceeded, ModelError, ModelOutputError, Router

SCHEMA = {"verdict": ["supported", "unsupported", "insufficient"], "reason": str}
GOOD = {"verdict": "supported", "reason": "quoted"}


def router(small=None, strong=None, limit=10.0, **kw):
    small = small or FakeModel(lambda p: GOOD)
    strong = strong or FakeModel(lambda p: GOOD, name="fake-strong", usd_per_token=0.01)
    budget = Budget(limit)
    return Router(small=small, strong=strong, budget=budget, sleep=lambda s: None, **kw), budget


def test_tiers_route_to_their_models_and_usage_is_reported():
    r, budget = router()
    small = r.call("small", "expand this goal", max_output_tokens=10)
    strong = r.call("strong", "judge this claim", max_output_tokens=10)
    assert (small.model, strong.model) == ("fake-small", "fake-strong")
    assert [(e.tier, e.model) for e in r.ledger] == [
        ("small", "fake-small"),
        ("strong", "fake-strong"),
    ]
    assert budget.spent == pytest.approx(sum(e.usage.cost_usd for e in r.ledger))
    assert budget.spent > 0 and budget.reserved == 0


def test_unknown_tier_is_rejected():
    r, _ = router()
    with pytest.raises(ValueError):
        r.call("huge", "x", max_output_tokens=1)


def test_budget_is_reserved_before_the_call_and_overrun_aborts_without_calling():
    model = FakeModel(lambda p: GOOD, usd_per_token=1.0)
    r, budget = router(small=model, limit=5.0)
    with pytest.raises(BudgetExceeded):
        r.call("small", "one two three", max_output_tokens=10)  # worst case 13 > 5
    assert model.prompts == [] and budget.spent == 0 and budget.reserved == 0


def test_reservation_counts_against_later_calls_until_settled():
    budget = Budget(10.0)
    first = budget.reserve(6.0)
    with pytest.raises(BudgetExceeded):
        budget.reserve(5.0)
    budget.settle(first, 2.0)
    assert (budget.spent, budget.reserved) == (2.0, 0.0)
    budget.reserve(8.0)


def test_actual_cost_above_the_reservation_is_an_overspend():
    budget = Budget(10.0)
    reservation = budget.reserve(1.0)
    with pytest.raises(BudgetExceeded, match="exceeded its reservation"):
        budget.settle(reservation, 3.0)
    assert budget.spent == 3.0  # the money is gone; it is still counted


def test_budget_runs_out_across_calls():
    model = FakeModel(lambda p: GOOD, usd_per_token=1.0)
    r, budget = router(small=model, limit=20.0)
    r.call("small", "a b", max_output_tokens=5)  # reserves 7, spends 2 + 5
    r.call("small", "a b", max_output_tokens=5)
    with pytest.raises(BudgetExceeded):
        r.call("small", "a b", max_output_tokens=5)
    assert len(model.prompts) == 2 and budget.spent == 14.0


def test_transient_failures_retry_up_to_the_limit():
    flaky = FakeModel(lambda p: GOOD, fail_first=2)
    r, _ = router(small=flaky, max_attempts=3)
    assert r.call("small", "x", max_output_tokens=1).data == GOOD
    assert len(flaky.prompts) == 3
    dead = FakeModel(lambda p: GOOD, fail_first=5)
    r, budget = router(small=dead, max_attempts=3)
    with pytest.raises(ModelError):
        r.call("small", "x", max_output_tokens=1)
    assert len(dead.prompts) == 3 and budget.reserved == 0


@pytest.mark.parametrize(
    "bad",
    [
        "free text",
        {"verdict": "supported"},  # missing key
        {"verdict": "maybe", "reason": "x"},  # not an allowed value
        {"verdict": "supported", "reason": 5},  # wrong type
        {"verdict": "supported", "reason": "x", "tool_calls": ["rm -rf"]},  # extra key
    ],
)
def test_output_that_breaks_the_schema_is_rejected_after_retries(bad):
    model = FakeModel(lambda p: bad)
    r, budget = router(small=model, max_attempts=2)
    with pytest.raises(ModelOutputError):
        r.call("small", "x", max_output_tokens=1, schema=SCHEMA)
    assert len(model.prompts) == 2 and budget.spent > 0  # failed calls still cost money


def test_schema_supports_lists_of_strings():
    r, _ = router(small=FakeModel(lambda p: {"queries": ["a", "b"]}))
    assert r.call("small", "x", max_output_tokens=1, schema={"queries": [str]}).data == {
        "queries": ["a", "b"]
    }
    r, _ = router(small=FakeModel(lambda p: {"queries": ["a", 3]}), max_attempts=1)
    with pytest.raises(ModelOutputError):
        r.call("small", "x", max_output_tokens=1, schema={"queries": [str]})


def test_budget_starts_from_what_the_run_already_spent():
    budget = Budget(10.0, spent=9.5)
    with pytest.raises(BudgetExceeded):
        budget.reserve(1.0)


def test_budget_alerts_once_when_spending_crosses_the_threshold():
    budget = Budget(10.0, alert_at=0.8)
    budget.settle(budget.reserve(5.0), 5.0)
    assert budget.alerts == []
    budget.settle(budget.reserve(3.5), 3.5)
    assert budget.alerts == ["run budget 85% used: 8.5000 of 10.00 USD"]
    budget.settle(budget.reserve(1.0), 1.0)
    assert len(budget.alerts) == 1


def test_a_refused_reservation_raises_one_alert():
    budget = Budget(10.0)
    for _ in range(3):
        with pytest.raises(BudgetExceeded):
            budget.reserve(11.0)
    assert budget.alerts == ["run budget refused a call: 0.0000 of 10.00 USD spent"]
