"""The command-line entry point, run as real processes against the disposable services.

Everything is offline: recorded GitHub responses and stand-in models. The
commands refuse to do anything else.
"""

import csv
import hashlib
import io
import json
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path

import pytest

from crawl.jobs import capture_queries, main, parse_database_url

ROOT = Path(__file__).resolve().parents[1]
RECORDED = ROOT / "tests/fixtures/github_search/2026-12-03"


def test_database_url_is_parsed_and_rejects_other_schemes():
    assert parse_database_url("postgresql://u:p%40ss@db.example:6543/crawl") == {
        "host": "db.example",
        "port": 6543,
        "database": "crawl",
        "user": "u",
        "password": "p@ss",
    }
    for bad in ("mysql://u:p@h/db", "postgresql://h/db", "nonsense"):
        with pytest.raises(ValueError):
            parse_database_url(bad)


def test_capture_queries_lists_what_was_recorded_without_edge_cases():
    queries = capture_queries(RECORDED)
    assert "deep research agent" in queries and "web crawler language:python" in queries
    assert len(queries) == 8 and "crawler" not in queries
    assert not any("nonexistent" in q for q in queries)


def run_main(*argv):
    with pytest.raises(SystemExit) as exit_info:
        main(list(argv))
    return exit_info.value.code


def test_worker_refuses_to_start_without_a_recording(capsys):
    assert run_main("worker") == 2
    assert "--offline-capture" in capsys.readouterr().err


def test_start_refuses_a_query_that_was_not_recorded(capsys):
    code = run_main(
        "start", "--goal", "g", "--offline-capture", str(RECORDED), "--query", "never recorded"
    )
    assert code == 2
    assert "not in the recording" in capsys.readouterr().err


def cli(env, *argv, check=True):
    done = subprocess.run(
        [sys.executable, "-m", "crawl.jobs", *argv],
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    if check and done.returncode != 0:
        raise AssertionError(f"crawl.jobs {argv} failed: {done.stderr[-600:]}")
    return done


def test_a_job_runs_from_the_command_line_and_exports_only_after_approval(pg, tmp_path):
    from conftest import unavailable

    password = os.environ["CRAWL_TEST_PASSWORD"]
    queue = f"cli-{uuid.uuid4()}"
    data = tmp_path / "data"
    env = os.environ | {
        "CRAWL_DATABASE_URL": f"postgresql://crawl_test:{password}@127.0.0.1:55432/crawl_test",
        "CRAWL_TEMPORAL_ADDRESS": "127.0.0.1:57233",
        "CRAWL_TEMPORAL_NAMESPACE": "crawl-test",
    }
    common = ["--task-queue", queue]
    assert "0001_init" in cli(env, "migrate").stdout
    assert cli(env, "migrate").stdout.strip() == "Database is up to date."
    worker = subprocess.Popen(
        [sys.executable, "-m", "crawl.jobs", "worker", "--offline-capture", str(RECORDED),
         "--data-dir", str(data), *common],
        env=env, stderr=subprocess.PIPE, text=True,
    )  # fmt: skip
    try:
        started = cli(
            env, "start", "--goal", "research agents", "--offline-capture", str(RECORDED),
            "--query", "deep research agent", "--export", "ranking.csv", *common, check=False,
        )  # fmt: skip
        if started.returncode != 0 and "Temporal" in started.stderr:
            unavailable(started.stderr.strip())
        job = json.loads(started.stdout)["workflow_id"]

        for _ in range(150):
            status = json.loads(cli(env, "status", job).stdout)
            if status["stage"] == "awaiting approval":
                break
            time.sleep(0.2)
        else:
            raise AssertionError(f"never asked for approval: {status}")
        pending = status["export"]
        assert not (data / "exports").exists()

        payload = cli(env, "payload", job, "--data-dir", str(data)).stdout.encode()
        assert hashlib.sha256(payload).hexdigest() == pending["payload_sha256"]
        rows = list(csv.DictReader(io.StringIO(payload.decode())))
        assert len(rows) == pending["rows"] and rows[0]["origin"] == "recorded"

        refused = cli(
            env, "approve", job, "--approver", "taylor", "--payload-sha256", "0" * 64, check=False
        )
        assert refused.returncode == 2 and "does not match" in refused.stderr
        cli(
            env,
            "approve",
            job,
            "--approver",
            "taylor",
            "--payload-sha256",
            pending["payload_sha256"],
        )
        result = json.loads(cli(env, "result", job).stdout)
    finally:
        worker.terminate()
        worker.wait(timeout=20)

    assert result["status"] == "completed" and result["export"]["status"] == "executed"
    assert (data / "exports/ranking.csv").read_bytes() == payload
    ((manifest,),) = pg.run("SELECT manifest FROM run_manifest")
    assert manifest["models"] == {"small": "stand-in-small", "strong": "stand-in-strong"}
    assert manifest["origins"] == ["recorded"]
    assert pg.run("SELECT approver FROM approvals") == [["taylor"]]
    spans = [json.loads(line)["name"] for line in (data / "trace.jsonl").read_text().splitlines()]
    assert "job.evaluate_run" in spans and "model.call" in spans
