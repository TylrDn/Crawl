import pytest

from crawl.db import applied, migrate, rollback

TABLES = {
    "blobs",
    "claim_evidence",
    "claims",
    "embeddings",
    "evidence",
    "repos",
    "run_manifest",
    "runs",
    "scores",
    "sources",
}


def tables(conn):
    rows = conn.run("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
    return {row[0] for row in rows} - {"schema_migrations"}


def test_up_on_an_empty_database_creates_the_schema(pg):
    assert tables(pg) == set()
    assert migrate(pg) == ["0001_init"]
    assert tables(pg) == TABLES
    assert applied(pg) == ["0001_init"]


def test_down_removes_everything_and_up_works_again(pg):
    migrate(pg)
    assert rollback(pg) == ["0001_init"]
    assert tables(pg) == set() and applied(pg) == []
    assert pg.run("SELECT count(*) FROM pg_extension WHERE extname = 'vector'") == [[0]]
    assert migrate(pg) == ["0001_init"]
    assert tables(pg) == TABLES


def test_migrate_twice_applies_nothing_new(pg):
    migrate(pg)
    assert migrate(pg) == []


def test_failed_migration_leaves_no_partial_schema(pg, tmp_path):
    (tmp_path / "0001_bad.up.sql").write_text("CREATE TABLE half (id int); SELECT nope();")
    (tmp_path / "0001_bad.down.sql").write_text("DROP TABLE half;")
    with pytest.raises(Exception, match="nope"):
        migrate(pg, tmp_path)
    assert tables(pg) == set() and applied(pg) == []


def test_every_up_migration_has_a_down(pg, tmp_path):
    (tmp_path / "0001_only.up.sql").write_text("CREATE TABLE only_up (id int);")
    with pytest.raises(ValueError, match="down"):
        migrate(pg, tmp_path)
