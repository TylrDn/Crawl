"""Offline mode: recorded GitHub responses and stand-in models.

The stand-ins are simple deterministic rules, not language models. They exist
so a whole job can be run and inspected without any network call or cost. Their
output says nothing about how a real model would judge a repository.
"""

import json
from pathlib import Path

from crawl.activities import Deps
from crawl.approval import CsvFileExporter
from crawl.blobs import LocalDiskBlobStore
from crawl.db import connect
from crawl.github import GitHubClient
from crawl.model import Budget, Completion, Router, Usage
from crawl.replay import recorded_transport


def lexical_judge(prompt: str) -> dict:
    """Stand-in entailment judge: supported only if the claim's longer words occur
    in the evidence. It exercises the plumbing; it is not evidence about any real model.
    """
    claim_text = prompt.split("<claim>")[1].split("</claim>")[0].casefold()
    evidence = prompt.split("</claim>")[1].casefold()
    words = [w.strip(".,:") for w in claim_text.split() if len(w.strip(".,:")) > 3]
    ok = all(w in evidence for w in words)
    return {"verdict": "supported" if ok else "unsupported", "reason": "lexical stand-in"}


def describing_model(prompt: str) -> dict:
    """Stand-in strong model. For a fit prompt it quotes the start of the first
    evidence block and scores by a keyword; for an entailment prompt it defers to
    lexical_judge. Deterministic, free, and not a claim about real model quality.
    """
    if "<claim>" in prompt:
        return lexical_judge(prompt)
    block = prompt.split("<evidence id=")[1]
    evidence_id = int(block.split('"')[1])
    text = block.split(">", 1)[1].split("</evidence>")[0]
    first = text.split("\n")[0].replace("&lt;", "<").replace("&gt;", ">")
    quote = first[:60]
    claims = [{"text": quote, "quotes": [{"evidence_id": evidence_id, "quote": quote}]}]
    return {"fit": 0.9 if "agent" in text.casefold() else 0.2, "claims": claims}


class StandInModel:
    """A ModelClient backed by a function. Costs nothing and calls nothing."""

    def __init__(self, name: str, respond) -> None:
        self.name, self.respond = name, respond

    def estimate(self, prompt: str, max_output_tokens: int) -> float:
        return 0.0

    def complete(self, prompt: str, *, max_output_tokens: int, schema=None) -> Completion:
        data = self.respond(prompt)
        usage = Usage(len(prompt.split()), min(max_output_tokens, 5), 0.0)
        return Completion(text=json.dumps(data), data=data, usage=usage, model=self.name)


class NoQuota:
    """Replayed responses need no rate limiting."""

    def acquire(self, key: str, **limits) -> float:
        return 0.0

    def block(self, key: str, seconds: float) -> None:
        pass


def capture_queries(capture: Path) -> list[str]:
    """The search queries a recording can answer, in recorded order."""
    index = json.loads((Path(capture) / "index.json").read_bytes())
    queries: list[str] = []
    for entry in index["entries"]:
        query = entry["request"]["q"]
        if entry["split"] != "edge" and entry["status"] == 200 and query not in queries:
            queries.append(query)
    return queries


def offline_deps(capture: Path, data_dir: Path, database: dict, budget_usd: float = 5.0) -> Deps:
    """Worker dependencies that replay `capture` and keep all output under `data_dir`."""
    queries = capture_queries(capture)

    def router(spent: float) -> Router:
        return Router(
            small=StandInModel("stand-in-small", lambda prompt: {"queries": queries}),
            strong=StandInModel("stand-in-strong", describing_model),
            budget=Budget(budget_usd, spent=spent),
        )

    return Deps(
        connect=lambda: connect(**database),
        blobs=LocalDiskBlobStore(Path(data_dir) / "blobs"),
        github=lambda: GitHubClient(transport=recorded_transport(Path(capture)), quota=NoQuota()),
        router=router,
        exporters={"csv": CsvFileExporter(Path(data_dir) / "exports")},
    )
