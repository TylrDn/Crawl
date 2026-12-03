import time

from crawl.quota import SharedQuota


def test_min_interval_per_host_is_shared_between_workers(valkey_clients):
    a, b = (SharedQuota(c) for c in valkey_clients)
    limits = {"capacity": 100, "period": 60, "min_interval": 0.3}
    assert a.acquire("host:example.com", **limits) == 0
    wait = b.acquire("host:example.com", **limits)
    assert 0 < wait <= 0.3
    assert b.acquire("host:other.example", **limits) == 0  # hosts are independent
    time.sleep(wait + 0.02)
    assert b.acquire("host:example.com", **limits) == 0
    assert 0 < a.acquire("host:example.com", **limits) <= 0.3


def test_window_budget_is_shared_and_refills(valkey_clients):
    a, b = (SharedQuota(c) for c in valkey_clients)
    limits = {"capacity": 3, "period": 1.5}
    grants = [q.acquire("github:search", **limits) for q in (a, b, a)]
    assert grants == [0, 0, 0]
    wait = b.acquire("github:search", **limits)
    assert 0 < wait <= 0.5  # one token refills every period / capacity
    time.sleep(wait + 0.02)
    assert a.acquire("github:search", **limits) == 0
    assert b.acquire("github:search", **limits) > 0


def test_refused_requests_do_not_consume_budget(valkey_clients):
    quota = SharedQuota(valkey_clients[0])
    limits = {"capacity": 1, "period": 0.6}
    assert quota.acquire("k", **limits) == 0
    waits = [quota.acquire("k", **limits) for _ in range(20)]
    assert all(0 < w <= 0.6 for w in waits)
    time.sleep(0.62)
    assert quota.acquire("k", **limits) == 0


def test_server_requested_backoff_blocks_every_worker(valkey_clients):
    a, b = (SharedQuota(c) for c in valkey_clients)
    limits = {"capacity": 100, "period": 60}
    a.block("github:search", 0.4)
    wait = b.acquire("github:search", **limits)
    assert 0.2 < wait <= 0.4
    a.block("github:search", 0.05)  # a shorter block never shortens a longer one
    assert b.acquire("github:search", **limits) > 0.15
    time.sleep(wait + 0.02)
    assert b.acquire("github:search", **limits) == 0
