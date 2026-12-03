"""Durable job tests against the disposable Temporal dev server and Postgres.

GitHub bytes are recorded or synthetic and models are stand-ins. The restart
test kills a real worker process; nothing here is a mock of Temporal itself.
"""

import asyncio
import os
import signal
import subprocess
import sys
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
import pytest
from conftest import unavailable
from temporalio.client import Client, WorkflowFailureError
from temporalio.exceptions import CancelledError
from temporalio.worker import Replayer, Worker
from worker_main import TEMPORAL, StallingQuota, recorded_deps

from crawl.activities import Activities
from crawl.db import migrate
from crawl.github import GitHubClient
from crawl.workflows import DiscoveryInput, DiscoveryWorkflow

QUERIES = ["deep research agent", "html to markdown llm"]
HERE = Path(__file__).parent


@pytest.fixture
def env(pg, tmp_path):
    """Migrated database, a unique task queue, and a helper to run things."""
    migrate(pg)
    try:
        asyncio.run(Client.connect(TEMPORAL, namespace="crawl-test"))
    except Exception as exc:  # noqa: BLE001
        unavailable(f"Temporal on {TEMPORAL}: {exc}")
    return {"pg": pg, "blobs": tmp_path / "blobs", "queue": f"q-{uuid.uuid4()}", "tmp": tmp_path}


def params(**kw):
    base = {"goal": "research agents", "config_sha256": "a" * 64, "queries": QUERIES}
    return DiscoveryInput(**(base | kw))


def count(pg, table, where=""):
    return pg.run(f"SELECT count(*) FROM {table} {where}")[0][0]


async def with_worker(env, deps, body):
    client = await Client.connect(TEMPORAL, namespace="crawl-test")
    with ThreadPoolExecutor(max_workers=4) as pool:
        worker = Worker(
            client,
            task_queue=env["queue"],
            workflows=[DiscoveryWorkflow],
            activities=Activities(deps).all(),
            activity_executor=pool,
        )
        async with worker:
            return await body(client)


def start(client, env, p, **kw):
    workflow_id = kw.pop("id", f"wf-{uuid.uuid4()}")
    return client.start_workflow(
        DiscoveryWorkflow.run, p, id=workflow_id, task_queue=env["queue"], **kw
    )


def test_happy_path_discovers_evaluates_and_records_one_run(env):
    async def body(client):
        handle = await start(client, env, params())
        return handle.id, await handle.result()

    workflow_id, result = asyncio.run(with_worker(env, recorded_deps(env["blobs"]), body))
    pg = env["pg"]
    assert result["status"] == "completed" and result["queries"] == 2
    assert pg.run("SELECT workflow_id FROM runs") == [[workflow_id]]
    assert count(pg, "evidence") == 2 and count(pg, "scores", "WHERE kind = 'final'") > 0
    assert result["candidates"] == count(pg, "repos") and result["claims"] == count(pg, "claims")


def test_goal_is_expanded_by_the_small_model_when_no_queries_are_given(env):
    async def body(client):
        return await (await start(client, env, params(queries=[]))).result()

    result = asyncio.run(with_worker(env, recorded_deps(env["blobs"]), body))
    assert result["status"] == "completed" and result["queries"] == 1  # the stand-in's one query


def test_a_failing_activity_is_retried_without_duplicate_output(env):
    failures = {"left": 2}
    recorded = recorded_deps(env["blobs"]).github

    def flaky_github():
        if failures["left"] > 0:
            failures["left"] -= 1
            raise ConnectionError("simulated outage before any request")
        return recorded()

    async def body(client):
        return await (await start(client, env, params())).result()

    deps = recorded_deps(env["blobs"], github=flaky_github)
    result = asyncio.run(with_worker(env, deps, body))
    assert result["status"] == "completed" and failures["left"] == 0
    assert count(env["pg"], "evidence") == 2 and count(env["pg"], "runs") == 1


def test_a_rate_limited_search_is_retried_later_and_both_observations_are_kept(env):
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(429, headers={"retry-after": "1"})
        body = {"total_count": 1, "incomplete_results": False, "items": [{"full_name": "o/a"}]}
        return httpx.Response(200, json=body)

    def github():
        return GitHubClient(transport=httpx.MockTransport(handler), quota=StallingQuota())

    async def body(client):
        p = params(queries=["x"], origin="synthetic")
        return await (await start(client, env, p)).result()

    result = asyncio.run(with_worker(env, recorded_deps(env["blobs"], github=github), body))
    assert result["status"] == "completed" and result["candidates"] == 1
    statuses = [row[0] for row in env["pg"].run("SELECT status FROM evidence ORDER BY id")]
    assert statuses == [429, 200]


