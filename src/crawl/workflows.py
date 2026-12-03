"""Durable discovery job. Workflow code is deterministic: every network, model
and database action happens in an activity, addressed by name. Only small
values cross the workflow boundary; candidates and evidence stay in Postgres.
"""

from dataclasses import dataclass, field
from datetime import timedelta

from temporalio import workflow
from temporalio.common import RetryPolicy


@dataclass
class DiscoveryInput:
    goal: str
    config_sha256: str
    queries: list[str] = field(default_factory=list)  # empty: ask the small model
    max_queries: int = 12
    per_page: int = 30
    max_pages: int = 1
    batch_size: int = 4
    batches_per_run: int = 5  # then continue-as-new, so history stays bounded
    shortlist_size: int = 10
    origin: str = "recorded"  # live | recorded | synthetic, stored with every observation
    activity_timeout_seconds: int = 300
    # Carried across continue-as-new; callers leave these empty.
    run_id: str = ""
    root_id: str = ""
    total_queries: int = 0
    expanded: bool = False


@dataclass
class BatchRequest:
    run_id: str
    queries: list[str]
    per_page: int
    max_pages: int
    origin: str


@dataclass
class EvaluateRequest:
    run_id: str
    goal: str
    shortlist_size: int


@workflow.defn
class DiscoveryWorkflow:
    def __init__(self) -> None:
        self._paused = False
        self._killed = False
        self._stage = "starting"

    @workflow.signal
    def pause(self) -> None:
        self._paused = True

    @workflow.signal
    def resume(self) -> None:
        self._paused = False

    @workflow.signal
    def kill(self) -> None:
        """Kill switch: finish as 'killed' before starting any further step."""
        self._killed = True

    @workflow.query
    def status(self) -> dict:
        stage = "paused" if self._paused and not self._killed else self._stage
        return {"stage": stage, "paused": self._paused, "killed": self._killed}

    async def _go(self, stage: str) -> bool:
        """Wait while paused. Return False if the job was killed."""
        await workflow.wait_condition(lambda: self._killed or not self._paused)
        self._stage = "killed" if self._killed else stage
        return not self._killed

    @workflow.run
    async def run(self, p: DiscoveryInput) -> dict:
        options = {
            "start_to_close_timeout": timedelta(seconds=p.activity_timeout_seconds),
            "retry_policy": RetryPolicy(
                initial_interval=timedelta(seconds=1),
                backoff_coefficient=2.0,
                maximum_interval=timedelta(minutes=10),
                maximum_attempts=6,
                non_retryable_error_types=["ValueError", "EvidenceConflict"],
            ),
        }
        killed = {"status": "killed", "run_id": p.run_id}
        if not await self._go("creating run"):
            return killed
        if not p.run_id:
            p.root_id = workflow.info().workflow_id
            p.run_id = await workflow.execute_activity(
                "create_run", args=[p.goal, p.config_sha256, p.root_id], **options
            )
            killed["run_id"] = p.run_id
        if not p.queries and not p.expanded:
            if not await self._go("expanding goal"):
                return killed
            p.queries = await workflow.execute_activity(
                "expand_goal", args=[p.run_id, p.goal, p.max_queries], **options
            )
            p.expanded = True
        p.total_queries = p.total_queries or len(p.queries)
        for _ in range(p.batches_per_run):
            if not p.queries:
                break
            if not await self._go("discovering"):
                return killed
            batch, p.queries = p.queries[: p.batch_size], p.queries[p.batch_size :]
            request = BatchRequest(p.run_id, batch, p.per_page, p.max_pages, p.origin)
            await workflow.execute_activity("discover_batch", request, **options)
        if p.queries:
            workflow.continue_as_new(p)
        if not await self._go("evaluating"):
            return killed
        request = EvaluateRequest(p.run_id, p.goal, p.shortlist_size)
        summary = await workflow.execute_activity("evaluate_run", request, **options)
        self._stage = "completed"
        return {"status": "completed", "run_id": p.run_id, "queries": p.total_queries, **summary}
