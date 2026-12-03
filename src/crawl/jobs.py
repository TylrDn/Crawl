"""Run and steer discovery jobs from the command line. Offline only.

A job replays recorded GitHub responses and uses stand-in models. There is no
live mode: no model adapter exists, and nothing here can reach GitHub.

    crawl-job migrate
    crawl-job worker --offline-capture DIR          # leave running
    crawl-job start --goal TEXT --offline-capture DIR [--query Q] [--export NAME.csv]
    crawl-job status ID | payload ID | result ID
    crawl-job approve ID --approver NAME --payload-sha256 HASH
    crawl-job reject ID --approver NAME [--reason TEXT]
    crawl-job pause ID | resume ID | kill ID

Settings come from the environment: CRAWL_DATABASE_URL (postgresql://…),
CRAWL_TEMPORAL_ADDRESS (default 127.0.0.1:7233), CRAWL_TEMPORAL_NAMESPACE
(default "default").
"""

import argparse
import asyncio
import hashlib
import json
import os
import signal
import sys
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import unquote, urlsplit

from temporalio.client import Client
from temporalio.worker import Worker

from crawl import trace
from crawl.activities import Activities
from crawl.blobs import LocalDiskBlobStore
from crawl.db import connect, migrate
from crawl.offline import capture_queries, offline_deps
from crawl.workflows import DiscoveryInput, DiscoveryWorkflow, ExportDecision

__all__ = ["capture_queries", "main", "parse_database_url"]
DEFAULT_DATA = Path("data/jobs")


class UsageError(Exception):
    """The command cannot proceed as asked. Shown to the person and exits with 2."""


def parse_database_url(url: str) -> dict:
    parts = urlsplit(url)
    if parts.scheme != "postgresql" or not parts.hostname or not parts.username:
        raise ValueError("database URL must look like postgresql://user:password@host:port/name")
    return {
        "host": parts.hostname,
        "port": parts.port or 5432,
        "database": parts.path.lstrip("/"),
        "user": unquote(parts.username),
        "password": unquote(parts.password or ""),
    }


def _database() -> dict:
    url = os.environ.get("CRAWL_DATABASE_URL")
    if not url:
        raise UsageError(
            "set CRAWL_DATABASE_URL, e.g. postgresql://user:password@127.0.0.1:55432/db"
        )
    try:
        return parse_database_url(url)
    except ValueError as exc:
        raise UsageError(str(exc)) from None


async def _client() -> Client:
    address = os.environ.get("CRAWL_TEMPORAL_ADDRESS", "127.0.0.1:7233")
    namespace = os.environ.get("CRAWL_TEMPORAL_NAMESPACE", "default")
    try:
        return await Client.connect(address, namespace=namespace)
    except Exception as exc:  # noqa: BLE001 - any failure here means the server is unreachable
        raise UsageError(f"Temporal at {address} is unreachable: {type(exc).__name__}") from None


def _print(value) -> None:
    print(json.dumps(value, indent=2, sort_keys=True))


def cmd_migrate(args) -> None:
    conn = connect(**_database())
    try:
        applied = migrate(conn)
    finally:
        conn.close()
    print("Applied: " + ", ".join(applied) if applied else "Database is up to date.")


async def cmd_worker(args) -> None:
    deps = offline_deps(args.offline_capture, args.data_dir, _database(), args.budget_usd)
    args.data_dir.mkdir(parents=True, exist_ok=True)
    trace.configure(trace.local_provider(args.data_dir / "trace.jsonl"))
    client = await _client()
    stop = asyncio.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        asyncio.get_running_loop().add_signal_handler(sig, stop.set)
    with ThreadPoolExecutor(max_workers=4) as pool:
        worker = Worker(
            client,
            task_queue=args.task_queue,
            workflows=[DiscoveryWorkflow],
            activities=Activities(deps).all(),
            activity_executor=pool,
        )
        async with worker:
            print(
                f"Offline worker on queue {args.task_queue!r}: replaying {args.offline_capture}, "
                f"stand-in models, output under {args.data_dir}. Ctrl-C to stop.",
                file=sys.stderr,
                flush=True,
            )
            await stop.wait()


