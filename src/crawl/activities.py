"""Activities: the only place a job touches the network, a model or the database.

Each is safe to retry. Evidence is idempotent by request key, a run is created
once per workflow id, and evaluation is persisted once with its summary.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from temporalio import activity
from temporalio.exceptions import ApplicationError

from crawl.agents import expand_goal
from crawl.blobs import BlobStore
from crawl.discover import candidates_for_run, discover
from crawl.evaluate import evaluate, persist
from crawl.github import GitHubClient
from crawl.manifest import build_manifest
from crawl.model import Router
from crawl.store import Store
from crawl.trace import span
from crawl.workflows import BatchRequest, EvaluateRequest


@dataclass
class Deps:
    """Everything an activity needs, built fresh per call where it is not thread-safe."""

    connect: Callable[[], object]  # a new database connection
    blobs: BlobStore
    github: Callable[[], GitHubClient]
    router: Callable[[float], Router]  # given what the run has already spent, in USD
    now: Callable[[], datetime] = lambda: datetime.now(UTC)


class Activities:
    def __init__(self, deps: Deps) -> None:
        self.deps = deps

    def all(self) -> list:
        return [self.create_run, self.expand_goal, self.discover_batch, self.evaluate_run]

    def _store(self) -> Store:
        return Store(self.deps.connect(), self.deps.blobs)

    @activity.defn(name="create_run")
    def create_run(self, goal: str, config_sha256: str, workflow_id: str) -> str:
        with span("job.create_run"):
            store = self._store()
            try:
                return store.create_run(goal, config_sha256, workflow_id=workflow_id)
            finally:
                store.conn.close()

    def _router(self, store: Store, run_id: str) -> Router:
        """A router whose budget already counts what this run spent in earlier steps."""
        spent = store.conn.run(
            "SELECT coalesce(sum(cost_usd), 0) FROM model_usage WHERE run_id = :r", r=run_id
        )[0][0]
        return self.deps.router(float(spent))

    @staticmethod
    def _record_usage(store: Store, run_id: str, router: Router) -> None:
        for entry in router.ledger:
            store.conn.run(
                "INSERT INTO model_usage (run_id, tier, model, input_tokens, output_tokens, "
                "cost_usd) VALUES (:r, :t, :m, :i, :o, :c)",
                r=run_id,
                t=entry.tier,
                m=entry.model,
                i=entry.usage.input_tokens,
                o=entry.usage.output_tokens,
                c=entry.usage.cost_usd,
            )
        router.ledger.clear()

    @activity.defn(name="expand_goal")
    def expand_goal(self, run_id: str, goal: str, max_queries: int) -> list[str]:
        with span("job.expand_goal", run_id=run_id):
            store = self._store()
            try:
                router = self._router(store, run_id)
                try:
                    return expand_goal(router, goal, max_queries)
                finally:
                    self._record_usage(store, run_id, router)  # failed calls cost money too
            finally:
                store.conn.close()

    @activity.defn(name="discover_batch")
    def discover_batch(self, request: BatchRequest) -> dict:
        with span("job.discover_batch", run_id=request.run_id):
            store = self._store()
            try:
                results = discover(
                    self.deps.github(),
                    store,
                    request.run_id,
                    request.queries,
                    origin=request.origin,
                    per_page=request.per_page,
                    max_pages=request.max_pages,
                    attempt=activity.info().attempt - 1,
                    now=self.deps.now,
                )
            finally:
                store.conn.close()
            limited = [r.search for r in results if r.search.stop_reason == "rate_limited"]
            if limited:
                wait = max(s.retry_after or 60.0 for s in limited)
                # The refusal is already stored as evidence. Ask the job to come back later.
                raise ApplicationError(
                    "search was rate limited",
                    type="RateLimited",
                    next_retry_delay=timedelta(seconds=wait),
                )
            return {"pages": sum(len(r.evidence_ids) for r in results)}

    @activity.defn(name="evaluate_run")
    def evaluate_run(self, request: EvaluateRequest) -> dict:
        with span("job.evaluate_run", run_id=request.run_id):
            store = self._store()
            try:
                saved = store.conn.run(
                    "SELECT manifest FROM run_manifest WHERE run_id = :r", r=request.run_id
                )
                if saved:  # a retry after the result was stored: do not pay or write twice
                    return saved[0][0]["summary"]
                router = self._router(store, request.run_id)
                as_of = self.deps.now()
                try:
                    evaluation = evaluate(
                        candidates_for_run(store, request.run_id),
                        store,
                        router,
                        goal=request.goal,
                        as_of=as_of,
                        shortlist_size=request.shortlist_size,
                    )
                finally:
                    self._record_usage(store, request.run_id, router)
                summary = {
                    "candidates": len(evaluation.ranked),
                    "claims": evaluation.metrics["judged_claims"],
                    "accepted": evaluation.metrics["accepted_results"],
                    "aborted": evaluation.aborted,
                    "spent_usd": evaluation.spent_usd,
                    "budget_alerts": list(router.budget.alerts),
                }
                manifest = build_manifest(
                    store,
                    request.run_id,
                    evaluation,
                    router,
                    as_of=as_of,
                    shortlist_size=request.shortlist_size,
                    summary=summary,
                )
                persist(store, request.run_id, evaluation, manifest=manifest)
                return summary
            finally:
                store.conn.close()
