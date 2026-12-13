"""One (actor, action, key) names one logical request."""

from __future__ import annotations

from engflow.domain import validation
from engflow.domain.plans import canonical_json, sha256_text
from engflow.errors import IdempotencyConflictError
from engflow.workflows.operation import Operation


def previous_result(op: Operation, key: str, payload: object) -> str | None:
    """Return the id created by an earlier identical request, or None if the key is new."""
    validation.idempotency_key(key)
    row = op.conn.execute(
        "SELECT payload_hash, result_id FROM idempotency_keys "
        "WHERE actor_id = ? AND action = ? AND key = ?",
        (op.user_id, op.action, key),
    ).fetchone()
    if row is None:
        return None
    if row["payload_hash"] != sha256_text(canonical_json(payload)):
        raise IdempotencyConflictError("this idempotency key was used for a different request")
    return str(row["result_id"])


def remember(op: Operation, key: str, payload: object, result_id: str) -> None:
    op.conn.execute(
        "INSERT INTO idempotency_keys VALUES (?, ?, ?, ?, ?, ?)",
        (op.user_id, op.action, key, sha256_text(canonical_json(payload)), result_id, op.now),
    )
