"""Build the ranking export from stored results. Text is made safe for spreadsheets."""

import csv
import io

from crawl.store import Store

FIELDS = (
    "rank",
    "repository",
    "score",
    "license",
    "maintenance",
    "adoption",
    "stack_fit",
    "missing_signals",
    "top_supported_claim",
    "evidence_id",
    "item_pointer",
    "origin",
)
FORMULA_START = ("=", "+", "-", "@")


def safe_cell(value) -> str:
    """Render one cell. Text a spreadsheet would evaluate gets a leading apostrophe."""
    if value is None:
        return ""
    if isinstance(value, bool | int):
        return str(value)
    if isinstance(value, float):
        return f"{value:.6f}".rstrip("0").rstrip(".") if value % 1 else str(int(value))
    text = str(value)
    if text[:1] in ("\t", "\r") or text.lstrip().startswith(FORMULA_START):
        return "'" + text
    return text


def ranking_csv(store: Store, run_id: str) -> bytes:
    """The run's ranking as CSV bytes, identical on every call for the same run."""
    run = store.conn.run
    scores: dict[str, dict[str, float]] = {}
    final: list[tuple[int, str, dict]] = []
    for name, kind, value, detail in run(
        "SELECT r.full_name, s.kind, s.value, s.detail FROM scores s "
        "JOIN repos r ON r.id = s.repo_id WHERE s.run_id = :r",
        r=run_id,
    ):
        scores.setdefault(name, {})[kind] = value
        if kind == "final":
            final.append((detail["position"], name, detail))
    claims = dict(
        run(
            "SELECT DISTINCT ON (r.full_name) r.full_name, c.text FROM claims c "
            "JOIN repos r ON r.id = c.repo_id WHERE c.run_id = :r AND c.verdict = 'supported' "
            "ORDER BY r.full_name, c.id",
            r=run_id,
        )
    )
    origins = dict(run("SELECT id, origin FROM evidence WHERE run_id = :r", r=run_id))
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(FIELDS)
    for rank, (_position, name, detail) in enumerate(sorted(final), start=1):
        parts = scores[name]
        row = [
            rank,
            name,
            parts.get("final"),
            parts.get("license"),
            parts.get("maintenance"),
            parts.get("adoption"),
            parts.get("stack_fit"),
            " ".join(detail["missing"]),
            claims.get(name),
            detail["evidence_id"],
            detail["pointer"],
            origins.get(detail["evidence_id"]),
        ]
        writer.writerow([safe_cell(cell) for cell in row])
    return out.getvalue().encode("utf-8")
