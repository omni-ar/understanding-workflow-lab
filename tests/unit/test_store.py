from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from engflow.errors import StoreError
from engflow.seed import load_fixture, seed
from engflow.store import db


def test_migrations_apply_once(tmp_path: Path) -> None:
    conn = db.connect(tmp_path / "x.db")
    assert db.migrate(conn) == ["0001_initial.sql"]
    assert db.migrate(conn) == []
    conn.close()


def test_edited_migration_is_refused(db_path: Path) -> None:
    conn = db.connect(db_path)
    conn.execute("UPDATE schema_migrations SET checksum = 'different'")
    with pytest.raises(StoreError, match="changed after it was applied"):
        db.migrate(conn)
    conn.close()


def test_failed_migration_leaves_nothing_behind(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    broken = "CREATE TABLE half_done (x INTEGER); CREATE TABLE broken (;"
    monkeypatch.setattr(db, "_available_migrations", lambda: [(1, "0001_broken.sql", broken)])
    conn = db.connect(tmp_path / "x.db")
    with pytest.raises(sqlite3.Error):
        db.migrate(conn)
    tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master")}
    assert "half_done" not in tables
    assert conn.execute("SELECT COUNT(*) FROM schema_migrations").fetchone()[0] == 0
    conn.close()


def test_transaction_rolls_back_on_error(db_path: Path) -> None:
    conn = db.connect(db_path)
    with pytest.raises(RuntimeError), db.transaction(conn):
        conn.execute("INSERT INTO projects VALUES ('PRJ-X', 'x')")
        raise RuntimeError
    assert not conn.in_transaction
    assert conn.execute("SELECT 1 FROM projects WHERE id = 'PRJ-X'").fetchone() is None
    conn.close()


@pytest.mark.parametrize(("mode", "commits"), [("WAL", True), ("DELETE", False)])
def test_why_wal_an_open_read_does_not_block_a_commit(
    db_path: Path, mode: str, commits: bool
) -> None:
    """The same steps fail under SQLite's default journal, which is why WAL is enabled."""
    setup = sqlite3.connect(db_path)
    assert setup.execute(f"PRAGMA journal_mode = {mode}").fetchone()[0].upper() == mode
    setup.close()
    reader = sqlite3.connect(db_path, isolation_level=None)
    writer = sqlite3.connect(db_path, isolation_level=None, timeout=0.1)
    reader.execute("BEGIN")
    reader.execute("SELECT COUNT(*) FROM projects").fetchone()
    writer.execute("BEGIN IMMEDIATE")
    writer.execute("INSERT INTO projects VALUES ('PRJ-X', 'x')")
    if commits:
        writer.execute("COMMIT")
        # The reader keeps its original snapshot.
        assert reader.execute("SELECT COUNT(*) FROM projects").fetchone()[0] == 2
    else:
        with pytest.raises(sqlite3.OperationalError, match="locked"):
            writer.execute("COMMIT")
    reader.close()
    writer.close()


def test_seed_is_reproducible_and_covers_the_required_shape(db_path: Path, tmp_path: Path) -> None:
    other = tmp_path / "other.db"
    conn = db.connect(other)
    db.migrate(conn)
    seed(conn, load_fixture())
    first = sqlite3.connect(db_path)
    # Salts, hashes and passcodes are random by design; every other seeded table must match.
    for table in (
        "projects",
        "project_memberships",
        "parts",
        "part_revisions",
        "bom_edges",
        "documents",
        "document_revisions",
        "document_part_links",
        "change_requests",
        "change_items",
        "approval_decisions",
    ):
        query = f"SELECT * FROM {table} ORDER BY 1, 2"  # noqa: S608
        assert [tuple(r) for r in conn.execute(query)] == first.execute(query).fetchall(), table
    parts = first.execute("SELECT COUNT(*) FROM parts").fetchone()[0]
    assemblies = first.execute("SELECT COUNT(*) FROM parts WHERE kind = 'assembly'").fetchone()[0]
    assert 25 <= parts <= 40
    assert assemblies >= 3
    with pytest.raises(StoreError, match="already has data"):
        seed(conn, load_fixture())
    conn.close()
    first.close()


def test_only_our_own_database_is_recognised(db_path: Path, tmp_path: Path) -> None:
    stranger = tmp_path / "stranger.db"
    conn = sqlite3.connect(stranger)
    conn.execute("CREATE TABLE precious (x)")
    conn.close()
    text = tmp_path / "notes.db"
    text.write_text("not a database at all, just some text")
    assert db.is_engflow_database(db_path)
    assert not db.is_engflow_database(stranger)
    assert not db.is_engflow_database(text)
