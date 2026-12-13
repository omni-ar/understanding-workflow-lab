"""Load the synthetic fixture. Record ids and timestamps are fixed; passcodes are random."""

from __future__ import annotations

import json
import secrets
import sqlite3
from pathlib import Path
from typing import Any

from engflow.domain.plans import sha256_text
from engflow.errors import StoreError
from engflow.security import audit
from engflow.security.identity import hash_passcode
from engflow.store.db import transaction

DEFAULT_FIXTURE = Path(__file__).resolve().parents[2] / "data" / "synthetic" / "northstar.json"
_CHANGE_VERSION = {"submitted": 2, "approved": 3, "rejected": 3}


def load_fixture(path: Path = DEFAULT_FIXTURE) -> dict[str, Any]:
    if not path.is_file():
        raise StoreError(f"synthetic fixture not found at {path}; run from a source checkout")
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return data


def seed(conn: sqlite3.Connection, fixture: dict[str, Any]) -> dict[str, str]:
    """Fill an empty, migrated database. Returns each demo user's generated passcode."""
    if conn.execute("SELECT 1 FROM users LIMIT 1").fetchone():
        raise StoreError("this database already has data; use 'engflow seed --reset'")
    passcodes = {user_id: secrets.token_urlsafe(12) for user_id in fixture["users"]}
    with transaction(conn):
        _seed_access(conn, fixture, passcodes)
        _seed_structure(conn, fixture)
        _seed_documents(conn, fixture)
        _seed_changes(conn, fixture)
        audit.record(
            conn,
            occurred_at=fixture["timestamp"],
            correlation_id="seed",
            actor_id=None,
            action="fixture.seed",
            target_type="database",
            target_id=None,
            project_id=None,
            outcome="succeeded",
        )
    return passcodes


def _seed_access(
    conn: sqlite3.Connection, fixture: dict[str, Any], passcodes: dict[str, str]
) -> None:
    conn.executemany("INSERT INTO projects VALUES (?, ?)", fixture["projects"].items())
    for user_id, user in fixture["users"].items():
        salt = secrets.token_bytes(16)
        conn.execute(
            "INSERT INTO users VALUES (?, ?, 1, ?, ?)",
            (user_id, user["name"], salt, hash_passcode(passcodes[user_id], salt)),
        )
        for project_id, roles in user["roles"].items():
            conn.executemany(
                "INSERT INTO project_memberships VALUES (?, ?, ?, NULL, ?)",
                [(user_id, project_id, role, fixture["timestamp"]) for role in roles],
            )


def _seed_structure(conn: sqlite3.Connection, fixture: dict[str, Any]) -> None:
    now = fixture["timestamp"]
    for part in fixture["parts"]:
        conn.execute(
            "INSERT INTO parts VALUES (?, ?, ?, ?)",
            (part["id"], part["project"], part["name"], part["kind"]),
        )
        # Everything starts in_work, because the schema freezes the BOM in any other state.
        conn.executemany(
            "INSERT INTO part_revisions VALUES (?, ?, ?, 'in_work', 1, ?, ?)",
            [(f"{part['id']}-{label}", part["id"], label, now, now) for label in part["revisions"]],
        )
    for parent, children in fixture["bom"].items():
        conn.executemany(
            "INSERT INTO bom_edges VALUES (?, ?, ?)",
            [(parent, child, quantity) for child, quantity in children.items()],
        )
    for part in fixture["parts"]:
        conn.executemany(
            "UPDATE part_revisions SET lifecycle_state = ? WHERE id = ?",
            [(state, f"{part['id']}-{label}") for label, state in part["revisions"].items()],
        )


def _seed_documents(conn: sqlite3.Connection, fixture: dict[str, Any]) -> None:
    for doc in fixture["documents"]:
        conn.execute(
            "INSERT INTO documents VALUES (?, ?, ?)", (doc["id"], doc["project"], doc["title"])
        )
        for label, revision in doc["revisions"].items():
            revision_id = f"{doc['id']}-{label}"
            conn.execute(
                "INSERT INTO document_revisions VALUES (?, ?, ?, ?, 1, ?, ?, ?)",
                (
                    revision_id,
                    doc["id"],
                    label,
                    revision["status"],
                    revision["body"],
                    sha256_text(revision["body"]),
                    fixture["timestamp"],
                ),
            )
            conn.executemany(
                "INSERT INTO document_part_links VALUES (?, ?)",
                [(revision_id, part_revision) for part_revision in revision["links"]],
            )


def _seed_changes(conn: sqlite3.Connection, fixture: dict[str, Any]) -> None:
    now = fixture["timestamp"]
    for change in fixture["changes"]:
        conn.execute(
            "INSERT INTO change_requests VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                change["id"],
                change["project"],
                change["title"],
                change["status"],
                _CHANGE_VERSION[change["status"]],
                change["requested_by"],
                now,
                now,
            ),
        )
        conn.executemany(
            "INSERT INTO change_items VALUES (?, ?, ?, ?, 1, 1)",
            [(change["id"], to.rsplit("-", 1)[0], old, to) for old, to in change["items"]],
        )
        if "decided_by" in change:
            conn.execute(
                "INSERT INTO approval_decisions VALUES (?, ?, NULL, ?, ?, 'seed', ?, ?)",
                (
                    f"dec-{change['id']}",
                    change["id"],
                    change["status"],
                    change["decided_by"],
                    "synthetic seeded decision",
                    now,
                ),
            )
