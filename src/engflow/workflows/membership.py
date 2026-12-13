"""Role administration."""

from __future__ import annotations

from engflow.context import Context
from engflow.domain import validation
from engflow.errors import AccessDeniedError, InvalidInputError, not_found
from engflow.security import policy
from engflow.workflows.operation import operation


def grant_role(ctx: Context, project_id: str, user_id: str, role: str) -> None:
    with operation(ctx, "membership.grant", "project", project_id) as op:
        validation.identifier(project_id, "project id")
        validation.identifier(user_id, "user id")
        op.require(policy.GRANT_ROLE, project_id, "project", project_id)
        if role not in policy.CAPABILITIES:
            raise InvalidInputError(f"role must be one of {sorted(policy.CAPABILITIES)}")
        op.details.update(grantee=user_id, role=role)
        if user_id == op.user_id:
            raise AccessDeniedError("nobody can change their own roles")
        if not op.conn.execute("SELECT 1 FROM users WHERE id = ?", (user_id,)).fetchone():
            raise not_found("user", user_id)
        op.conn.execute(
            "INSERT INTO project_memberships VALUES (?, ?, ?, ?, ?) ON CONFLICT DO NOTHING",
            (user_id, project_id, role, op.user_id, op.now),
        )
