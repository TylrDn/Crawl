import gzip

import httpx
import pytest

from crawl.fetch import Fetcher, Limits

UA = "CrawlBot/0.1 (+https://example.org/crawlbot)"
ADDRESSES = {
    "example.com": ["93.184.216.34"],
    "other.example": ["93.184.216.35"],
    "internal.example": ["10.0.0.5"],
}


class Clock:
    def __init__(self):
        self.now, self.slept = 1000.0, []

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.slept.append(seconds)
        self.now += seconds


class Quota:
    """Scripted stand-in for SharedQuota: records calls, replays queued waits."""

    def __init__(self, waits=()):
        self.waits, self.acquired, self.blocked = list(waits), [], []

    def acquire(self, key, **limits):
        self.acquired.append((key, limits))
        return self.waits.pop(0) if self.waits else 0.0

    def block(self, key, seconds):
        self.blocked.append((key, seconds))


class Site:
    """Routes by Host header and path; records what was actually requested."""

    def __init__(self, routes):
        self.routes, self.requests = routes, []

    def __call__(self, request):
        host = request.headers["host"]
        self.requests.append(request)
        route = self.routes.get((host, request.url.path))
        if route is None:
            return httpx.Response(404)
        return route(request) if callable(route) else route

    def paths(self):
        return [(r.headers["host"], r.url.path) for r in self.requests]


def make(routes, *, quota=None, clock=None, limits=Limits(), **kw):
    site, clock, quota = Site(routes), clock or Clock(), quota or Quota()
    fetcher = Fetcher(
        transport=httpx.MockTransport(site),
        quota=quota,
        user_agent=UA,
        resolve=lambda host: ADDRESSES[host],
        clock=clock,
        sleep=clock.sleep,
        limits=limits,
        **kw,
    )
    return fetcher, site, quota, clock


OK = httpx.Response(200, text="hello")
ALLOW_ALL = httpx.Response(200, text="User-agent: *\nAllow: /\n")


def test_fetch_connects_to_the_validated_address_and_identifies_itself():
    fetcher, site, _, _ = make(
        {("example.com", "/robots.txt"): ALLOW_ALL, ("example.com", "/a"): OK}
    )
    result = fetcher.fetch("https://example.com/a")
    assert (result.outcome, result.status, result.body) == ("ok", 200, b"hello")
    page = site.requests[-1]
    assert page.url.host == "93.184.216.34"  # pinned to the checked address
    assert page.extensions["sni_hostname"] == "example.com"
    assert page.headers["user-agent"] == UA


def test_user_agent_must_carry_a_contact_url():
    with pytest.raises(ValueError, match="contact"):
        Fetcher(transport=httpx.MockTransport(Site({})), quota=Quota(), user_agent="CrawlBot/0.1")


def test_private_destination_is_refused_without_any_request():
    fetcher, site, _, _ = make({})
    result = fetcher.fetch("http://internal.example/admin")
    assert result.outcome == "refused" and "public address" in result.reason
    assert site.requests == []


def test_redirect_to_a_private_address_is_refused_before_it_is_followed():
    hop = httpx.Response(302, headers={"location": "http://internal.example/secret"})
    fetcher, site, _, _ = make(
        {("example.com", "/robots.txt"): ALLOW_ALL, ("example.com", "/a"): hop}
    )
    result = fetcher.fetch("https://example.com/a")
    assert result.outcome == "refused" and "public address" in result.reason
    assert result.hops == ("https://example.com/a", "http://internal.example/secret")
    assert ("internal.example", "/secret") not in site.paths()


def test_redirect_to_metadata_address_literal_is_refused():
    hop = httpx.Response(307, headers={"location": "http://169.254.169.254/latest/meta-data/"})
    fetcher, site, _, _ = make(
        {("example.com", "/robots.txt"): ALLOW_ALL, ("example.com", "/a"): hop}
    )
    assert fetcher.fetch("https://example.com/a").outcome == "refused"
    assert len(site.requests) == 2  # robots.txt and the first hop only


