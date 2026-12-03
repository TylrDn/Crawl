import asyncio
import hashlib
import json
import re
from datetime import UTC, datetime
from pathlib import Path

from fakes import FakeModel, describing_model
from test_workflow import env, params, start, with_worker  # noqa: F401 - env is a fixture
from worker_main import StallingQuota, recorded_deps

from crawl.discover import candidates_for_run, discover
from crawl.evaluate import evaluate
from crawl.github import GitHubClient
from crawl.manifest import code_identity, prompt_fingerprints, ranking_digest, reproduce
from crawl.model import Budget, Router
from crawl.replay import recorded_transport

ROOT = Path(__file__).resolve().parents[1]
RECORDED = ROOT / "tests/fixtures/github_search/2026-12-03"
AS_OF = datetime(2026, 12, 3, 12, 0, tzinfo=UTC)
HEX64 = re.compile(r"[0-9a-f]{64}")


def router():
    strong = FakeModel(describing_model, name="fake-strong")
    return Router(
        small=FakeModel(lambda p: {}), strong=strong, budget=Budget(100.0), sleep=lambda s: None
    )


def test_ranking_digest_depends_on_order_and_scores():
    a = ranking_digest([("o/a", 0.9), ("o/b", 0.5)])
    assert HEX64.fullmatch(a) and a == ranking_digest([("o/a", 0.9), ("o/b", 0.5)])
    assert a != ranking_digest([("o/b", 0.5), ("o/a", 0.9)])
    assert a != ranking_digest([("o/a", 0.9), ("o/b", 0.6)])
    assert ranking_digest([("o/a", None)]) != ranking_digest([("o/a", 0.0)])


def test_prompt_fingerprints_cover_every_prompt_and_are_stable():
    prints = prompt_fingerprints()
    assert set(prints) == {"expand_goal", "judge_fit", "entailment"}
    assert all(HEX64.fullmatch(v) for v in prints.values()) and prints == prompt_fingerprints()
    assert len(set(prints.values())) == 3


def test_code_identity_names_the_commit_and_the_lockfile():
    identity = code_identity(ROOT)
    assert re.fullmatch(r"[0-9a-f]{40}", identity["git_sha"])
    assert (
        identity["lockfile_sha256"] == hashlib.sha256((ROOT / "uv.lock").read_bytes()).hexdigest()
    )
    assert code_identity(ROOT / "does-not-exist") == {
        "git_sha": "unknown",
        "lockfile_sha256": "unknown",
    }


def test_two_runs_over_the_same_recorded_inputs_rank_identically(store):
    digests = []
    for _ in range(2):
        run_id = store.create_run("goal", "a" * 64)
        client = GitHubClient(transport=recorded_transport(RECORDED), quota=StallingQuota())
        discover(client, store, run_id, ["deep research agent"], origin="recorded", max_pages=2)
        result = evaluate(
            candidates_for_run(store, run_id), store, router(), goal="research agents", as_of=AS_OF
        )
        digests.append(ranking_digest([(r.full_name, r.score.value) for r in result.ranked]))
    assert digests[0] == digests[1]


def run_job(env, deps=None):  # noqa: F811
    async def body(client):
        return await (await start(client, env, params(queries=[]))).result()

    return asyncio.run(with_worker(env, deps or recorded_deps(env["blobs"]), body))


def test_a_job_records_a_manifest_that_identifies_code_inputs_models_and_ranking(env):  # noqa: F811
    result = run_job(env)
    ((manifest,),) = env["pg"].run("SELECT manifest FROM run_manifest")
    assert (
        manifest["schema_version"] == 1
        and manifest["summary"]["candidates"] == result["candidates"]
    )
    assert manifest["config_sha256"] == "a" * 64 and manifest["goal"] == "research agents"
    assert manifest["code"] == code_identity(ROOT)
    assert manifest["models"] == {"small": "fake-small", "strong": "fake-strong"}
    assert manifest["prompts"] == prompt_fingerprints()
    assert manifest["queries"] == ["deep research agent"]
    blobs = [r[0] for r in env["pg"].run("SELECT DISTINCT blob_sha256 FROM evidence ORDER BY 1")]
    assert manifest["inputs"] == blobs and manifest["origins"] == ["recorded"]
    assert HEX64.fullmatch(manifest["ranking_sha256"]) and manifest["shortlist_size"] == 10
    datetime.fromisoformat(manifest["as_of"])


def test_rerunning_a_manifest_reproduces_the_ranking_and_detects_a_difference(env, store):  # noqa: F811
    result = run_job(env)
    same = reproduce(store, result["run_id"], router())
    assert same.matches and same.recorded == same.recomputed
    ((manifest,),) = env["pg"].run("SELECT manifest FROM run_manifest")
    drifted = manifest | {"as_of": "2031-01-01T00:00:00+00:00"}  # scores depend on the date
    different = reproduce(store, result["run_id"], router(), manifest=drifted)
    assert not different.matches and different.recorded != different.recomputed


def test_model_cost_is_stored_per_run_and_carried_into_later_steps(env):  # noqa: F811
    seen = []
    base = recorded_deps(env["blobs"]).router

    def router_with_history(spent=0.0):
        seen.append(spent)
        return base(spent)

    result = run_job(env, recorded_deps(env["blobs"], router=router_with_history))
    pg = env["pg"]
    rows = pg.run("SELECT tier, model, cost_usd FROM model_usage ORDER BY id")
    assert rows[0][:2] == ["small", "fake-small"] and {r[0] for r in rows} == {"small", "strong"}
    total = pg.run("SELECT sum(cost_usd) FROM model_usage WHERE run_id = :r", r=result["run_id"])
    assert float(total[0][0]) == sum(float(r[2]) for r in rows) > 0
    expand_cost = float(rows[0][2])
    assert seen[0] == 0.0 and abs(seen[1] - expand_cost) < 1e-9  # evaluation starts from it
    assert abs(result["spent_usd"] - float(total[0][0])) < 1e-9


def test_budget_alerts_are_reported_with_the_run(env):  # noqa: F811
    def tight(spent=0.0):
        return Router(
            small=FakeModel(lambda p: {"queries": ["deep research agent"]}),
            strong=FakeModel(describing_model, name="fake-strong"),
            budget=Budget(0.6, spent=spent),
            sleep=lambda s: None,
        )

    result = run_job(env, recorded_deps(env["blobs"], router=tight))
    assert result["aborted"] == "budget"
    assert len(result["budget_alerts"]) == 1 and "run budget" in result["budget_alerts"][0]
    ((manifest,),) = env["pg"].run("SELECT manifest FROM run_manifest")
    assert json.dumps(manifest["summary"]["budget_alerts"]) == json.dumps(result["budget_alerts"])
