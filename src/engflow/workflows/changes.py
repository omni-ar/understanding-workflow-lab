"""Change control: prepare, submit, decide, apply. Each step is a separate operation."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import asdict, dataclass

from engflow.context import Context, new_id
from engflow.domain import lifecycle, validation
from engflow.domain.plans import canonical_json, sha256_text
from engflow.errors import (
    AccessDeniedError,
    DecisionConflictError,
    DuplicateRequestError,
    InvalidInputError,
    NotReadyError,
    SelfApprovalError,
    StaleVersionError,
)
from engflow.security import policy
from engflow.store import repo
from engflow.workflows import idempotency
from engflow.workflows.operation import Operation, operation

MAX_ITEMS = 50
DECISIONS = ("approved", "rejected")
_NEXT_STEP = {
    "draft": "the requester submits it once every new revision is in_review",
    "submitted": "an approver other than the requester decides",
    "approved": "an engineer applies it, which releases the new revisions",
    "rejected": "none; prepare a new change after addressing the reason",
    "applied": "none",
}


@dataclass(frozen=True)
class ChangeStatus:
    change: repo.Change
    next_step: str
    next_actors: tuple[str, ...]


@dataclass(frozen=True)
class Replacement:
    from_revision_id: str | None
    to_revision_id: str


def check_decision(decision: str) -> str:
    if decision not in DECISIONS:
        raise InvalidInputError(f"decision must be one of {DECISIONS}")
    return decision


def insert_decision(
    op: Operation,
    *,
    change_id: str | None = None,
    publication_id: str | None = None,
    decision: str,
    reviewed_hash: str,
    reason: str,
) -> None:
    op.conn.execute(
        "INSERT INTO approval_decisions VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            new_id("dec"),
            change_id,
            publication_id,
            decision,
            op.user_id,
            reviewed_hash,
            reason,
            op.now,
        ),
    )


def create_change(
    ctx: Context, project_id: str, title: str, items: Sequence[Replacement], key: str
) -> repo.Change:
    with operation(ctx, "change.create", "change", None) as op:
        validation.identifier(project_id, "project id")
        op.require(policy.PREPARE_CHANGE, project_id, "project", project_id)
        title = validation.text(title, "title")
        if not 1 <= len(items) <= MAX_ITEMS:
            raise InvalidInputError(f"a change needs 1-{MAX_ITEMS} items")
        payload = {"project": project_id, "title": title, "items": [asdict(i) for i in items]}
        existing = idempotency.previous_result(op, key, payload)
        if existing:
            op.target_id, op.outcome = existing, "replayed"
            return op.change(existing)

        rows: dict[str, tuple[str | None, str]] = {}
        for item in items:
            new = op.revision(item.to_revision_id)
            if new.project_id != project_id:
                raise InvalidInputError(f"{new.id} belongs to another project")
            if new.part_id in rows:
                raise InvalidInputError(f"{new.part_id} appears more than once")
            released = [
                r.id
                for r in repo.revisions_of(op.conn, new.part_id)
                if r.lifecycle_state == "released"
            ]
            current = released[0] if released else None
            if item.from_revision_id != current:
                raise InvalidInputError(f"the released revision of {new.part_id} is {current}")
            if new.lifecycle_state not in ("in_work", "in_review"):
                raise InvalidInputError(f"{new.id} is {new.lifecycle_state}")
            # Two open changes for one revision could be approved with different content in
            # mind. Same project as the change, so naming the other change discloses nothing.
            other = repo.open_change_proposing(op.conn, new.id)
            if other:
                raise DuplicateRequestError(f"{other} already proposes {new.id}")
            rows[new.part_id] = (current, new.id)

        change_id = new_id("CR")
        op.conn.execute(
            "INSERT INTO change_requests VALUES (?, ?, ?, 'draft', 1, ?, ?, ?)",
            (change_id, project_id, title, op.user_id, op.now, op.now),
        )
        op.conn.executemany(
            "INSERT INTO change_items VALUES (?, ?, ?, ?, NULL, NULL)",
            [(change_id, part_id, old, to) for part_id, (old, to) in rows.items()],
        )
        idempotency.remember(op, key, payload, change_id)
        op.target_id = change_id
        return op.change(change_id)


def get_change(ctx: Context, change_id: str) -> repo.Change:
    with operation(ctx, "change.read", "change", change_id, write=False, audit_success=False) as op:
        return op.change(change_id)


def get_change_status(ctx: Context, change_id: str) -> ChangeStatus:
    """The change plus what happens next and who may do it."""
    with operation(ctx, "change.read", "change", change_id, write=False, audit_success=False) as op:
        change = op.change(change_id)
        actors: tuple[str, ...] = ()
        if change.status == "draft":
            actors = tuple(
                u
                for u in op.next_actors(policy.PREPARE_CHANGE, change.project_id)
                if u == change.requested_by
            )
        elif change.status == "submitted":
            actors = op.next_actors(
                policy.DECIDE_CHANGE, change.project_id, excluding=change.requested_by
            )
        elif change.status == "approved":
            actors = op.next_actors(policy.APPLY_CHANGE, change.project_id)
        return ChangeStatus(change, _NEXT_STEP[change.status], actors)


def submit_change(ctx: Context, change_id: str, *, expected_version: int) -> repo.Change:
    """Freeze what is being proposed by pinning the exact version of every revision."""
    with operation(ctx, "change.submit", "change", change_id) as op:
        change = op.change(change_id, policy.PREPARE_CHANGE)
        if change.requested_by != op.user_id:
            raise AccessDeniedError("only the requester can submit this change")
        lifecycle.check_transition(lifecycle.CHANGE, change.id, change.status, "submitted")
        for item in change.items:
            new = op.revision(item.to_revision_id)
            if new.lifecycle_state != "in_review":
                raise NotReadyError(
                    "every new revision must be in_review before submission",
                    [f"{new.id} is {new.lifecycle_state}"],
                )
            old = op.revision(item.from_revision_id) if item.from_revision_id else None
            op.conn.execute(
                "UPDATE change_items SET pinned_from_version = ?, pinned_to_version = ? "
                "WHERE change_id = ? AND part_id = ?",
                (old.version if old else None, new.version, change.id, item.part_id),
            )
        repo.set_change_status(
            op.conn, change.id, "submitted", expected_version=expected_version, now=op.now
        )
        op.details["change_version"] = expected_version + 1
        return op.change(change.id)


def _check_pins(op: Operation, change: repo.Change) -> None:
    """Refuse if any revision was edited after submission."""
    for item in change.items:
        pinned = [(item.to_revision_id, item.pinned_to_version)]
        if item.from_revision_id:
            pinned.append((item.from_revision_id, item.pinned_from_version))
        for revision_id, version in pinned:
            if op.revision(revision_id).version != version:
                raise StaleVersionError(f"{revision_id} was modified after submission")


def decide_change(
    ctx: Context, change_id: str, decision: str, reason: str, *, expected_version: int
) -> repo.Change:
    with operation(ctx, "change.decide", "change", change_id) as op:
        change = op.change(change_id, policy.DECIDE_CHANGE)
        check_decision(decision)
        reason = validation.text(reason, "reason")
        op.details.update(decision=decision, change_version=expected_version)
        if change.requested_by == op.user_id:
            raise SelfApprovalError("a requester cannot decide their own change")
        if change.status in ("approved", "rejected", "applied"):
            raise DecisionConflictError(f"{change.id} was already decided: {change.status}")
        lifecycle.check_transition(lifecycle.CHANGE, change.id, change.status, decision)
        if decision == "approved":
            _check_pins(op, change)
        repo.set_change_status(
            op.conn, change.id, decision, expected_version=expected_version, now=op.now
        )
        insert_decision(
            op,
            change_id=change.id,
            decision=decision,
            reviewed_hash=sha256_text(canonical_json(asdict(change))),
            reason=reason,
        )
        return op.change(change.id)


def apply_change(ctx: Context, change_id: str, *, expected_version: int) -> repo.Change:
    """Release the new revisions and supersede the old ones, all or nothing."""
    with operation(ctx, "change.apply", "change", change_id) as op:
        change = op.change(change_id, policy.APPLY_CHANGE)
        lifecycle.check_transition(lifecycle.CHANGE, change.id, change.status, "applied")
        _check_pins(op, change)
        introduced = sorted(item.to_revision_id for item in change.items)
        blocked = [
            f"{parent_id} uses a child that is {child.lifecycle_state}"
            for parent_id in introduced
            for child, _ in repo.children(op.conn, parent_id)
            if child.lifecycle_state != "released" and child.id not in introduced
        ]
        if blocked:
            raise NotReadyError("a released assembly may only use released children", blocked)
        for item in change.items:
            # Supersede first: the schema allows one released revision per part.
            if item.from_revision_id:
                _move(op, item.from_revision_id, "superseded")
            _move(op, item.to_revision_id, "released")
        repo.set_change_status(
            op.conn, change.id, "applied", expected_version=expected_version, now=op.now
        )
        op.details["change_version"] = expected_version + 1
        return op.change(change.id)


def _move(op: Operation, revision_id: str, state: str) -> None:
    current = op.revision(revision_id)
    lifecycle.check_transition(lifecycle.PART_REVISION, current.id, current.lifecycle_state, state)
    repo.set_revision_state(
        op.conn, current.id, state, expected_version=current.version, now=op.now
    )
