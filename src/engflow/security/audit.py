"""Append-only record of what was attempted and how it ended.

The log shows what this program recorded. It is not tamper-evident: anyone who can write to
the database file can replace the file.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Mapping

from engflow.domain.plans import canonical_json

Detail = str | int | bool | None

# Details are identifiers, versions, hashes and counts. An allow-list keeps document text,
# free-form reasons and credentials out of the log even if a caller passes them by mistake.
ALLOWED_DETAILS = frozenset(
    {
        "artifact_id",
        "artifact_sha256",
        "assemblies",
        "change_version",
        "child_revision_id",
        "decision",
        "document_revision_id",
        "documents",
        "error_type",
        "from_revision_id",
        "grantee",
        "new_state",
        "plan_hash",
        "restricted_results_omitted",
        "role",
        "snapshot_version",
        "to_revision_id",
        "version",
    }
)


def record(
    conn: sqlite3.Connection,
    *,
    occurred_at: str,
    correlation_id: str,
    actor_id: str | None,
    action: str,
    target_type: str,
    target_id: str | None,
    project_id: str | None,
    outcome: str,
    reason_code: str | None = None,
    details: Mapping[str, Detail] | None = None,
) -> None:
    details = details or {}
    unexpected = set(details) - ALLOWED_DETAILS
    if unexpected:
        raise ValueError(f"audit detail not on the allow-list: {sorted(unexpected)}")
    conn.execute(
        "INSERT INTO audit_events (occurred_at, correlation_id, actor_id, action, target_type, "
        "target_id, project_id, outcome, reason_code, details_json) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            occurred_at,
            correlation_id,
            actor_id,
            action,
            target_type,
            target_id,
            project_id,
            outcome,
            reason_code,
            canonical_json(dict(details)),
        ),
    )
