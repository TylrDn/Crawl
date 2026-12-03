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
    export_kind: str = ""  # empty: no export; otherwise an exporter the worker has
    export_destination: str = ""
    approval_ttl_seconds: int = 3600  # how long an approval stays usable
    approval_wait_seconds: int = 7 * 24 * 3600  # then the export is abandoned unwritten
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


@dataclass
class ExportRequest:
    run_id: str
    kind: str
    destination: str


@dataclass
class ExportDecision:
    """A person's answer about one pending export, bound to its payload hash."""

    action_id: int
    payload_sha256: str
    approver: str
    reason: str = ""


@workflow.defn
class DiscoveryWorkflow:
    def __init__(self) -> None:
        self._paused = False
        self._killed = False
        self._stage = "starting"
        self._export: dict | None = None
        self._decisions: list[tuple[str, ExportDecision]] = []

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

    @workflow.signal
    def approve(self, decision: ExportDecision) -> None:
        self._decisions.append(("approve", decision))

    @workflow.signal
    def reject(self, decision: ExportDecision) -> None:
        self._decisions.append(("reject", decision))

    @workflow.query
    def status(self) -> dict:
        stage = "paused" if self._paused and not self._killed else self._stage
        status = {"stage": stage, "paused": self._paused, "killed": self._killed}
        if self._export is not None:
            status["export"] = self._export
        return status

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
                # LookupError: a request the recording cannot answer will never succeed.
                non_retryable_error_types=["ValueError", "EvidenceConflict", "LookupError"],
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
        result = {"status": "completed", "run_id": p.run_id, "queries": p.total_queries, **summary}
        if p.export_kind:
            export = await self._export_with_approval(p, options)
            if export is None:
                return killed
            result["export"] = export
        self._stage = "completed"
        return result

    async def _export_with_approval(self, p: DiscoveryInput, options: dict) -> dict | None:
        """Queue the export, then write it only on an approval of its exact payload.

        Returns the export outcome, or None if the job was killed while waiting.
        """
        request = ExportRequest(p.run_id, p.export_kind, p.export_destination)
        pending = await workflow.execute_activity("request_export", request, **options)
        self._export = pending
        self._stage = "awaiting approval"
        outcome = {**pending, "status": "pending", "refused": 0, "receipt": None}
        deadline = workflow.now() + timedelta(seconds=p.approval_wait_seconds)
        while True:
            remaining = (deadline - workflow.now()).total_seconds()
            if remaining <= 0:
                return outcome | {"status": "timed_out"}
            try:
                await workflow.wait_condition(
                    lambda: self._killed or bool(self._decisions), timeout=remaining
                )
            except TimeoutError:
                return outcome | {"status": "timed_out"}
            if self._killed:
                self._stage = "killed"
                return None
            verb, decision = self._decisions.pop(0)
            if decision.action_id != pending["action_id"]:
                outcome["refused"] += 1
                continue
            if verb == "reject":
                args = [decision.action_id, decision.approver, decision.reason]
                await workflow.execute_activity("reject_export", args=args, **options)
                return outcome | {"status": "rejected"}
            args = [decision.action_id, decision.payload_sha256, decision.approver]
            approved = await workflow.execute_activity(
                "approve_export", args=[*args, p.approval_ttl_seconds], **options
            )
            if approved["ok"]:
                done = await workflow.execute_activity(
                    "execute_export", args=[decision.action_id], **options
                )
                if done["ok"]:
                    status = "executed" if done["confirmed"] else "executed_unconfirmed"
                    return outcome | {"status": status, "receipt": done["receipt"]}
            outcome["refused"] += 1