def test_cross_host_redirect_rechecks_robots_and_quota_for_the_new_host():
    routes = {
        ("example.com", "/robots.txt"): ALLOW_ALL,
        ("example.com", "/a"): httpx.Response(301, headers={"location": "https://other.example/b"}),
        ("other.example", "/robots.txt"): httpx.Response(200, text="User-agent: *\nDisallow: /b\n"),
        ("other.example", "/b"): OK,
    }
    fetcher, site, quota, _ = make(routes)
    result = fetcher.fetch("https://example.com/a")
    assert result.outcome == "refused" and "robots" in result.reason
    assert ("other.example", "/b") not in site.paths()
    assert "host:other.example" in [key for key, _ in quota.acquired]


def test_too_many_redirects_is_refused():
    def loop(request):
        n = int(request.url.params.get("n", "0"))
        return httpx.Response(302, headers={"location": f"/a?n={n + 1}"})

    fetcher, site, _, _ = make(
        {("example.com", "/robots.txt"): ALLOW_ALL, ("example.com", "/a"): loop},
        limits=Limits(max_redirects=3),
    )
    result = fetcher.fetch("https://example.com/a")
    assert result.outcome == "refused" and "redirect" in result.reason
    assert site.paths().count(("example.com", "/a")) == 4  # first request plus 3 redirects


def test_robots_disallow_is_respected_and_cached():
    routes = {
        ("example.com", "/robots.txt"): httpx.Response(
            200, text="User-agent: CrawlBot\nDisallow: /private\n"
        ),
        ("example.com", "/private/x"): OK,
        ("example.com", "/public"): OK,
    }
    fetcher, site, _, _ = make(routes)
    assert fetcher.fetch("https://example.com/private/x").outcome == "refused"
    assert fetcher.fetch("https://example.com/public").outcome == "ok"
    assert site.paths().count(("example.com", "/robots.txt")) == 1
    assert ("example.com", "/private/x") not in site.paths()


def test_missing_robots_allows_but_unreachable_robots_refuses():
    fetcher, _, _, _ = make({("example.com", "/a"): OK})  # robots.txt is 404
    assert fetcher.fetch("https://example.com/a").outcome == "ok"
    broken = {("example.com", "/robots.txt"): httpx.Response(503), ("example.com", "/a"): OK}
    fetcher, site, _, _ = make(broken)
    result = fetcher.fetch("https://example.com/a")
    assert result.outcome == "refused" and "robots" in result.reason
    assert ("example.com", "/a") not in site.paths()


def test_decoded_size_cap_stops_a_compressed_body():
    bomb = httpx.Response(
        200, content=gzip.compress(b"0" * 100_000), headers={"content-encoding": "gzip"}
    )
    fetcher, _, _, _ = make(
        {("example.com", "/robots.txt"): ALLOW_ALL, ("example.com", "/a"): bomb},
        limits=Limits(max_bytes=10_000),
    )
    result = fetcher.fetch("https://example.com/a")
    assert result.outcome == "refused" and "size" in result.reason and result.body is None


def test_declared_oversize_is_refused():
    big = httpx.Response(200, content=b"x" * 2000)
    fetcher, _, _, _ = make(
        {("example.com", "/robots.txt"): ALLOW_ALL, ("example.com", "/a"): big},
        limits=Limits(max_bytes=1000),
    )
    assert "size" in fetcher.fetch("https://example.com/a").reason


def test_total_time_cap_stops_a_slow_body():
    clock = Clock()

    def slow(request):
        def drip():
            for _ in range(100):
                clock.now += 5
                yield b"x"

        return httpx.Response(200, content=drip())

    fetcher, _, _, _ = make(
        {("example.com", "/robots.txt"): ALLOW_ALL, ("example.com", "/a"): slow},
        clock=clock,
        limits=Limits(total_seconds=20),
    )
    result = fetcher.fetch("https://example.com/a")
    assert result.outcome == "refused" and "time" in result.reason


