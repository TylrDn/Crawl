import json
from pathlib import Path

import httpx
import pytest

from crawl.evals import load_pool
from crawl.github import GitHubClient, RequestBudget
from crawl.replay import recorded_transport

RECORDED = Path(__file__).parent / "fixtures/github_search/2026-12-03"
NOW = 1_796_000_000.0


class Clock:
    def __init__(self):
        self.now, self.slept = NOW, []

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.slept.append(seconds)
        self.now += seconds


class Quota:
    def __init__(self, waits=()):
        self.waits, self.acquired, self.blocked = list(waits), [], []

    def acquire(self, key, **limits):
        self.acquired.append((key, limits))
        return self.waits.pop(0) if self.waits else 0.0

    def block(self, key, seconds):
        self.blocked.append((key, seconds))


def page(names, total=None, incomplete=False, next_page=None, headers=None, status=200):
    """A synthetic search page in the recorded response's shape."""
    items = [{"full_name": n} if isinstance(n, str) else n for n in names]
    body = {
        "total_count": len(items) if total is None else total,
        "incomplete_results": incomplete,
        "items": items,
    }
    extra = dict(headers or {})
    if next_page:
        url = f"https://api.github.com/search/repositories?q=x&page={next_page}"
        extra["link"] = f'<{url}>; rel="next"'
    return httpx.Response(status, json=body, headers=extra)


def client(handler, **kw):
    clock, quota = Clock(), kw.pop("quota", None) or Quota()
    requests = []

    def record(request):
        requests.append(request)
        return handler(request)

    gh = GitHubClient(
        transport=httpx.MockTransport(record), quota=quota, clock=clock, sleep=clock.sleep, **kw
    )
    return gh, requests, quota, clock


def by_page(pages):
    return lambda request: pages[int(request.url.params["page"])]


# --- recorded bytes -------------------------------------------------------


def recorded(**kw):
    quota, clock = Quota(), Clock()
    gh = GitHubClient(
        transport=recorded_transport(RECORDED), quota=quota, clock=clock, sleep=clock.sleep, **kw
    )
    return gh, quota


def test_recorded_search_keeps_github_order_across_pages_and_reports_coverage():
    gh, quota = recorded(token="t")  # authenticated budget: 30/min
    run = gh.search_repositories("deep research agent", per_page=30, max_pages=2)
    pool = load_pool(RECORDED)[("held_out", "deep research agent")]
    assert [c.full_name for c in run.candidates] == pool.order
    assert [c.rank for c in run.candidates] == list(range(1, len(pool.order) + 1))
    assert run.stop_reason == "page_limit" and len(run.pages) == 2
    assert run.coverage == {
        "observed": 60,
        "reported_total": 5791,
        "incomplete_results": False,
        "truncated": True,
        "beyond_api_limit": True,
        "duplicates": 60 - len(pool.order),
        "skipped": 0,
    }
    assert [key for key, _ in quota.acquired] == ["github:search"] * 2
    assert quota.acquired[0][1] == {"capacity": 30, "period": 60.0}


def test_recorded_candidates_point_into_the_exact_page_bytes():
    gh, _ = recorded()
    run = gh.search_repositories("html to markdown llm", per_page=30)
    for candidate in run.candidates[:5]:
        body = json.loads(run.pages[candidate.page_index].body)
        assert body["items"][int(candidate.pointer.split("/")[2])]["full_name"] == (
            candidate.full_name
        )


def test_recorded_empty_result_is_exhausted_not_an_error():
    gh, _ = recorded()
    run = gh.search_repositories("zxqv-nonexistent-crawl-fixture-9f3a", per_page=30)
    assert (run.candidates, run.stop_reason) == ([], "exhausted")
    assert run.coverage["reported_total"] == 0 and not run.coverage["truncated"]


def test_recorded_first_thousand_error_stops_as_the_api_limit():
    # Real 422 bytes, placed on page 2 by this test: the client itself never
    # asks past result 1000, so the recorded request cannot be replayed as-is.
    index = json.loads((RECORDED / "index.json").read_bytes())
    entry = next(e for e in index["entries"] if e["id"] == "edge-beyond-1000")
    body = (RECORDED / "bodies" / f"{entry['body_sha256']}.json").read_bytes()
    pages = {1: page(["o/a"], total=5000, next_page=2), 2: httpx.Response(422, content=body)}
    gh, _, _, _ = client(by_page(pages))
    run = gh.search_repositories("crawler", per_page=1, max_pages=3)
    assert run.stop_reason == "api_result_limit" and run.pages[1].status == 422
    assert [c.full_name for c in run.candidates] == ["o/a"]


