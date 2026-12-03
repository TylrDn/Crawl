"""GitHub REST client: Search discovery with honest coverage, and conditional GETs.

Search never implies exhaustive results: every run reports what was observed,
what GitHub said exists, and why it stopped. Rate limits are shared through the
quota object and server instructions always win over configured limits.
"""

import json
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field

import httpx

from crawl.trace import span

API = "https://api.github.com"
API_RESULT_LIMIT = 1000  # Search serves only the first 1000 results
REPO_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9_.-]+")
NEXT_LINK = re.compile(r'<[^>]+>;\s*rel="next"')
SECONDARY_LIMIT_WAIT = 60.0


class RequestBudget:
    """Cap on API requests for one run, shared across queries."""

    def __init__(self, max_requests: int) -> None:
        self.remaining = max_requests

    def take(self) -> bool:
        if self.remaining <= 0:
            return False
        self.remaining -= 1
        return True


@dataclass(frozen=True)
class Page:
    number: int
    status: int
    headers: dict[str, str]
    body: bytes = field(repr=False)


@dataclass(frozen=True)
class Candidate:
    full_name: str
    rank: int  # 1-based position in GitHub's own order for this query
    page_index: int
    pointer: str  # JSON Pointer into that page's body


@dataclass
class SearchRun:
    query: str
    per_page: int
    pages: list[Page] = field(default_factory=list)
    candidates: list[Candidate] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    duplicates: int = 0
    reported_total: int | None = None
    incomplete: bool = False
    stop_reason: str = ""
    retry_after: float | None = None

    @property
    def coverage(self) -> dict:
        total = self.reported_total
        return {
            "observed": len(self.candidates) + self.duplicates,
            "reported_total": total,
            "incomplete_results": self.incomplete,
            "truncated": self.incomplete or (total or 0) > len(self.candidates) + self.duplicates,
            "beyond_api_limit": (total or 0) > API_RESULT_LIMIT,
            "duplicates": self.duplicates,
            "skipped": len(self.skipped),
        }


@dataclass(frozen=True)
class ApiResponse:
    outcome: str  # ok | not_modified | deferred | error
    status: int | None
    headers: dict[str, str]
    body: bytes = field(repr=False)
    retry_after: float | None = None


@dataclass(frozen=True)
class ParsedPage:
    total: int
    incomplete: bool
    names: list[tuple[int, str]]  # (item index, full_name) for well-formed items
    skipped: list[str]


def parse_search_page(body: bytes) -> ParsedPage | None:
    """Read one Search response body; None if it is not a usable search page."""
    try:
        payload = json.loads(body)
    except ValueError:
        return None
    if not isinstance(payload, dict) or not isinstance(payload.get("items"), list):
        return None
    total, incomplete = payload.get("total_count"), payload.get("incomplete_results")
    if type(total) is not int or type(incomplete) is not bool:
        return None
    names, skipped = [], []
    for i, item in enumerate(payload["items"]):
        if not isinstance(item, dict):
            skipped.append(f"/items/{i}: not an object")
            continue
        name = item.get("full_name")
        if not isinstance(name, str) or not REPO_NAME.fullmatch(name):
            skipped.append(f"/items/{i}: missing or invalid full_name")
            continue
        names.append((i, name))
    return ParsedPage(total, incomplete, names, skipped)


