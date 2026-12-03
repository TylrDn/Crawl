"""A worker process for restart tests: recorded GitHub bytes and stand-in models only.

Usage: python worker_main.py <task-queue> <blob-dir> <stall-file>
While <stall-file> exists, the search quota makes discovery wait, so a test can
kill this process in the middle of an activity.
"""

import asyncio
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from fakes import FakeModel, describing_model
from temporalio.client import Client
from temporalio.worker import Worker

from crawl.activities import Activities, Deps
from crawl.blobs import LocalDiskBlobStore
from crawl.db import connect
from crawl.github import GitHubClient
from crawl.model import Budget, Router
from crawl.replay import recorded_transport
from crawl.workflows import DiscoveryWorkflow

RECORDED = Path(__file__).parent / "fixtures/github_search/2026-12-03"
TEMPORAL = "127.0.0.1:57233"


class StallingQuota:
    def __init__(self, stall: Path | None = None):
        self.stall = stall

    def acquire(self, key, **limits):
        while self.stall is not None and self.stall.exists():
            time.sleep(0.05)
        return 0.0

    def block(self, key, seconds):
        pass


def pg_connect():
    return connect(
        "127.0.0.1", 55432, "crawl_test", "crawl_test", os.environ["CRAWL_TEST_PASSWORD"]
    )


def recorded_deps(blob_dir: Path, stall: Path | None = None, **overrides) -> Deps:
    def router(spent: float = 0.0):
        return Router(
            small=FakeModel(lambda p: {"queries": ["deep research agent"]}),
            strong=FakeModel(describing_model, name="fake-strong"),
            budget=Budget(100.0, spent=spent),
            sleep=lambda s: None,
        )

    def github():
        return GitHubClient(transport=recorded_transport(RECORDED), quota=StallingQuota(stall))

    base = {
        "connect": pg_connect,
        "blobs": LocalDiskBlobStore(blob_dir),
        "github": github,
        "router": router,
    }
    return Deps(**(base | overrides))


async def main(queue: str, blob_dir: str, stall: str) -> None:
    client = await Client.connect(TEMPORAL, namespace="crawl-test")
    activities = Activities(recorded_deps(Path(blob_dir), Path(stall)))
    with ThreadPoolExecutor(max_workers=4) as pool:
        worker = Worker(
            client,
            task_queue=queue,
            workflows=[DiscoveryWorkflow],
            activities=activities.all(),
            activity_executor=pool,
        )
        await worker.run()


if __name__ == "__main__":
    asyncio.run(main(*sys.argv[1:4]))