def test_unrecorded_requests_fail_instead_of_reaching_the_network():
    gh, _ = recorded()
    with pytest.raises(LookupError, match="not recorded"):
        gh.search_repositories("something nobody captured", per_page=30)


# --- synthetic shapes (we wrote these; they do not prove GitHub's behavior) ---


def test_never_requests_past_the_first_thousand_results():
    gh, requests, _, _ = client(lambda r: page(["o/r"], total=5000, next_page=99))
    run = gh.search_repositories("x", per_page=100, max_pages=50)
    assert len(requests) == 10 and run.stop_reason == "api_result_limit"


def test_incomplete_results_are_flagged_as_partial_coverage():
    gh, _, _, _ = client(lambda r: page(["o/a"], total=1, incomplete=True))
    run = gh.search_repositories("x")
    assert run.coverage["incomplete_results"] and run.coverage["truncated"]


def test_malformed_items_are_reported_by_pointer_and_never_dropped_silently():
    items = ["o/good", {"description": "no name"}, "not-a-repo-name", 7, {"full_name": None}]
    gh, _, _, _ = client(lambda r: page(items))
    run = gh.search_repositories("x")
    assert [c.full_name for c in run.candidates] == ["o/good"]
    assert [c.pointer for c in run.candidates] == ["/items/0"]
    assert run.skipped == [
        "page 1 /items/1: missing or invalid full_name",
        "page 1 /items/2: missing or invalid full_name",
        "page 1 /items/3: not an object",
        "page 1 /items/4: missing or invalid full_name",
    ]
    assert run.coverage["skipped"] == 4


@pytest.mark.parametrize(
    "content",
    [b'{"total_count": 3, "items": [{"full_na', b"[]", b'{"items": []}', b'{"total_count": 1}'],
    ids=["cut-off", "wrong-type", "no-coverage-fields", "no-items"],
)
def test_truncated_or_malformed_body_stops_and_keeps_the_bytes(content):
    gh, _, _, _ = client(lambda r: httpx.Response(200, content=content))
    run = gh.search_repositories("x")
    assert run.stop_reason == "malformed_response" and run.candidates == []
    assert run.pages[0].body == content


def test_repositories_repeated_on_a_later_page_are_counted_once():
    pages = {1: page(["o/a", "o/b"], total=4, next_page=2), 2: page(["O/B", "o/c"], total=4)}
    gh, _, _, _ = client(by_page(pages))
    run = gh.search_repositories("x", per_page=2, max_pages=5)
    assert [c.full_name for c in run.candidates] == ["o/a", "o/b", "o/c"]
    assert run.coverage["duplicates"] == 1 and run.stop_reason == "exhausted"


def test_retry_after_blocks_search_for_every_worker_and_keeps_partial_results():
    pages = {
        1: page(["o/a"], total=9, next_page=2),
        2: httpx.Response(429, headers={"retry-after": "30"}, json={"message": "slow down"}),
    }
    gh, _, quota, clock = client(by_page(pages))
    run = gh.search_repositories("x", per_page=1, max_pages=5)
    assert (run.stop_reason, run.retry_after) == ("rate_limited", 30.0)
    assert [c.full_name for c in run.candidates] == ["o/a"]
    assert quota.blocked == [("github:search", 30.0)] and clock.slept == []


def test_exhausted_primary_limit_blocks_until_reset():
    limited = httpx.Response(
        403,
        headers={"x-ratelimit-remaining": "0", "x-ratelimit-reset": str(int(NOW) + 45)},
        json={"message": "API rate limit exceeded"},
    )
    gh, _, quota, _ = client(lambda r: limited)
    run = gh.search_repositories("x")
    assert (run.stop_reason, run.retry_after) == ("rate_limited", 45.0)
    assert quota.blocked == [("github:search", 45.0)]


