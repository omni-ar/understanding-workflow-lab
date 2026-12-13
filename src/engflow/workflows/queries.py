"""Read-only lookups. Denied reads are audited; successful ones are not."""

from __future__ import annotations

import json
from dataclasses import dataclass

from engflow.context import Context
from engflow.domain import validation
from engflow.domain.plans import RevisionRef
from engflow.errors import AmbiguousReferenceError, not_found
from engflow.security import policy
from engflow.store import repo
from engflow.workflows.operation import Operation, operation

MAX_CANDIDATES = 20
MAX_AUDIT_ROWS = 200


@dataclass(frozen=True)
class PartView:
    part: repo.Part
    revisions: tuple[repo.PartRevision, ...]


@dataclass(frozen=True)
class BomLine:
    revision_id: str
    name: str
    lifecycle_state: str
    quantity: int


@dataclass(frozen=True)
class BomView:
    parent: RevisionRef
    lines: tuple[BomLine, ...]
    restricted_results_omitted: bool


@dataclass(frozen=True)
class DocumentView:
    document_revision_id: str
    title: str
    status: str
    version: int
    content_sha256: str
    content_trust: str
    content: str


@dataclass(frozen=True)
class AuditView:
    id: int
    occurred_at: str
    correlation_id: str
    actor_id: str | None
    action: str
    target_id: str | None
    outcome: str
    reason_code: str | None
    details: dict[str, object]


def ref(revision: repo.PartRevision) -> RevisionRef:
    return RevisionRef(revision.id, revision.name, revision.lifecycle_state, revision.version)


def resolve_part(op: Operation, text: str) -> repo.Part:
    """Find exactly one visible part by id or name, or ask for clarification."""
    text = validation.text(text, "part reference")
    visible = [p for p in repo.parts_matching(op.conn, text) if op.can_read(p.project_id)]
    exact = [p for p in visible if text.lower() in (p.id.lower(), p.name.lower())]
    matches = exact or visible
    if not matches:
        raise not_found("part", text)
    if len(matches) > 1:
        candidates = [f"{p.id} {p.name}" for p in matches[:MAX_CANDIDATES]]
        raise AmbiguousReferenceError(
            f"{text!r} matches {len(matches)} parts; use an exact id", candidates
        )
    op.require(policy.READ, matches[0].project_id, "part", text)
    return matches[0]


def get_part(ctx: Context, reference: str) -> PartView:
    with operation(ctx, "part.read", "part", None, write=False, audit_success=False) as op:
        found = resolve_part(op, reference)
        return PartView(found, tuple(repo.revisions_of(op.conn, found.id)))


def get_bom(ctx: Context, revision_id: str) -> BomView:
    with operation(
        ctx, "bom.read", "part_revision", revision_id, write=False, audit_success=False
    ) as op:
        parent = op.revision(revision_id)
        rows = repo.children(op.conn, parent.id)
        visible = [(child, qty) for child, qty in rows if op.can_read(child.project_id)]
        return BomView(
            ref(parent),
            tuple(BomLine(c.id, c.name, c.lifecycle_state, qty) for c, qty in visible),
            restricted_results_omitted=len(visible) < len(rows),
        )


def get_document(ctx: Context, document_revision_id: str) -> DocumentView:
    """Return document text labelled as data. Nothing in engflow interprets that text."""
    with operation(
        ctx,
        "document.read",
        "document_revision",
        document_revision_id,
        write=False,
        audit_success=False,
    ) as op:
        doc = op.document_revision(document_revision_id)
        return DocumentView(
            doc.id,
            doc.title,
            doc.status,
            doc.version,
            doc.content_sha256,
            "untrusted_data",
            doc.body,
        )


def list_audit(ctx: Context, project_id: str, limit: int = 50) -> tuple[AuditView, ...]:
    with operation(
        ctx, "audit.read", "project", project_id, write=False, audit_success=False
    ) as op:
        validation.identifier(project_id, "project id")
        op.require(policy.READ_AUDIT, project_id, "project", project_id)
        rows = op.conn.execute(
            "SELECT id, occurred_at, correlation_id, actor_id, action, target_id, outcome, "
            "reason_code, details_json FROM audit_events WHERE project_id = ? "
            "ORDER BY id DESC LIMIT ?",
            (project_id, max(1, min(limit, MAX_AUDIT_ROWS))),
        ).fetchall()
        return tuple(
            AuditView(
                id=row["id"],
                occurred_at=row["occurred_at"],
                correlation_id=row["correlation_id"],
                actor_id=row["actor_id"],
                action=row["action"],
                target_id=row["target_id"],
                outcome=row["outcome"],
                reason_code=row["reason_code"],
                details=json.loads(row["details_json"]),
            )
            for row in reversed(rows)
        )