def test_pause_holds_the_job_and_resume_finishes_it(env):
    async def body(client):
        handle = await start(client, env, params(), start_signal="pause")
        await asyncio.sleep(1.5)
        held = (await handle.query(DiscoveryWorkflow.status), count(env["pg"], "evidence"))
        await handle.signal(DiscoveryWorkflow.resume)
        return held, await handle.result()

    held, result = asyncio.run(with_worker(env, recorded_deps(env["blobs"]), body))
    assert held == ({"stage": "paused", "paused": True, "killed": False}, 0)
    assert result["status"] == "completed"


def test_kill_switch_stops_the_job_before_any_further_work(env):
    async def body(client):
        handle = await start(client, env, params(), start_signal="pause")
        await asyncio.sleep(1.0)
        await handle.signal(DiscoveryWorkflow.kill)
        return await handle.result()

    result = asyncio.run(with_worker(env, recorded_deps(env["blobs"]), body))
    assert result["status"] == "killed"
    assert count(env["pg"], "evidence") == 0 and count(env["pg"], "scores") == 0


def test_cancellation_ends_the_job_without_evaluating(env):
    async def body(client):
        handle = await start(client, env, params(), start_signal="pause")
        await asyncio.sleep(1.0)
        await handle.cancel()
        with pytest.raises(WorkflowFailureError) as failure:
            await handle.result()
        return failure.value

    failure = asyncio.run(with_worker(env, recorded_deps(env["blobs"]), body))
    assert isinstance(failure.cause, CancelledError)
    assert count(env["pg"], "scores") == 0


def test_large_runs_continue_as_new_and_keep_each_history_small(env):
    queries = QUERIES + ["zxqv-nonexistent-crawl-fixture-9f3a"]

    async def body(client):
        p = params(queries=queries, batch_size=1, batches_per_run=1)
        handle = await start(client, env, p)
        result = await handle.result()
        runs = [w async for w in client.list_workflows(f'WorkflowId = "{handle.id}"')]
        lengths = [w.history_length for w in runs]
        return result, lengths

    result, lengths = asyncio.run(with_worker(env, recorded_deps(env["blobs"]), body))
    assert result["status"] == "completed" and result["queries"] == 3
    assert count(env["pg"], "evidence") == 3 and count(env["pg"], "runs") == 1
    assert len(lengths) == 3 and max(lengths) < 40  # one batch per run keeps history bounded


def test_recorded_history_replays_deterministically(env):
    async def body(client):
        handle = await start(client, env, params())
        await handle.result()
        return await handle.fetch_history()

    history = asyncio.run(with_worker(env, recorded_deps(env["blobs"]), body))
    asyncio.run(Replayer(workflows=[DiscoveryWorkflow]).replay_workflow(history))


def test_budget_overrun_aborts_model_work_and_is_not_retried(env):
    from fakes import FakeModel, describing_model

    from crawl.model import Budget, Router

    strong = FakeModel(describing_model, name="fake-strong")

    def router(spent=0.0):
        return Router(
            small=FakeModel(lambda p: {}), strong=strong, budget=Budget(0.25), sleep=lambda s: None
        )

    async def body(client):
        return await (await start(client, env, params(shortlist_size=5))).result()

    result = asyncio.run(with_worker(env, recorded_deps(env["blobs"], router=router), body))
    assert result["status"] == "completed" and result["aborted"] == "budget"
    assert count(env["pg"], "scores", "WHERE kind = 'final'") == result["candidates"]
    assert len([p for p in strong.prompts if "<repository" in p]) < 5


def spawn_worker(env, stall):
    environment = os.environ | {"PYTHONPATH": str(HERE)}
    return subprocess.Popen(
        [sys.executable, str(HERE / "worker_main.py"), env["queue"], str(env["blobs"]), str(stall)],
        env=environment,
    )