def test_secondary_limit_without_headers_waits_at_least_a_minute():
    gh, _, quota, _ = client(lambda r: httpx.Response(403, json={"message": "secondary rate"}))
    assert gh.search_repositories("x").retry_after == 60.0
    assert quota.blocked == [("github:search", 60.0)]


def test_a_successful_page_that_spends_the_last_permit_blocks_until_reset():
    headers = {"x-ratelimit-remaining": "0", "x-ratelimit-reset": str(int(NOW) + 20)}
    gh, _, quota, _ = client(lambda r: page(["o/a"], headers=headers))
    run = gh.search_repositories("x")
    assert [c.full_name for c in run.candidates] == ["o/a"]
    assert quota.blocked == [("github:search", 20.0)]


def test_a_lower_server_limit_replaces_the_configured_one():
    pages = {
        1: page(["o/a"], total=2, next_page=2, headers={"x-ratelimit-limit": "10"}),
        2: page(["o/b"], total=2, headers={"x-ratelimit-limit": "10"}),
    }
    gh, _, quota, _ = client(by_page(pages), token="t")
    gh.search_repositories("x", per_page=1, max_pages=2)
    assert [limits["capacity"] for _, limits in quota.acquired] == [30, 10]


def test_short_quota_wait_sleeps_and_long_wait_stops_without_a_request():
    gh, requests, _, clock = client(lambda r: page(["o/a"]), quota=Quota(waits=[2.0, 0.0]))
    assert gh.search_repositories("x").stop_reason == "exhausted"
    assert clock.slept == [2.0] and len(requests) == 1
    gh, requests, _, clock = client(lambda r: page(["o/a"]), quota=Quota(waits=[300.0]))
    run = gh.search_repositories("x")
    assert (run.stop_reason, run.retry_after, requests, clock.slept) == (
        "rate_limited",
        300,
        [],
        [],
    )


def test_request_budget_is_shared_across_queries_and_stops_cleanly():
    gh, requests, _, _ = client(lambda r: page(["o/a"], total=9, next_page=2))
    budget = RequestBudget(3)
    first = gh.search_repositories("x", per_page=1, max_pages=2, budget=budget)
    second = gh.search_repositories("y", per_page=1, max_pages=2, budget=budget)
    assert first.stop_reason == "page_limit" and second.stop_reason == "request_budget"
    assert len(requests) == 3 and budget.remaining == 0


def test_server_error_stops_with_the_status():
    gh, _, _, _ = client(lambda r: httpx.Response(503))
    run = gh.search_repositories("x")
    assert run.stop_reason == "http_503" and run.pages[0].status == 503


def test_token_is_sent_as_bearer_and_never_shown():
    gh, requests, _, _ = client(lambda r: page(["o/a"]), token="ghp_secretvalue")
    run = gh.search_repositories("x")
    assert requests[0].headers["authorization"] == "Bearer ghp_secretvalue"
    assert requests[0].url.host == "api.github.com"
    assert "ghp_secretvalue" not in repr(gh) + repr(run) + repr(vars(gh))
    anonymous, requests, _, _ = client(lambda r: page(["o/a"]))
    anonymous.search_repositories("x")
    assert "authorization" not in requests[0].headers
    assert anonymous.search_limit == 10  # unauthenticated search budget


def test_conditional_get_reuses_the_validator():
    def repo(request):
        if request.headers.get("if-none-match") == '"abc"':
            return httpx.Response(304, headers={"etag": '"abc"'})
        return httpx.Response(200, json={"full_name": "o/a"}, headers={"etag": '"abc"'})

    gh, requests, quota, _ = client(repo, token="t")
    first = gh.get("/repos/o/a")
    assert (first.outcome, first.headers["etag"]) == ("ok", '"abc"')
    second = gh.get("/repos/o/a", etag=first.headers["etag"])
    assert (second.outcome, second.status, second.body) == ("not_modified", 304, b"")
    assert quota.acquired[-1] == ("github:core", {"capacity": 5000, "period": 3600.0})


def test_get_rejects_paths_that_could_leave_the_api_host():
    gh, requests, _, _ = client(lambda r: httpx.Response(200), token="t")
    for bad in ("https://evil.example/x", "//evil.example/x", "repos/o/a"):
        with pytest.raises(ValueError):
            gh.get(bad)
    assert requests == []
