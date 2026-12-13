"""Connections, transactions and migrations."""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from importlib import resources
from pathlib import Path

from engflow.domain.plans import sha256_text
from engflow.errors import StoreError

APPLICATION_ID = int.from_bytes(b"ENGF", "big")
BUSY_TIMEOUT_SECONDS = 5.0
_MIGRATION_NAME = re.compile(r"(\d{4})_[a-z0-9_]+\.sql")


def connect(path: Path, *, timeout: float = BUSY_TIMEOUT_SECONDS) -> sqlite3.Connection:
    # isolation_level=None turns off the driver's implicit BEGIN; transaction() is explicit.
    conn = sqlite3.connect(path, isolation_level=None, timeout=timeout)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    # WAL: a long read does not stop a writer from committing.
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


@contextmanager
def transaction(conn: sqlite3.Connection, *, write: bool = True) -> Iterator[None]:
    """Commit on success, roll back on any exception.

    Writers take the write lock up front (BEGIN IMMEDIATE), so everything they read stays
    true until they commit.
    """
    conn.execute("BEGIN IMMEDIATE" if write else "BEGIN")
    try:
        yield
        conn.execute("COMMIT")
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise


def _available_migrations() -> list[tuple[int, str, str]]:
    found = []
    for entry in (resources.files("engflow.store") / "migrations").iterdir():
        match = _MIGRATION_NAME.fullmatch(entry.name)
        if match:
            found.append((int(match.group(1)), entry.name, entry.read_text(encoding="utf-8")))
    return sorted(found)


def migrate(conn: sqlite3.Connection) -> list[str]:
    """Apply outstanding migrations in order; refuse if an applied one was edited."""
    conn.execute(
        "CREATE TABLE IF NOT EXISTS schema_migrations ("
        "version INTEGER PRIMARY KEY, name TEXT NOT NULL, checksum TEXT NOT NULL, "
        "applied_at TEXT NOT NULL) STRICT"
    )
    applied = {
        row["version"]: row["checksum"]
        for row in conn.execute("SELECT version, checksum FROM schema_migrations")
    }
    newly_applied = []
    for version, name, sql in _available_migrations():
        checksum = sha256_text(sql)
        if version in applied:
            if applied[version] != checksum:
                raise StoreError(f"migration {name} changed after it was applied")
            continue
        # executescript cannot bind parameters. These values are an integer, a name matched
        # by _MIGRATION_NAME, a hex digest and a timestamp, none of them user input.
        record = (
            "INSERT INTO schema_migrations VALUES "  # noqa: S608
            f"({version}, '{name}', '{checksum}', '{datetime.now(UTC).isoformat()}');"
        )
        try:
            conn.executescript(f"BEGIN IMMEDIATE;\n{sql}\n{record}\nCOMMIT;")
        except sqlite3.Error:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        newly_applied.append(name)
    return newly_applied


def is_engflow_database(path: Path) -> bool:
    """True only for a file our migrations created; used before deleting a local database."""
    try:
        conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    except sqlite3.Error:
        return False
    try:
        return bool(conn.execute("PRAGMA application_id").fetchone()[0] == APPLICATION_ID)
    except sqlite3.Error:
        return False
    finally:
        conn.close()