class GitHubClient:
    def __init__(
        self,
        *,
        transport: httpx.BaseTransport,
        quota,
        token: str | None = None,
        clock: Callable[[], float] = time.time,
        sleep: Callable[[float], None] = time.sleep,
        max_wait: float = 60.0,
    ) -> None:
        self.quota, self.clock, self.sleep, self.max_wait = quota, clock, sleep, max_wait
        self.search_limit = 30 if token else 10
        self.core_limit = 5000 if token else 60
        headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        # The token lives only inside this client, which talks to one fixed host
        # and never follows redirects.
        self._http = httpx.Client(
            transport=transport, base_url=API, headers=headers, follow_redirects=False, timeout=30.0
        )

    def __repr__(self) -> str:
        return f"GitHubClient(search_limit={self.search_limit})"

    def _permit(self, key: str, capacity: int, period: float) -> float | None:
        """Wait for a shared permit. Return a wait instead when it is too long."""
        while (wait := self.quota.acquire(key, capacity=capacity, period=period)) > 0:
            if wait > self.max_wait:
                return wait
            self.sleep(wait)
        return None

    def _backoff(self, key: str, response: httpx.Response) -> float | None:
        """Apply any server instruction to slow down; return the wait it implies."""
        headers = response.headers
        wait = None
        if headers.get("retry-after", "").isdigit():
            wait = float(headers["retry-after"])
        elif headers.get("x-ratelimit-remaining") == "0" and headers.get("x-ratelimit-reset"):
            wait = max(1.0, float(headers["x-ratelimit-reset"]) - self.clock())
        elif response.status_code in (403, 429):
            wait = SECONDARY_LIMIT_WAIT
        if wait is not None:
            self.quota.block(key, wait)
        return wait

    def search_repositories(
        self,
        query: str,
        *,
        per_page: int = 30,
        max_pages: int = 1,
        budget: RequestBudget | None = None,
    ) -> SearchRun:
        run = SearchRun(query, per_page)
        seen: set[str] = set()
        for number in range(1, max_pages + 1):
            if (number - 1) * per_page >= API_RESULT_LIMIT:
                run.stop_reason = "api_result_limit"
                return run
            if budget is not None and not budget.take():
                run.stop_reason = "request_budget"
                return run
            wait = self._permit("github:search", self.search_limit, 60.0)
            if wait is not None:
                run.stop_reason, run.retry_after = "rate_limited", wait
                return run
            params = {"q": query, "per_page": per_page, "page": number}
            with span("tool.github.search", query=query, page=number, per_page=per_page) as now:
                response = self._http.get("/search/repositories", params=params)
                now.set("status", response.status_code)
                now.set("response_bytes", len(response.content))
            run.pages.append(
                Page(number, response.status_code, dict(response.headers), response.content)
            )
            limit = response.headers.get("x-ratelimit-limit", "")
            if limit.isdigit() and 0 < int(limit) < self.search_limit:
                self.search_limit = int(limit)
            wait = self._backoff("github:search", response)
            if response.status_code in (403, 429):
                run.stop_reason, run.retry_after = "rate_limited", wait
                return run
            if response.status_code == 422:
                run.stop_reason = "api_result_limit"
                return run
            if response.status_code != 200:
                run.stop_reason = f"http_{response.status_code}"
                return run
            if not self._read_page(run, response.content, seen):
                run.stop_reason = "malformed_response"
                return run
            if not NEXT_LINK.search(response.headers.get("link", "")):
                run.stop_reason = "exhausted"
                return run
        run.stop_reason = "page_limit"
        return run

    def _read_page(self, run: SearchRun, body: bytes, seen: set[str]) -> bool:
        parsed = parse_search_page(body)
        if parsed is None:
            return False
        run.reported_total = parsed.total
        run.incomplete = run.incomplete or parsed.incomplete
        page_index, number = len(run.pages) - 1, run.pages[-1].number
        run.skipped.extend(f"page {number} {problem}" for problem in parsed.skipped)
        for i, name in parsed.names:
            if name.casefold() in seen:
                run.duplicates += 1
                continue
            seen.add(name.casefold())
            rank = len(run.candidates) + 1
            run.candidates.append(Candidate(name, rank, page_index, f"/items/{i}"))
        return True

    def get(self, path: str, etag: str | None = None) -> ApiResponse:
        """GET one API path, conditionally when an ETag from a prior response is given."""
        if not path.startswith("/") or path.startswith("//"):
            raise ValueError("path must be an absolute API path such as /repos/owner/name")
        wait = self._permit("github:core", self.core_limit, 3600.0)
        if wait is not None:
            return ApiResponse("deferred", None, {}, b"", wait)
        headers = {"If-None-Match": etag} if etag else {}
        with span("tool.github.get", path=path, conditional=bool(etag)) as now:
            response = self._http.get(path, headers=headers)
            now.set("status", response.status_code)
        status, found = response.status_code, dict(response.headers)
        wait = self._backoff("github:core", response)
        if status == 304:
            return ApiResponse("not_modified", status, found, b"")
        if status in (403, 429):
            return ApiResponse("deferred", status, found, response.content, wait)
        outcome = "ok" if 200 <= status < 300 else "error"
        return ApiResponse(outcome, status, found, response.content)
