"""Workflow A: what is affected if one revision of a part replaces another?"""

from __future__ import annotations

from dataclasses import dataclass

from engflow.context import Context
from engflow.domain import validation
from engflow.domain.plans import AffectedAssembly, AffectedDocument, ImpactReport
from engflow.errors import InvalidInputError, not_found
from engflow.store import repo
from engflow.workflows.operation import Operation, operation
from engflow.workflows.queries import ref, resolve_part

MAX_DEPTH = 12
MAX_ASSEMBLIES = 500


@dataclass(frozen=True)
class WhereUsed:
    assemblies: tuple[AffectedAssembly, ...]
    restricted: bool
    truncated: bool


def _action_for(lifecycle_state: str) -> str:
    if lifecycle_state == "in_work":
        return "edit_bom"
    if lifecycle_state in ("in_review", "released"):
        return "new_revision_required"  # its BOM is frozen
    return "none_historical"


def where_used(op: Operation, start: str) -> WhereUsed:
    """Breadth-first walk up the BOM, so each assembly is reported by a shortest path.

    The walk does not continue through an assembly the actor cannot see. Anything above it is
    unknown to them, which is why the result carries a `restricted` flag.
    """
    found: dict[str, AffectedAssembly] = {}
    paths: dict[str, tuple[str, ...]] = {start: (start,)}
    frontier = [start]
    restricted = False
    for depth in range(1, MAX_DEPTH + 1):
        next_frontier: list[str] = []
        for child_id in frontier:
            for parent, quantity in repo.parents(op.conn, child_id):
                if not op.can_read(parent.project_id):
                    restricted = True
                    continue
                if parent.id in paths:
                    continue
                if len(found) >= MAX_ASSEMBLIES:
                    return WhereUsed(tuple(found.values()), restricted, truncated=True)
                paths[parent.id] = (*paths[child_id], parent.id)
                found[parent.id] = AffectedAssembly(
                    parent.id,
                    parent.name,
                    parent.lifecycle_state,
                    parent.version,
                    depth,
                    paths[parent.id],
                    quantity,
                    _action_for(parent.lifecycle_state),
                )
                next_frontier.append(parent.id)
        if not next_frontier:
            return WhereUsed(tuple(found.values()), restricted, truncated=False)
        frontier = next_frontier
    more = any(repo.parents(op.conn, revision_id) for revision_id in frontier)
    return WhereUsed(tuple(found.values()), restricted, truncated=more)


def get_where_used(ctx: Context, revision_id: str) -> WhereUsed:
    """Every visible assembly that contains this exact revision, at any depth."""
    with operation(
        ctx, "bom.where_used", "part_revision", revision_id, write=False, audit_success=False
    ) as op:
        return where_used(op, op.revision(revision_id).id)


def _documents(op: Operation, revision_ids: list[str]) -> tuple[list[AffectedDocument], bool]:
    links: dict[str, list[str]] = {}
    docs: dict[str, repo.DocumentRevision] = {}
    restricted = False
    for revision_id in revision_ids:
        for doc in repo.documents_for_part_revision(op.conn, revision_id):
            if not op.can_read(doc.project_id):
                restricted = True
                continue
            docs[doc.id] = doc
            links.setdefault(doc.id, []).append(revision_id)
    return [
        AffectedDocument(d.id, d.title, d.status, d.version, tuple(links[d.id]))
        for d in docs.values()
    ], restricted


def _pick(revisions: list[repo.PartRevision], label: str, part_id: str) -> repo.PartRevision:
    validation.identifier(label, "revision")
    for candidate in revisions:
        if candidate.revision.lower() == label.lower():
            return candidate
    raise not_found("part revision", f"{part_id}-{label}")


def analyze_impact(
    ctx: Context, part_reference: str, from_revision: str, to_revision: str
) -> ImpactReport:
    """Preview only: reads a consistent snapshot and proposes nothing on its own."""
    with operation(ctx, "impact.analyze", "part", None, write=False) as op:
        part = resolve_part(op, part_reference)
        op.target_id = part.id
        revisions = repo.revisions_of(op.conn, part.id)
        old = _pick(revisions, from_revision, part.id)
        new = _pick(revisions, to_revision, part.id)
        if old.id == new.id:
            raise InvalidInputError("the replacement must be a different revision")

        usage = where_used(op, old.id)
        documents, hidden_docs = _documents(
            op, [old.id, *(a.revision_id for a in usage.assemblies)]
        )
        replacement_documents, hidden_new_docs = _documents(op, [new.id])
        changes = repo.open_changes_touching(op.conn, (old.id, new.id))
        visible_changes = tuple(cid for cid, project in changes if op.can_read(project))
        restricted = (
            usage.restricted
            or hidden_docs
            or hidden_new_docs
            or len(visible_changes) < len(changes)
        )

        warnings = []
        if new.lifecycle_state != "released":
            warnings.append(f"{new.id} is {new.lifecycle_state}, not released")
        if not replacement_documents:
            warnings.append(f"no visible document is linked to {new.id}")
        if restricted:
            warnings.append("records outside your access were omitted; this preview is incomplete")
        if usage.truncated:
            warnings.append("traversal limit reached; this preview is incomplete")

        op.details.update(
            from_revision_id=old.id,
            to_revision_id=new.id,
            assemblies=len(usage.assemblies),
            documents=len(documents),
            restricted_results_omitted=restricted,
        )
        return ImpactReport(
            ref(old),
            ref(new),
            usage.assemblies,
            tuple(documents),
            tuple(replacement_documents),
            visible_changes,
            tuple(warnings),
            restricted,
            usage.truncated,
        )
