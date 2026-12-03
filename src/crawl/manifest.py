"""Run manifest: what code, inputs, models and prompts produced a ranking, so
the ranking can be recomputed from stored evidence and compared.
"""

import hashlib
import json
import subprocess
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from crawl.agents import expand_prompt, fit_prompt
from crawl.claims import Claim, Doc, Quote, entailment_prompt
from crawl.discover import candidates_for_run
from crawl.evaluate import Evaluation, evaluate
from crawl.model import Router
from crawl.store import Store

ROOT = Path(__file__).resolve().parents[2]


def ranking_digest(ranking: list[tuple[str, float | None]]) -> str:
    """SHA-256 of the ordered (repository, score) list."""
    rows = [[name, None if score is None else round(score, 12)] for name, score in ranking]
    return hashlib.sha256(json.dumps(rows, separators=(",", ":")).encode()).hexdigest()


def prompt_fingerprints() -> dict[str, str]:
    """Hash each prompt as rendered for fixed inputs; a wording change changes the hash."""
    at = datetime(2000, 1, 1, tzinfo=UTC)
    docs = {1: Doc(1, 1, "fixed evidence text for fingerprinting", at, True)}
    claim = Claim("o/r", "fixed claim", (Quote(1, "fixed evidence text"),))
    rendered = {
        "expand_goal": expand_prompt("fixed goal", 3),
        "judge_fit": fit_prompt("fixed goal", "o/r", docs),
        "entailment": entailment_prompt(claim, docs),
    }
    return {name: hashlib.sha256(text.encode()).hexdigest() for name, text in rendered.items()}


def code_identity(root: Path = ROOT) -> dict[str, str]:
    """Git commit and lockfile hash of the checkout, or 'unknown' outside one."""
    try:
        done = subprocess.run(
            ["git", "-C", str(root), "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        git_sha = done.stdout.strip() if done.returncode == 0 else "unknown"
    except (OSError, subprocess.SubprocessError):
        git_sha = "unknown"
    lock = root / "uv.lock"
    lock_sha = hashlib.sha256(lock.read_bytes()).hexdigest() if lock.is_file() else "unknown"
    return {"git_sha": git_sha, "lockfile_sha256": lock_sha}


def build_manifest(
    store: Store,
    run_id: str,
    evaluation: Evaluation,
    router: Router,
    *,
    as_of: datetime,
    shortlist_size: int,
    summary: dict,
) -> dict:
    run = store.conn.run
    ((goal, config_sha256),) = run("SELECT goal, config_sha256 FROM runs WHERE id = :r", r=run_id)
    observed = run(
        "SELECT request_key, blob_sha256, origin FROM evidence WHERE run_id = :r ORDER BY id",
        r=run_id,
    )
    queries: list[str] = []
    for key, _blob, _origin in observed:
        if key.startswith("search:"):
            query = key.removeprefix("search:").rsplit(":", 3)[0]
            if query not in queries:
                queries.append(query)
    return {
        "schema_version": 1,
        "goal": goal,
        "config_sha256": config_sha256,
        "code": code_identity(),
        "models": {tier: model.name for tier, model in router.models.items()},
        "prompts": prompt_fingerprints(),
        "queries": queries,
        "inputs": sorted({blob for _key, blob, _origin in observed if blob}),
        "origins": sorted({origin for _key, _blob, origin in observed}),
        "as_of": as_of.isoformat(),
        "shortlist_size": shortlist_size,
        "ranking_sha256": ranking_digest([(r.full_name, r.score.value) for r in evaluation.ranked]),
        "summary": summary,
    }


@dataclass(frozen=True)
class Reproduction:
    matches: bool
    recorded: str
    recomputed: str


def reproduce(
    store: Store, run_id: str, router: Router, manifest: dict | None = None
) -> Reproduction:
    """Recompute a run's ranking from its stored evidence and compare digests.

    The models must be the ones named in the manifest for the comparison to mean
    anything; with real providers a mismatch can also come from model drift.
    """
    if manifest is None:
        ((manifest,),) = store.conn.run(
            "SELECT manifest FROM run_manifest WHERE run_id = :r", r=run_id
        )
    again = evaluate(
        candidates_for_run(store, run_id),
        store,
        router,
        goal=manifest["goal"],
        as_of=datetime.fromisoformat(manifest["as_of"]),
        shortlist_size=manifest["shortlist_size"],
    )
    recomputed = ranking_digest([(r.full_name, r.score.value) for r in again.ranked])
    return Reproduction(
        recomputed == manifest["ranking_sha256"], manifest["ranking_sha256"], recomputed
    )