@pytest.mark.parametrize(
    "status,headers,attempt,expected",
    [
        (429, {"retry-after": "120"}, 0, 120.0),
        (503, {"retry-after": "7"}, 0, 7.0),
        (429, {}, 0, 2.0),  # no header: exponential backoff from the base
        (503, {}, 3, 16.0),
        (503, {}, 20, 3600.0),  # capped
        (429, {"retry-after": "garbage"}, 1, 4.0),
    ],
)
def test_throttling_defers_and_blocks_the_host_for_all_workers(status, headers, attempt, expected):
    routes = {
        ("example.com", "/robots.txt"): ALLOW_ALL,
        ("example.com", "/a"): httpx.Response(status, headers=headers),
    }
    fetcher, site, quota, clock = make(routes)
    result = fetcher.fetch("https://example.com/a", attempt=attempt)
    assert (result.outcome, result.status, result.retry_after) == ("deferred", status, expected)
    assert quota.blocked == [("host:example.com", expected)]
    assert clock.slept == []  # the caller reschedules; the fetcher never sleeps through a block


def test_retry_after_http_date_is_honored():
    routes = {
        ("example.com", "/robots.txt"): ALLOW_ALL,
        ("example.com", "/a"): httpx.Response(
            503,
            headers={
                "date": "Thu, 03 Dec 2026 06:00:00 GMT",
                "retry-after": "Thu, 03 Dec 2026 06:01:30 GMT",
            },
        ),
    }
    fetcher, _, quota, _ = make(routes)
    assert fetcher.fetch("https://example.com/a").retry_after == 90.0


def test_conditional_get_sends_the_validator_and_reports_not_modified():
    def page(request):
        assert request.headers["if-none-match"] == '"v1"'
        return httpx.Response(304, headers={"etag": '"v1"'})

    fetcher, _, _, _ = make(
        {("example.com", "/robots.txt"): ALLOW_ALL, ("example.com", "/a"): page}
    )
    result = fetcher.fetch("https://example.com/a", etag='"v1"')
    assert (result.outcome, result.status, result.body) == ("not_modified", 304, None)
    assert result.headers["etag"] == '"v1"'


def test_waits_for_the_shared_per_host_interval_then_fetches():
    fetcher, site, quota, clock = make(
        {("example.com", "/robots.txt"): ALLOW_ALL, ("example.com", "/a"): OK},
        quota=Quota(waits=[0.0, 1.5, 0.0]),
    )
    assert fetcher.fetch("https://example.com/a").outcome == "ok"
    assert clock.slept == [1.5]
    key, limits = quota.acquired[-1]
    assert key == "host:example.com" and limits["min_interval"] == 2.0


def test_a_wait_longer_than_the_cap_defers_without_requesting():
    fetcher, site, quota, clock = make(
        {("example.com", "/robots.txt"): ALLOW_ALL, ("example.com", "/a"): OK},
        quota=Quota(waits=[0.0, 500.0]),
    )
    result = fetcher.fetch("https://example.com/a")
    assert (result.outcome, result.retry_after) == ("deferred", 500.0)
    assert ("example.com", "/a") not in site.paths() and clock.slept == []


def test_crawl_delay_raises_the_per_host_interval():
    robots = httpx.Response(200, text="User-agent: *\nCrawl-delay: 10\nAllow: /\n")
    fetcher, _, quota, _ = make({("example.com", "/robots.txt"): robots, ("example.com", "/a"): OK})
    fetcher.fetch("https://example.com/a")
    assert quota.acquired[-1][1]["min_interval"] == 10.0


def test_network_failure_is_reported_not_raised():
    def boom(request):
        raise httpx.ConnectError("connection refused")

    fetcher, _, _, _ = make(
        {("example.com", "/robots.txt"): ALLOW_ALL, ("example.com", "/a"): boom}
    )
    result = fetcher.fetch("https://example.com/a")
    assert result.outcome == "error" and "ConnectError" in result.reason


def test_http_errors_keep_their_status():
    fetcher, _, _, _ = make({("example.com", "/robots.txt"): ALLOW_ALL})
    result = fetcher.fetch("https://example.com/missing")
    assert (result.outcome, result.status) == ("error", 404)


def test_throttled_robots_counts_as_unreachable_not_as_no_rules():
    routes = {("example.com", "/robots.txt"): httpx.Response(429), ("example.com", "/a"): OK}
    fetcher, site, _, _ = make(routes)
    result = fetcher.fetch("https://example.com/a")
    assert result.outcome == "refused" and "robots" in result.reason
    assert ("example.com", "/a") not in site.paths()
