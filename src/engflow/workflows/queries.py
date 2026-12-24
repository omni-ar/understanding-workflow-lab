"""Read-only lookups. Denied reads are audited; successful ones are not."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

from engflow.context import Context
from engflow.domain import validation
from engflow.domain.plans import RevisionRef
from engflow.errors import AmbiguousReferenceError, not_found
from engflow.security import policy
from engflow.store import repo
from engflow.workflows.operation import Operation, operation

MAX_CANDIDATES = 20
MAX_SEARCH_RESULTS = 20
# Words that carry no meaning in a part search. Short words are dropped anyway.
_SEARCH_STOPWORDS = frozenset({"the", "and", "for", "with", "part", "parts", "revision"})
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
class OpenChangeRef:
    change_id: str
    status: str
    from_revision_id: str | None
    to_revision_id: str


@dataclass(frozen=True)
class PartMatch:
    id: str
    name: str
    kind: str
    project_id: str
    released_revision_id: str | None
    open_changes: tuple[OpenChangeRef, ...]


@dataclass(frozen=True)
class SearchResult:
    query: str
    matches: tuple[PartMatch, ...]
    truncated: bool


@dataclass(frozen=True)
class RevisionView:
    revision: repo.PartRevision
    all_revisions: tuple[RevisionRef, ...]
    document_revision_ids: tuple[str, ...]
    restricted_results_omitted: bool
    open_changes: tuple[OpenChangeRef, ...]


@dataclass(frozen=True)
class RelatedDocuments:
    part_revision_id: str
    documents: tuple[DocumentView, ...]
    restricted_results_omitted: bool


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


def _open_changes(op: Operation, part_id: str) -> tuple[OpenChangeRef, ...]:
    # A change always belongs to its part's project, so a visible part means visible changes.
    return tuple(OpenChangeRef(*row) for row in repo.open_changes_for_part(op.conn, part_id))


def _word_matches(op: Operation, text: str) -> list[repo.Part]:
    """Fallback: parts whose name contains the most query words (three letters or more)."""
    words = {w for w in re.findall(r"[a-z0-9]+", text.lower()) if len(w) >= 3}
    words -= _SEARCH_STOPWORDS
    scored = []
    for part in repo.all_parts(op.conn):
        name = part.name.lower()
        score = sum(1 for word in words if word in name)
        if score:
            scored.append((-score, part.id, part))
    return [part for _, _, part in sorted(scored)]


def search_parts(ctx: Context, text: str, limit: int = MAX_SEARCH_RESULTS) -> SearchResult:
    """List visible parts whose id equals, or whose name contains, the text.

    If nothing matches the whole phrase, fall back to the parts whose names contain the most
    of its words, best first. Unlike resolve_part this never asks for clarification: listing
    candidates is its purpose.
    """
    with operation(ctx, "part.search", "part", None, write=False, audit_success=False) as op:
        text = validation.text(text, "search text")
        limit = max(1, min(limit, MAX_SEARCH_RESULTS))
        visible = [p for p in repo.parts_matching(op.conn, text) if op.can_read(p.project_id)]
        if not visible:
            visible = [p for p in _word_matches(op, text) if op.can_read(p.project_id)]
        matches = []
        for part in visible[:limit]:
            released = [
                r.id for r in repo.revisions_of(op.conn, part.id) if r.lifecycle_state == "released"
            ]
            matches.append(
                PartMatch(
                    part.id,
                    part.name,
                    part.kind,
                    part.project_id,
                    released[0] if released else None,
                    _open_changes(op, part.id),
                )
            )
        return SearchResult(text, tuple(matches), truncated=len(visible) > limit)


def _visible_documents(op: Operation, revision_id: str) -> tuple[list[repo.DocumentRevision], bool]:
    linked = repo.documents_for_part_revision(op.conn, revision_id)
    visible = [doc for doc in linked if op.can_read(doc.project_id)]
    return visible, len(visible) < len(linked)


def get_revision(ctx: Context, revision_id: str) -> RevisionView:
    with operation(
        ctx, "revision.read", "part_revision", revision_id, write=False, audit_success=False
    ) as op:
        revision = op.revision(revision_id)
        documents, hidden = _visible_documents(op, revision.id)
        return RevisionView(
            revision,
            tuple(ref(r) for r in repo.revisions_of(op.conn, revision.part_id)),
            tuple(doc.id for doc in documents),
            hidden,
            _open_changes(op, revision.part_id),
        )


def _document_view(doc: repo.DocumentRevision) -> DocumentView:
    return DocumentView(
        doc.id, doc.title, doc.status, doc.version, doc.content_sha256, "untrusted_data", doc.body
    )


def get_related_documents(ctx: Context, revision_id: str) -> RelatedDocuments:
    """Documents linked to one part revision, with their text labelled as data."""
    with operation(
        ctx, "document.list", "part_revision", revision_id, write=False, audit_success=False
    ) as op:
        revision = op.revision(revision_id)
        documents, hidden = _visible_documents(op, revision.id)
        return RelatedDocuments(
            revision.id, tuple(_document_view(doc) for doc in documents), hidden
        )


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
        return _document_view(op.document_revision(document_revision_id))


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
