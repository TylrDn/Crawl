"""Postgres connection and plain-SQL migrations (NNNN_name.up.sql / .down.sql)."""

from pathlib import Path

import pg8000.native

MIGRATIONS = Path(__file__).parent / "migrations"
TRACKING = (
    "CREATE TABLE IF NOT EXISTS schema_migrations ("
    "version text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())"
)


def connect(host: str, port: int, database: str, user: str, password: str):
    return pg8000.native.Connection(
        user, host=host, port=port, database=database, password=password, timeout=10
    )


def _versions(directory: Path) -> list[str]:
    versions = sorted(p.name.removesuffix(".up.sql") for p in directory.glob("*.up.sql"))
    for version in versions:
        if not (directory / f"{version}.down.sql").is_file():
            raise ValueError(f"migration {version} has no down script")
    return versions


def applied(conn) -> list[str]:
    conn.run(TRACKING)
    return [row[0] for row in conn.run("SELECT version FROM schema_migrations ORDER BY version")]


def _apply(conn, script: Path, record: str, version: str) -> None:
    conn.run("BEGIN")
    try:
        conn.run(script.read_text())
        conn.run(record, v=version)
    except BaseException:
        conn.run("ROLLBACK")
        raise
    conn.run("COMMIT")


def migrate(conn, directory: Path = MIGRATIONS) -> list[str]:
    """Apply pending migrations in order, each in its own transaction."""
    versions = _versions(directory)
    done = set(applied(conn))
    pending = [v for v in versions if v not in done]
    for version in pending:
        record = "INSERT INTO schema_migrations (version) VALUES (:v)"
        _apply(conn, directory / f"{version}.up.sql", record, version)
    return pending


def rollback(conn, steps: int = 1, directory: Path = MIGRATIONS) -> list[str]:
    """Undo the most recent migrations, newest first."""
    undone = applied(conn)[::-1][:steps]
    for version in undone:
        record = "DELETE FROM schema_migrations WHERE version = :v"
        _apply(conn, directory / f"{version}.down.sql", record, version)
    return undone
