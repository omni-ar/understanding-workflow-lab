"""Who may do what, where. Roles are per project and read from the database on every check."""

from __future__ import annotations

import sqlite3
from types import MappingProxyType

from engflow.errors import AccessDeniedError, not_found

READ = "record.read"
EDIT_REVISION = "revision.edit"
PREPARE_CHANGE = "change.prepare"
DECIDE_CHANGE = "change.decide"
APPLY_CHANGE = "change.apply"
DRAFT_PUBLICATION = "publication.draft"
DECIDE_PUBLICATION = "publication.decide"
EXECUTE_PUBLICATION = "publication.execute"
GRANT_ROLE = "membership.grant"
READ_AUDIT = "audit.read"

# Administrators manage membership but cannot approve or publish: running the system is not
# the same as having engineering authority.
CAPABILITIES = MappingProxyType(
    {
        "viewer": frozenset({READ}),
        "engineer": frozenset(
            {READ, EDIT_REVISION, PREPARE_CHANGE, APPLY_CHANGE, DRAFT_PUBLICATION}
        ),
        "approver": frozenset({READ, DECIDE_CHANGE, DECIDE_PUBLICATION, READ_AUDIT}),
        "publisher": frozenset({READ, EXECUTE_PUBLICATION}),
        "administrator": frozenset({READ, GRANT_ROLE, READ_AUDIT}),
    }
)


def capabilities(conn: sqlite3.Connection, user_id: str, project_id: str) -> frozenset[str]:
    rows = conn.execute(
        "SELECT role FROM project_memberships WHERE user_id = ? AND project_id = ?",
        (user_id, project_id),
    )
    return frozenset().union(*(CAPABILITIES[row["role"]] for row in rows))


def can_read(conn: sqlite3.Connection, user_id: str, project_id: str) -> bool:
    return READ in capabilities(conn, user_id, project_id)


def holders(conn: sqlite3.Connection, capability: str, project_id: str) -> tuple[str, ...]:
    """Active users who hold a capability in a project, for telling people who acts next."""
    rows = conn.execute(
        "SELECT m.user_id, m.role FROM project_memberships AS m "
        "JOIN users AS u ON u.id = m.user_id WHERE u.active = 1 AND m.project_id = ?",
        (project_id,),
    )
    return tuple(
        sorted({row["user_id"] for row in rows if capability in CAPABILITIES[row["role"]]})
    )


def require(
    conn: sqlite3.Connection,
    user_id: str,
    capability: str,
    project_id: str,
    *,
    kind: str,
    identifier: str,
) -> None:
    """Hide the record from outsiders; tell insiders plainly that they lack a capability."""
    held = capabilities(conn, user_id, project_id)
    if READ not in held:
        raise not_found(kind, identifier, hidden=True)
    if capability not in held:
        raise AccessDeniedError(f"{user_id} lacks {capability} in {project_id}")
