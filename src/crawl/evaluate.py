"""Rank discovered candidates: structured signals for all, model judgment for a shortlist.

Nothing is discarded. A model's fit score counts only when at least one of its
claims is verified against stored evidence. A budget overrun stops model work
and keeps the structured ranking.
"""

import json
from dataclasses import dataclass, field
from datetime import datetime

from crawl.agents import judge_fit
from crawl.claims import Claim, Doc, Verdict, metrics, verify
from crawl.discover import Found
from crawl.model import BudgetExceeded, Router
from crawl.signals import Preferences, Score, combine, structured_signals
from crawl.store import Store


@dataclass
class Ranked:
    full_name: str
    query: str
    search_rank: int
    evidence_id: int
    pointer: str
    parts: dict[str, float | None]
    structured: Score
    score: Score
    fit: float | None = None
    claims: list[tuple[Claim, Verdict]] = field(default_factory=list)


@dataclass
class Evaluation:
    ranked: list[Ranked]
    shortlist: list[str]
    metrics: dict
    aborted: str | None
    spent_usd: float


def item_text(item: dict) -> str:
    """The repository's own words from a Search item, one JSON string value per line."""
    license_name = (item.get("license") or {}).get("name") if isinstance(item, dict) else None
    values = [item.get("description"), *(item.get("topics") or []), item.get("language")]
    return "\n".join(v for v in [*values, license_name] if isinstance(v, str) and v)


def _order(row: Ranked) -> tuple:
    return (-(row.structured.value or -1.0), row.search_rank, row.full_name.casefold())


def evaluate(
    candidates: list[Found],
    store: Store,
    router: Router,
    *,
    goal: str,
    as_of: datetime,
    shortlist_size: int = 10,
    prefs: Preferences = Preferences(),
) -> Evaluation:
    pages: dict[int, dict] = {}
    rows: dict[str, Ranked] = {}
    items: dict[str, dict] = {}
    for found in sorted(candidates, key=lambda c: c.rank):
        if found.full_name.casefold() in rows:
            continue  # seen under an earlier query; keep its best search position
        if found.evidence_id not in pages:
            pages[found.evidence_id] = json.loads(store.body(found.evidence_id))
        item = pages[found.evidence_id]["items"][int(found.pointer.split("/")[2])]
        parts = structured_signals(item, as_of.date(), prefs)
        score = combine(parts)
        key = found.full_name.casefold()
        items[key] = item
        rows[key] = Ranked(
            found.full_name, found.query, found.rank, found.evidence_id, found.pointer, parts,
            score, score,
        )  # fmt: skip
    ordered = sorted(rows.values(), key=_order)
    shortlist = ordered[:shortlist_size]
    aborted = None
    for row in shortlist:
        observed = store.evidence(row.evidence_id)
        text = item_text(items[row.full_name.casefold()])
        doc = Doc(row.evidence_id, observed.source_id, text, observed.fetched_at, primary=True)
        docs = {row.evidence_id: doc}
        try:
            judgment = judge_fit(router, goal, row.full_name, docs)
            for claim in judgment.claims:
                row.claims.append((claim, verify(claim, docs, router, as_of=as_of)))
        except BudgetExceeded:
            aborted = "budget"
            break
        if any(v.verdict == "supported" for _, v in row.claims):
            row.fit = judgment.fit
            row.score = combine(row.parts | {"stack_fit": row.fit})
    judged = sorted(shortlist, key=lambda r: (-(r.score.value or -1.0), _order(r)))
    verdicts = [v.verdict for row in shortlist for _, v in row.claims]
    accepted = sum(row.fit is not None for row in shortlist)
    return Evaluation(
        ranked=judged + ordered[shortlist_size:],
        shortlist=[row.full_name for row in shortlist],
        metrics=metrics(verdicts, accepted=accepted, spent_usd=router.budget.spent),
        aborted=aborted,
        spent_usd=router.budget.spent,
    )


def persist(
    store: Store, run_id: str, evaluation: Evaluation, manifest: dict | None = None
) -> bool:
    """Write scores, verified claims and the run manifest once. A replay returns False."""
    run = store.conn.run
    if run("SELECT 1 FROM scores WHERE run_id = :r LIMIT 1", r=run_id):
        return False
    run("BEGIN")
    try:
        if manifest is not None:
            run(
                "INSERT INTO run_manifest (run_id, manifest) VALUES (:r, CAST(:m AS jsonb))",
                r=run_id,
                m=json.dumps(manifest, sort_keys=True),
            )
        for position, row in enumerate(evaluation.ranked):
            repo_id = store.upsert_repo(row.full_name)
            final = {
                "missing": row.score.missing,
                "position": position,
                "evidence_id": row.evidence_id,
                "pointer": row.pointer,
                "query": row.query,
                "search_rank": row.search_rank,
            }
            kinds = {**row.parts, "stack_fit": row.fit, "final": row.score.value}
            for kind, value in kinds.items():
                if value is not None:
                    run(
                        "INSERT INTO scores (run_id, repo_id, kind, value, detail) "
                        "VALUES (:r, :p, :k, :v, CAST(:d AS jsonb))",
                        r=run_id,
                        p=repo_id,
                        k=kind,
                        v=value,
                        d=json.dumps(final if kind == "final" else {}),
                    )
            for claim, verdict in row.claims:
                claim_id = run(
                    "INSERT INTO claims (run_id, repo_id, text, verdict, reason) "
                    "VALUES (:r, :p, :t, :v, :w) RETURNING id",
                    r=run_id,
                    p=repo_id,
                    t=claim.text,
                    v=verdict.verdict,
                    w=f"tier {verdict.tier}: {verdict.reason}",
                )[0][0]
                for quote in {(q.evidence_id, q.text) for q in claim.quotes}:
                    if run("SELECT 1 FROM evidence WHERE id = :i", i=quote[0]):
                        run(
                            "INSERT INTO claim_evidence (claim_id, evidence_id, quote) "
                            "VALUES (:c, :e, :q)",
                            c=claim_id,
                            e=quote[0],
                            q=quote[1],
                        )
    except BaseException:
        run("ROLLBACK")
        raise
    run("COMMIT")
    return True
