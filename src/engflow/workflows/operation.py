"""The wrapper around every use case: session check, transaction, authorization, audit."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field

from engflow.context import Context
from engflow.domain import validation
from engflow.errors import EngflowError, not_found
from engflow.security import audit, identity, policy
from engflow.store import repo
from engflow.store.db import transaction


@dataclass
class Operation:
    ctx: Context
    action: str
    target_type: str
    target_id: str | None
    now: str
    project_id: str | None = None
    outcome: str = "succeeded"
    details: dict[str, audit.Detail] = field(default_factory=dict)

    @property
    def conn(self) -> sqlite3.Connection:
        return self.ctx.conn

    @property
    def user_id(self) -> str:
        return self.ctx.actor.user_id

    def require(self, capability: str, project_id: str, kind: str, identifier: str) -> None:
        if self.project_id is None:
            self.project_id = project_id
        policy.require(
            self.conn, self.user_id, capability, project_id, kind=kind, identifier=identifier
        )

    def can_read(self, project_id: str) -> bool:
        return policy.can_read(self.conn, self.user_id, project_id)

    def next_actors(
        self, capability: str, project_id: str, *, excluding: str | None = None
    ) -> tuple[str, ...]:
        return tuple(
            user for user in policy.holders(self.conn, capability, project_id) if user != excluding
        )

    # Loaders return a record only after checking the actor against that record's project.

    def revision(self, revision_id: str, capability: str = policy.READ) -> repo.PartRevision:
        validation.identifier(revision_id, "part revision id")
        found = repo.revision(self.conn, revision_id)
        if found is None:
            raise not_found("part revision", revision_id)
        self.require(capability, found.project_id, "part revision", revision_id)
        return found

    def document_revision(self, revision_id: str) -> repo.DocumentRevision:
        validation.identifier(revision_id, "document revision id")
        found = repo.document_revision(self.conn, revision_id)
        if found is None:
            raise not_found("document revision", revision_id)
        self.require(policy.READ, found.project_id, "document revision", revision_id)
        return found

    def change(self, change_id: str, capability: str = policy.READ) -> repo.Change:
        validation.identifier(change_id, "change id")
        found = repo.change(self.conn, change_id)
        if found is None:
            raise not_found("change", change_id)
        self.require(capability, found.project_id, "change", change_id)
        return found

    def publication(self, publication_id: str, capability: str = policy.READ) -> repo.Publication:
        validation.identifier(publication_id, "publication id")
        found = repo.publication(self.conn, publication_id)
        if found is None:
            raise not_found("publication", publication_id)
        self.require(capability, found.project_id, "publication", publication_id)
        return found


def _record(op: Operation, outcome: str, reason: str | None) -> None:
    audit.record(
        op.conn,
        occurred_at=op.now,
        correlation_id=op.ctx.correlation_id,
        actor_id=op.user_id,
        action=op.action,
        target_type=op.target_type,
        target_id=op.target_id,
        project_id=op.project_id,
        outcome=outcome,
        reason_code=reason,
        details=op.details,
    )


def _record_failure(op: Operation, error: Exception, outcome: str, reason: str) -> None:
    # The operation already rolled back, so this needs a transaction of its own.
    if reason == "invalid_input":
        op.target_id = None  # malformed text is not an identifier worth storing
    try:
        with transaction(op.conn):
            _record(op, outcome, reason)
    except sqlite3.Error as audit_error:
        error.add_note(f"the audit event could not be written either: {audit_error}")


@contextmanager
def operation(
    ctx: Context,
    action: str,
    target_type: str,
    target_id: str | None,
    *,
    write: bool = True,
    audit_success: bool = True,
) -> Iterator[Operation]:
    """Run one use case atomically.

    A successful write and its audit event commit together. A refusal rolls everything back
    and is then recorded separately.
    """
    op = Operation(ctx, action, target_type, target_id, ctx.clock().isoformat())
    try:
        with transaction(ctx.conn, write=write):
            identity.require_active_session(ctx.conn, ctx.actor, op.now)
            yield op
            if write and audit_success:
                _record(op, op.outcome, None)
        if not write and audit_success:
            with transaction(ctx.conn):
                _record(op, op.outcome, None)
    except EngflowError as error:
        _record_failure(op, error, error.audit_outcome, error.audit_reason)
        raise
    except Exception as error:
        op.details["error_type"] = type(error).__name__
        _record_failure(op, error, "failed", "unexpected_error")
        raise