def test_a_killed_worker_is_replaced_and_the_job_finishes_without_duplicates(env):
    stall = env["tmp"] / "stall"
    stall.touch()
    first = spawn_worker(env, stall)
    second = None

    async def body():
        nonlocal second
        client = await Client.connect(TEMPORAL, namespace="crawl-test")
        handle = await start(client, env, params(activity_timeout_seconds=4))
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:  # wait until discovery is actually running
            pending = (await handle.describe()).raw_description.pending_activities
            if any(p.activity_type.name == "discover_batch" for p in pending):
                break
            await asyncio.sleep(0.2)
        else:
            raise AssertionError("discovery never started on the first worker")
        await asyncio.sleep(0.5)
        first.send_signal(signal.SIGKILL)  # the worker dies mid-activity
        first.wait()
        stall.unlink()
        second = spawn_worker(env, stall)
        return await asyncio.wait_for(handle.result(), timeout=90)

    try:
        result = asyncio.run(body())
    finally:
        for process in (first, second):
            if process is not None and process.poll() is None:
                process.kill()
                process.wait()
    pg = env["pg"]
    assert result["status"] == "completed" and first.returncode == -signal.SIGKILL
    assert count(pg, "runs") == 1 and count(pg, "evidence") == 2
    assert count(pg, "scores", "WHERE kind = 'final'") == count(pg, "repos") == result["candidates"]
    assert count(pg, "claims") == result["claims"]


def test_the_job_runs_as_the_restricted_application_role(env):
    """A worker that can only INSERT and SELECT (no DDL, no UPDATE or DELETE) completes a job."""
    pg, password = env["pg"], os.environ["CRAWL_TEST_PASSWORD"]
    if not pg.run("SELECT 1 FROM pg_roles WHERE rolname = 'crawl_worker'"):
        pg.run("CREATE ROLE crawl_worker LOGIN")
    pg.run(f"ALTER ROLE crawl_worker PASSWORD '{password}'")
    pg.run("GRANT crawl_app TO crawl_worker")

    def as_worker():
        from crawl.db import connect

        return connect("127.0.0.1", 55432, "crawl_test", "crawl_worker", password)

    probe = as_worker()
    assert probe.run("SELECT current_user") == [["crawl_worker"]]
    with pytest.raises(Exception, match="permission denied"):
        probe.run("CREATE TABLE sneaky (id int)")
    probe.close()

    async def body(client):
        return await (await start(client, env, params())).result()

    deps = recorded_deps(env["blobs"], connect=as_worker)
    result = asyncio.run(with_worker(env, deps, body))
    assert result["status"] == "completed" and count(pg, "evidence") == 2
    assert count(pg, "claims") == result["claims"] > 0


def test_job_steps_are_traced_with_model_and_tool_calls_nested_inside(env):
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    from crawl import trace

    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    trace.configure(provider)
    try:

        async def body(client):
            return await (await start(client, env, params())).result()

        result = asyncio.run(with_worker(env, recorded_deps(env["blobs"]), body))
    finally:
        trace.configure(None)
    spans = exporter.get_finished_spans()
    by_id = {s.context.span_id: s for s in spans}
    steps = {s.name for s in spans if s.name.startswith("job.")}
    assert steps == {"job.create_run", "job.discover_batch", "job.evaluate_run"}
    for child, parent in (
        ("model.call", "job.evaluate_run"),
        ("tool.github.search", "job.discover_batch"),
    ):
        children = [s for s in spans if s.name == child]
        assert children and all(by_id[s.parent.span_id].name == parent for s in children)
    evaluate = next(s for s in spans if s.name == "job.evaluate_run")
    assert evaluate.attributes["run_id"] == result["run_id"]


# --- export behind the approval gate (M6) ---------------------------------------


def export_deps(env):
    from crawl.approval import CsvFileExporter

    return recorded_deps(env["blobs"], exporters={"csv": CsvFileExporter(env["tmp"] / "exports")})


def exported(env):
    directory = env["tmp"] / "exports"
    return sorted(p.name for p in directory.iterdir()) if directory.exists() else []


async def pending_export(handle):
    """Wait until the job is holding an export for approval; return what it is holding."""
    for _ in range(150):
        status = await handle.query(DiscoveryWorkflow.status)
        if status["stage"] == "awaiting approval":
            return status["export"]
        await asyncio.sleep(0.2)
    raise AssertionError(f"job never asked for approval: {status}")


def export_params(**kw):
    return params(export_kind="csv", export_destination="ranking.csv", **kw)


def audit(env):
    return [r[0] for r in env["pg"].run("SELECT event FROM audit_log ORDER BY id")]


