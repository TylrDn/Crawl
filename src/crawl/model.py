"""Model access: one small interface, tier routing, retries and a per-run budget.

No vendor adapter exists yet. An adapter implements ModelClient, reads its key
from the environment, and never logs it. Models get no tools: a completion is
data that must pass a schema, never an instruction to act on.
"""

import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

TIERS = ("small", "strong")


class ModelError(Exception):
    """A transient provider failure worth retrying."""


class ModelOutputError(Exception):
    """The model's output did not match the required schema."""


class BudgetExceeded(Exception):
    """The run's spending limit would be, or was, exceeded."""


@dataclass(frozen=True)
class Usage:
    input_tokens: int
    output_tokens: int
    cost_usd: float


@dataclass(frozen=True)
class Completion:
    text: str
    data: object
    usage: Usage
    model: str


class ModelClient(Protocol):
    name: str

    def estimate(self, prompt: str, max_output_tokens: int) -> float:
        """Worst-case cost in USD for this call."""

    def complete(self, prompt: str, *, max_output_tokens: int, schema=None) -> Completion: ...


class Budget:
    """Per-run USD limit. Money is reserved before a call and settled after it."""

    def __init__(self, limit_usd: float) -> None:
        self.limit, self.spent, self.reserved = limit_usd, 0.0, 0.0

    def reserve(self, amount: float) -> float:
        if self.spent + self.reserved + amount > self.limit:
            raise BudgetExceeded(
                f"{amount:.4f} USD would pass the {self.limit:.2f} USD run budget "
                f"({self.spent:.4f} spent, {self.reserved:.4f} reserved)"
            )
        self.reserved += amount
        return amount

    def settle(self, reservation: float, actual: float) -> None:
        self.reserved -= reservation
        self.spent += actual
        if actual > reservation:
            raise BudgetExceeded(f"a call cost {actual:.4f} USD and exceeded its reservation")


@dataclass(frozen=True)
class LedgerEntry:
    tier: str
    model: str
    usage: Usage


def matches(schema: dict, data: object) -> bool:
    """Schema: key -> type, list of allowed values, or [type] for a list of that type."""
    if not isinstance(data, dict) or set(data) != set(schema):
        return False
    for key, rule in schema.items():
        value = data[key]
        if isinstance(rule, type):
            ok = type(value) is rule or (rule is float and type(value) is int)
        elif len(rule) == 1 and isinstance(rule[0], type):
            ok = isinstance(value, list) and all(type(v) is rule[0] for v in value)
        else:
            ok = isinstance(value, str | int | float) and value in rule
        if not ok:
            return False
    return True


class Router:
    def __init__(
        self,
        *,
        small: ModelClient,
        strong: ModelClient,
        budget: Budget,
        max_attempts: int = 3,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.models = {"small": small, "strong": strong}
        self.budget, self.max_attempts, self.sleep = budget, max_attempts, sleep
        self.ledger: list[LedgerEntry] = []

    def call(self, tier: str, prompt: str, *, max_output_tokens: int, schema=None) -> Completion:
        """Run one completion on a tier. Every attempt is reserved, counted and billed."""
        if tier not in TIERS:
            raise ValueError(f"tier must be one of {TIERS}")
        model = self.models[tier]
        failure: Exception = ModelError("no attempt made")
        for attempt in range(self.max_attempts):
            reservation = self.budget.reserve(model.estimate(prompt, max_output_tokens))
            try:
                result = model.complete(prompt, max_output_tokens=max_output_tokens, schema=schema)
            except ModelError as exc:
                self.budget.settle(reservation, 0.0)
                failure = exc
                self.sleep(min(30.0, 2.0**attempt))
                continue
            self.ledger.append(LedgerEntry(tier, result.model, result.usage))
            self.budget.settle(reservation, result.usage.cost_usd)
            if schema is None or matches(schema, result.data):
                return result
            failure = ModelOutputError(f"{tier} model output did not match the schema")
        raise failure
