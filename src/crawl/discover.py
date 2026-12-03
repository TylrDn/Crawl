"""Candidate discovery: run searches and keep every response as evidence."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from urllib.parse import urlencode

from crawl.github import API, GitHubClient, RequestBudget, SearchRun
from crawl.store import Store


@dataclass(frozen=True)
class Found:
    full_name: str
    query: str
    rank: int
    evidence_id: int
    pointer: str


@dataclass
class Discovery:
    query: str
    search: SearchRun
    evidence_ids: list[int]
    candidates: list[Found]


def discover(
    client: GitHubClient,
    store: Store,
    run_id: str,
    queries: list[str],
    *,
    origin: str,
    per_page: int = 30,
    max_pages: int = 1,
    budget: RequestBudget | None = None,
    attempt: int = 0,
    now: datetime | Callable[[], datetime] = lambda: datetime.now(UTC),
) -> list[Discovery]:
    """Search each query. `origin` says where the bytes come from (live,
    recorded or synthetic) and is stored with every observation. A retry after
    a refusal passes a higher `attempt` so both observations are kept.
    """
    results = []
    for query in queries:
        search = client.search_repositories(
            query, per_page=per_page, max_pages=max_pages, budget=budget
        )
        fetched_at = now() if callable(now) else now

        def key(page: int) -> str:
            return f"search:{query}:{per_page}:p{page}:a{attempt}"

        def url(page: int) -> str:
            params = urlencode({"q": query, "per_page": per_page, "page": page})
            return f"{API}/search/repositories?{params}"

        ids = [
            store.record(
                run_id,
                url(page.number),
                key(page.number),
                fetched_at=fetched_at,
                status=page.status,
                headers=page.headers,
                body=page.body,
                origin=origin,
            )
            for page in search.pages
        ]
        unsent = search.stop_reason in ("rate_limited", "request_budget")
        if unsent and (not search.pages or search.pages[-1].status == 200):
            # The next page was never requested. Record why, so the gap is visible.
            page = len(search.pages) + 1
            reason = f"{search.stop_reason}: not requested"
            if search.retry_after is not None:
                reason += f"; retry after {search.retry_after:g} s"
            ids.append(
                store.record(
                    run_id,
                    url(page),
                    key(page),
                    fetched_at=fetched_at,
                    status=None,
                    headers={},
                    refusal=reason,
                    origin=origin,
                )
            )
        candidates = [
            Found(c.full_name, query, c.rank, ids[c.page_index], c.pointer)
            for c in search.candidates
        ]
        results.append(Discovery(query, search, ids, candidates))
    return results
