"""Polite static HTTP fetcher. Every hop passes the egress policy, robots.txt
and the shared per-host quota. It reports refusals and never works around them.
"""

import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from urllib.parse import urljoin, urlsplit
from urllib.robotparser import RobotFileParser

import httpx

from crawl.egress import Refused, check_destination, system_resolver
from crawl.trace import span

REDIRECTS = {301, 302, 303, 307, 308}
THROTTLED = {429, 503}
CONTACT = re.compile(r"\(\+https?://[^\s)]+\)")


@dataclass(frozen=True)
class Limits:
    max_bytes: int = 5_000_000  # decoded bytes
    max_redirects: int = 5
    total_seconds: float = 30.0
    per_host_min_interval: float = 2.0
    max_wait: float = 60.0  # longest sleep for a quota slot; longer waits are deferred
    backoff_base: float = 2.0
    backoff_cap: float = 3600.0
    robots_ttl: float = 86_400.0


@dataclass(frozen=True)
class FetchResult:
    outcome: str  # ok | not_modified | refused | deferred | error
    url: str
    hops: tuple[str, ...]
    status: int | None = None
    headers: dict[str, str] | None = None
    body: bytes | None = None
    reason: str | None = None
    retry_after: float | None = None


class _Stop(Exception):
    """Internal: end this fetch with the given outcome and reason."""

    def __init__(self, outcome: str, reason: str, retry_after: float | None = None) -> None:
        self.outcome, self.reason, self.retry_after = outcome, reason, retry_after


class Fetcher:
    def __init__(
        self,
        *,
        transport: httpx.BaseTransport,
        quota,
        user_agent: str,
        resolve: Callable[[str], list[str]] = system_resolver,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        limits: Limits = Limits(),
    ) -> None:
        if not CONTACT.search(user_agent):
            raise ValueError("user agent needs a contact URL, e.g. 'Bot/1.0 (+https://…)'")
        self.user_agent, self.token = user_agent, user_agent.split("/")[0]
        self.quota, self.resolve, self.clock, self.sleep = quota, resolve, clock, sleep
        self.limits = limits
        self._robots: dict[str, tuple[float, RobotFileParser | bool]] = {}
        self._client = httpx.Client(
            transport=transport,
            follow_redirects=False,
            trust_env=False,
            timeout=httpx.Timeout(min(10.0, limits.total_seconds)),
        )

    def fetch(self, url: str, etag: str | None = None, attempt: int = 0) -> FetchResult:
        """Fetch one URL. `attempt` (0-based) scales backoff when a server throttles."""
        host = urlsplit(url).hostname or ""
        with span("tool.http.fetch", host=host, attempt=attempt, conditional=bool(etag)) as now:
            result = self._fetch(url, etag, attempt, check_robots=True)
            now.set("outcome", result.outcome)
            now.set("status", result.status)
            now.set("hops", len(result.hops))
            now.set("refusal", result.reason)
            return result

    def _fetch(self, url: str, etag: str | None, attempt: int, check_robots: bool) -> FetchResult:
        deadline = self.clock() + self.limits.total_seconds
        hops = [url]
        try:
            for _ in range(self.limits.max_redirects + 1):
                current = hops[-1]
                address = check_destination(current, self.resolve)[0]
                host = urlsplit(current).hostname.rstrip(".").lower()
                interval = self.limits.per_host_min_interval
                if check_robots:
                    interval = max(interval, self._robots_delay(current))
                self._permit(host, interval, deadline)
                validator = etag if len(hops) == 1 else None
                status, headers, body = self._send(current, address, host, validator, deadline)
                if status in REDIRECTS and "location" in headers:
                    hops.append(urljoin(current, headers["location"]))
                    continue
                done = {"url": url, "hops": tuple(hops), "status": status, "headers": headers}
                if status == 304:
                    return FetchResult("not_modified", **done)
                if status in THROTTLED:
                    wait = self._retry_after(headers, attempt)
                    self.quota.block(f"host:{host}", wait)
                    return FetchResult("deferred", **done, reason="throttled", retry_after=wait)
                if 200 <= status < 300:
                    return FetchResult("ok", **done, body=body)
                return FetchResult("error", **done, reason=f"HTTP {status}")
            raise _Stop("refused", "too many redirects")
        except Refused as refusal:
            return FetchResult("refused", url, tuple(hops), reason=str(refusal))
        except _Stop as stop:
            return FetchResult(
                stop.outcome, url, tuple(hops), reason=stop.reason, retry_after=stop.retry_after
            )
        except httpx.HTTPError as exc:
            return FetchResult("error", url, tuple(hops), reason=type(exc).__name__)

    def _permit(self, host: str, interval: float, deadline: float) -> None:
        limits = {"capacity": 600, "period": 600.0, "min_interval": interval}
        while (wait := self.quota.acquire(f"host:{host}", **limits)) > 0:
            if wait > self.limits.max_wait or self.clock() + wait > deadline:
                raise _Stop("deferred", "per-host quota", retry_after=wait)
            self.sleep(wait)

    def _send(self, url: str, address: str, host: str, etag: str | None, deadline: float):
        parts = urlsplit(url)
        literal = f"[{address}]" if ":" in address else address
        target = parts._replace(netloc=literal, fragment="").geturl()
        headers = {"Host": host, "User-Agent": self.user_agent}
        if etag:
            headers["If-None-Match"] = etag
        request = self._client.build_request(
            "GET", target, headers=headers, extensions={"sni_hostname": host}
        )
        response = self._client.send(request, stream=True)
        try:
            declared = response.headers.get("content-length", "")
            if declared.isdigit() and int(declared) > self.limits.max_bytes:
                raise _Stop("refused", "declared size exceeds the cap")
            chunks, total = [], 0
            for chunk in response.iter_bytes():
                total += len(chunk)
                if total > self.limits.max_bytes:
                    raise _Stop("refused", "decoded size exceeds the cap")
                if self.clock() > deadline:
                    raise _Stop("refused", "total time exceeds the cap")
                chunks.append(chunk)
        finally:
            response.close()
        return response.status_code, dict(response.headers), b"".join(chunks)

    def _retry_after(self, headers: dict[str, str], attempt: int) -> float:
        value = headers.get("retry-after", "").strip()
        if value.isdigit():
            return float(value)
        try:
            base = headers.get("date")
            now = parsedate_to_datetime(base) if base else datetime.now(UTC)
            return max(0.0, (parsedate_to_datetime(value) - now).total_seconds())
        except (TypeError, ValueError):
            delay = self.limits.backoff_base * 2**attempt
            return float(min(self.limits.backoff_cap, delay))

    def _robots_delay(self, url: str) -> float:
        """Raise a refusal unless robots.txt allows url; return its crawl delay."""
        parts = urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc}"
        cached = self._robots.get(origin)
        if cached is None or cached[0] < self.clock():
            result = self._fetch(f"{origin}/robots.txt", None, 0, check_robots=False)
            if result.outcome == "ok":
                rules: RobotFileParser | bool = RobotFileParser()
                rules.parse(result.body.decode("utf-8", errors="replace").splitlines())
            else:  # RFC 9309: 4xx means no rules; anything else means do not crawl
                rules = result.outcome == "error" and 400 <= (result.status or 0) < 500
            cached = (self.clock() + self.limits.robots_ttl, rules)
            self._robots[origin] = cached
        rules = cached[1]
        if rules is False:
            raise Refused("robots.txt is unreachable, so the host is not crawled")
        if rules is True:
            return 0.0
        if not rules.can_fetch(self.token, url):
            raise Refused("robots.txt disallows this URL")
        return float(rules.crawl_delay(self.token) or 0.0)
