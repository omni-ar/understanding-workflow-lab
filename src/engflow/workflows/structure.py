"""Direct engineering edits: BOM edges and the revision states an engineer controls."""

from __future__ import annotations

from engflow.context import Context
from engflow.domain import lifecycle, validation
from engflow.errors import (
    BomCycleError,
    BomReferenceError,
    InvalidTransitionError,
    LimitExceededError,
    StaleVersionError,
)
from engflow.security import policy
from engflow.store import repo
from engflow.workflows.operation import Operation, operation

MAX_DESCENDANTS = 2000


def _contains_part(op: Operation, start: repo.PartRevision, part_id: str) -> bool:
    """Does `start`, at any depth, contain any revision of the part?

    Compared by part rather than revision: an assembly containing an older revision of itself
    is just as unbuildable. Refuses rather than guesses if the structure is too large.
    """
    seen = {start.id}
    stack = [start]
    while stack:
        current = stack.pop()
        if current.part_id == part_id:
            return True
        for child, _ in repo.children(op.conn, current.id):
            if child.id not in seen:
                if len(seen) >= MAX_DESCENDANTS:
                    raise LimitExceededError("structure too large to check for cycles")
                seen.add(child.id)
                stack.append(child)
    return False


def add_bom_edge(
    ctx: Context, parent_id: str, child_id: str, quantity: int, *, expected_version: int
) -> repo.PartRevision:
    """Add a child to an in_work assembly revision and advance the assembly's version."""
    with operation(ctx, "bom.add_child", "part_revision", parent_id) as op:
        parent = op.revision(parent_id, policy.EDIT_REVISION)
        child = op.revision(child_id)
        validation.quantity(quantity)
        op.details.update(child_revision_id=child.id, version=expected_version)
        if parent.kind != "assembly":
            raise BomReferenceError(f"{parent.id} is a component and cannot have children")
        if parent.lifecycle_state != "in_work":
            raise InvalidTransitionError(f"{parent.id} is {parent.lifecycle_state}; BOM is frozen")
        if parent.version != expected_version:
            raise StaleVersionError(f"{parent.id} is at version {parent.version}; reload it")
        if child.lifecycle_state in ("superseded", "obsolete"):
            raise BomReferenceError(f"{child.id} is {child.lifecycle_state}")
        siblings = {c.part_id for c, _ in repo.children(op.conn, parent.id)}
        if child.part_id in siblings:
            raise BomReferenceError(f"{parent.id} already uses a revision of {child.part_id}")
        if _contains_part(op, child, parent.part_id):
            raise BomCycleError(f"adding {child.id} would make {parent.part_id} contain itself")
        op.conn.execute("INSERT INTO bom_edges VALUES (?, ?, ?)", (parent.id, child.id, quantity))
        repo.touch_revision(op.conn, parent.id, expected_version=expected_version, now=op.now)
        return op.revision(parent.id)


def transition_revision(
    ctx: Context, revision_id: str, new_state: str, *, expected_version: int
) -> repo.PartRevision:
    with operation(ctx, "revision.transition", "part_revision", revision_id) as op:
        current = op.revision(revision_id, policy.EDIT_REVISION)
        if new_state not in lifecycle.DIRECT_REVISION_TARGETS:
            raise InvalidTransitionError(
                "only applying an approved change can release or supersede a revision"
            )
        op.details.update(new_state=new_state, version=expected_version)
        lifecycle.check_transition(
            lifecycle.PART_REVISION, current.id, current.lifecycle_state, new_state
        )
        repo.set_revision_state(
            op.conn, current.id, new_state, expected_version=expected_version, now=op.now
        )
        return op.revision(current.id)
