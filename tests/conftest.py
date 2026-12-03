"""Shared fixtures. Integration tests use only the disposable Compose services.

Without CRAWL_TEST_PASSWORD they skip. With CRAWL_REQUIRE_SERVICES=1 (set in
CI) an unreachable service is a failure, never a skip.
"""

import os

import pytest


def unavailable(reason: str):
    if os.environ.get("CRAWL_REQUIRE_SERVICES") == "1":
        pytest.fail(f"required disposable service unavailable: {reason}")
    pytest.skip(reason)


@pytest.fixture
def pg():
    from crawl.db import connect

    password = os.environ.get("CRAWL_TEST_PASSWORD")
    if not password:
        unavailable("CRAWL_TEST_PASSWORD not set; start docker compose for Postgres tests")
    try:
        conn = connect("127.0.0.1", 55432, "crawl_test", "crawl_test", password)
    except Exception as exc:  # noqa: BLE001 - any connection failure means "not available"
        unavailable(f"Postgres on 127.0.0.1:55432: {exc}")
    conn.run("DROP SCHEMA public CASCADE")
    conn.run("CREATE SCHEMA public")
    yield conn
    conn.close()


@pytest.fixture
def valkey_clients():
    """Two independent connections to the disposable Valkey, as two workers would hold."""
    import valkey

    clients = [valkey.Valkey(host="127.0.0.1", port=56379, socket_timeout=5) for _ in range(2)]
    try:
        clients[0].flushdb()
    except Exception as exc:  # noqa: BLE001
        unavailable(f"Valkey on 127.0.0.1:56379: {exc}")
    yield clients
    for client in clients:
        client.close()


@pytest.fixture
def store(pg, tmp_path):
    from crawl.blobs import LocalDiskBlobStore
    from crawl.db import migrate
    from crawl.store import Store

    migrate(pg)
    return Store(pg, LocalDiskBlobStore(tmp_path / "blobs"))
