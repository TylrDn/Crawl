import pytest

from crawl.db import applied, migrate, rollback

TABLES = {
    "approvals",
    "audit_log",
    "blobs",
    "claim_evidence",
    "claims",
    "embeddings",
    "evidence",
    "model_usage",
    "outbound_actions",
    "repos",
    "run_manifest",
    "runs",
    "scores",
    "sources",
}


ALL = ["0001_init", "0002_jobs", "0003_usage", "0004_exports"]


def tables(conn):
    rows = conn.run("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
    return {row[0] for row in rows} - {"schema_migrations"}


def test_up_on_an_empty_database_creates_the_schema(pg):
    assert tables(pg) == set()
    assert migrate(pg) == ALL
    assert tables(pg) == TABLES
    assert applied(pg) == ALL


def test_down_removes_everything_and_up_works_again(pg):
    migrate(pg)
    assert rollback(pg, steps=len(ALL)) == ALL[::-1]
    assert tables(pg) == set() and applied(pg) == []
    assert pg.run("SELECT count(*) FROM pg_extension WHERE extname = 'vector'") == [[0]]
    assert pg.run("SELECT count(*) FROM pg_roles WHERE rolname = 'crawl_app'") == [[0]]
    assert migrate(pg) == ALL
    assert tables(pg) == TABLES


def test_each_migration_can_be_undone_one_step_at_a_time(pg):
    migrate(pg)
    for expected in ALL[::-1]:
        assert rollback(pg) == [expected]
    assert tables(pg) == set()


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


def as_app(pg, sql, **params):
    pg.run("SET ROLE crawl_app")
    try:
        return pg.run(sql, **params)
    finally:
        pg.run("RESET ROLE")


def test_the_application_role_can_record_but_not_change_the_schema(pg):
    migrate(pg)
    run_id = as_app(
        pg, "INSERT INTO runs (goal, config_sha256) VALUES ('g', :c) RETURNING id", c="a" * 64
    )[0][0]
    assert as_app(pg, "SELECT count(*) FROM runs WHERE id = :i", i=run_id) == [[1]]
    for forbidden in (
        "CREATE TABLE sneaky (id int)",
        "DROP TABLE evidence",
        "TRUNCATE evidence",
        "ALTER TABLE runs ADD COLUMN x int",
        "DELETE FROM runs",
        "UPDATE runs SET goal = 'changed'",
        "SELECT * FROM schema_migrations",
        "CREATE ROLE other",
    ):
        with pytest.raises(Exception, match="permission denied|must be owner"):
            as_app(pg, forbidden)


def test_a_run_is_created_once_per_workflow_id(pg, tmp_path):
    from crawl.blobs import LocalDiskBlobStore
    from crawl.store import Store

    migrate(pg)
    store = Store(pg, LocalDiskBlobStore(tmp_path))
    first = store.create_run("goal", "a" * 64, workflow_id="wf-1")
    assert store.create_run("goal", "a" * 64, workflow_id="wf-1") == first
    assert store.create_run("goal", "a" * 64, workflow_id="wf-2") != first
    assert store.create_run("goal", "a" * 64) != store.create_run("goal", "a" * 64)