def test_export_waits_for_approval_of_the_exact_payload_then_writes_it(env):
    import hashlib

    from crawl.workflows import ExportDecision

    async def body(client):
        handle = await start(client, env, export_params())
        pending = await pending_export(handle)
        before = exported(env)
        decision = ExportDecision(pending["action_id"], pending["payload_sha256"], "taylor")
        await handle.signal(DiscoveryWorkflow.approve, decision)
        return pending, before, await handle.result()

    pending, before, result = asyncio.run(with_worker(env, export_deps(env), body))
    assert before == [] and exported(env) == ["ranking.csv"]
    written = (env["tmp"] / "exports/ranking.csv").read_bytes()
    assert hashlib.sha256(written).hexdigest() == pending["payload_sha256"]
    assert written.startswith(b"rank,repository,score") and pending["rows"] == result["candidates"]
    assert result["export"]["status"] == "executed" and result["export"]["refused"] == 0
    assert audit(env) == ["export_requested", "export_approved", "export_executed"]
    approver = env["pg"].run("SELECT approver FROM approvals")
    assert approver == [["taylor"]]


def test_an_approval_for_another_payload_is_refused_and_the_job_keeps_waiting(env):
    from crawl.workflows import ExportDecision

    async def body(client):
        handle = await start(client, env, export_params())
        pending = await pending_export(handle)
        await handle.signal(
            DiscoveryWorkflow.approve, ExportDecision(pending["action_id"], "f" * 64, "mallory")
        )
        await asyncio.sleep(2.0)
        held = (exported(env), (await handle.query(DiscoveryWorkflow.status))["stage"])
        right = ExportDecision(pending["action_id"], pending["payload_sha256"], "taylor")
        await handle.signal(DiscoveryWorkflow.approve, right)
        return held, await handle.result()

    held, result = asyncio.run(with_worker(env, export_deps(env), body))
    assert held == ([], "awaiting approval")
    assert result["export"]["status"] == "executed" and result["export"]["refused"] == 1
    assert audit(env) == [
        "export_requested",
        "approval_refused",
        "export_approved",
        "export_executed",
    ]


def test_a_rejected_export_writes_nothing(env):
    from crawl.workflows import ExportDecision

    async def body(client):
        handle = await start(client, env, export_params())
        pending = await pending_export(handle)
        no = ExportDecision(pending["action_id"], pending["payload_sha256"], "taylor", "not now")
        await handle.signal(DiscoveryWorkflow.reject, no)
        return await handle.result()

    result = asyncio.run(with_worker(env, export_deps(env), body))
    assert result["status"] == "completed" and result["export"]["status"] == "rejected"
    assert exported(env) == [] and audit(env) == ["export_requested", "export_rejected"]


def test_an_expired_approval_is_refused_at_execution(env):
    from crawl.workflows import ExportDecision

    async def body(client):
        handle = await start(client, env, export_params(approval_ttl_seconds=0))
        pending = await pending_export(handle)
        ok = ExportDecision(pending["action_id"], pending["payload_sha256"], "taylor")
        await handle.signal(DiscoveryWorkflow.approve, ok)
        await asyncio.sleep(2.0)
        stage = (await handle.query(DiscoveryWorkflow.status))["stage"]
        await handle.signal(DiscoveryWorkflow.kill)
        return stage, await handle.result()

    stage, result = asyncio.run(with_worker(env, export_deps(env), body))
    assert stage == "awaiting approval" and result["status"] == "killed"
    assert exported(env) == [] and "export_refused" in audit(env)


def test_the_kill_switch_ends_a_job_that_is_waiting_for_approval(env):
    async def body(client):
        handle = await start(client, env, export_params())
        await pending_export(handle)
        await handle.signal(DiscoveryWorkflow.kill)
        return await handle.result()

    result = asyncio.run(with_worker(env, export_deps(env), body))
    assert result["status"] == "killed" and exported(env) == []
    assert audit(env) == ["export_requested"]


def test_an_export_nobody_approves_times_out_unwritten(env):
    async def body(client):
        handle = await start(client, env, export_params(approval_wait_seconds=2))
        return await handle.result()

    result = asyncio.run(with_worker(env, export_deps(env), body))
    assert result["status"] == "completed" and result["export"]["status"] == "timed_out"
    assert exported(env) == []


def test_an_export_kind_with_no_exporter_fails_the_job_instead_of_guessing(env):
    async def body(client):
        handle = await start(client, env, params(export_kind="sheets", export_destination="x"))
        with pytest.raises(WorkflowFailureError):
            await handle.result()

    asyncio.run(with_worker(env, export_deps(env), body))
    assert audit(env) == [] and exported(env) == []