async def cmd_start(args) -> None:
    recorded = capture_queries(args.offline_capture)
    queries = args.query or recorded
    missing = [q for q in queries if q not in recorded]
    if missing:
        raise UsageError(f"not in the recording: {missing}. Recorded queries: {recorded}")
    if args.export and not args.export.endswith(".csv"):
        raise UsageError("--export takes a .csv file name")
    settings = {"goal": args.goal, "queries": queries, "max_pages": args.max_pages}
    params = DiscoveryInput(
        goal=args.goal,
        config_sha256=hashlib.sha256(json.dumps(settings, sort_keys=True).encode()).hexdigest(),
        queries=queries,
        max_pages=args.max_pages,
        shortlist_size=args.shortlist,
        origin="recorded",
        export_kind="csv" if args.export else "",
        export_destination=args.export or "",
    )
    client = await _client()
    handle = await client.start_workflow(
        DiscoveryWorkflow.run, params, id=f"crawl-{uuid.uuid4()}", task_queue=args.task_queue
    )
    _print({"workflow_id": handle.id, "queries": queries, "export": args.export})


async def _status(args) -> tuple:
    handle = (await _client()).get_workflow_handle(args.id)
    return handle, await handle.query(DiscoveryWorkflow.status)


def _pending(status: dict) -> dict:
    if status.get("stage") != "awaiting approval":
        raise UsageError(f"job is not waiting for approval (stage: {status.get('stage')})")
    return status["export"]


async def cmd_status(args) -> None:
    _print((await _status(args))[1])


async def cmd_payload(args) -> None:
    """Print the exact bytes awaiting approval, so they can be read before deciding."""
    pending = _pending((await _status(args))[1])
    blobs = LocalDiskBlobStore(args.data_dir / "blobs")
    sys.stdout.write(blobs.get(pending["payload_sha256"]).decode("utf-8"))


async def cmd_approve(args) -> None:
    handle, status = await _status(args)
    pending = _pending(status)
    if args.payload_sha256 != pending["payload_sha256"]:
        raise UsageError("that hash does not match the pending payload; run `payload` and re-check")
    decision = ExportDecision(pending["action_id"], args.payload_sha256, args.approver)
    await handle.signal(DiscoveryWorkflow.approve, decision)
    _print({"approved": pending["action_id"], "by": args.approver})


async def cmd_reject(args) -> None:
    handle, status = await _status(args)
    pending = _pending(status)
    decision = ExportDecision(
        pending["action_id"], pending["payload_sha256"], args.approver, args.reason
    )
    await handle.signal(DiscoveryWorkflow.reject, decision)
    _print({"rejected": pending["action_id"], "by": args.approver})


async def cmd_signal(args) -> None:
    handle = (await _client()).get_workflow_handle(args.id)
    await handle.signal(args.command)
    _print({"sent": args.command, "to": args.id})


async def cmd_result(args) -> None:
    _print(await (await _client()).get_workflow_handle(args.id).result())


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="crawl-job", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    commands = parser.add_subparsers(dest="command", required=True)

    def add(name, handler, **kw):
        sub = commands.add_parser(name, **kw)
        sub.set_defaults(handler=handler)
        return sub

    def queue(sub):
        sub.add_argument("--task-queue", default="crawl")

    def data(sub):
        sub.add_argument("--data-dir", type=Path, default=DEFAULT_DATA)

    add("migrate", cmd_migrate, help="apply database migrations")
    worker = add("worker", cmd_worker, help="run an offline worker until stopped")
    worker.add_argument("--offline-capture", type=Path, required=True, help="recorded responses")
    worker.add_argument("--budget-usd", type=float, default=5.0)
    queue(worker)
    data(worker)
    start = add("start", cmd_start, help="start a job over recorded responses")
    start.add_argument("--goal", required=True)
    start.add_argument("--offline-capture", type=Path, required=True)
    start.add_argument("--query", action="append", help="repeatable; default: every recorded query")
    start.add_argument("--export", help="CSV file name to export after approval")
    start.add_argument("--max-pages", type=int, default=1)
    start.add_argument("--shortlist", type=int, default=10)
    queue(start)
    for name, handler in (("status", cmd_status), ("result", cmd_result)):
        add(name, handler).add_argument("id")
    payload = add("payload", cmd_payload, help="print the export awaiting approval")
    payload.add_argument("id")
    data(payload)
    approve = add("approve", cmd_approve, help="approve the pending export by its exact hash")
    approve.add_argument("id")
    approve.add_argument("--approver", required=True)
    approve.add_argument("--payload-sha256", required=True)
    reject = add("reject", cmd_reject)
    reject.add_argument("id")
    reject.add_argument("--approver", required=True)
    reject.add_argument("--reason", default="")
    for name in ("pause", "resume", "kill"):
        add(name, cmd_signal).add_argument("id")
    return parser


def main(argv: list[str] | None = None) -> None:
    parser = _parser()
    args = parser.parse_args(argv)
    try:
        outcome = args.handler(args)
        if asyncio.iscoroutine(outcome):
            asyncio.run(outcome)
    except UsageError as problem:
        parser.exit(2, f"crawl-job: {problem}\n")
    sys.exit(0)


if __name__ == "__main__":
    main()
