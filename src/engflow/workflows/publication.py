"""Workflow B: draft, submit, decide and publish a versioned document snapshot.

Publishing produces a document. It never changes the lifecycle state of a part.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from engflow.context import Context, new_id
from engflow.domain import lifecycle, validation
from engflow.domain.plans import (
    PlannedChild,
    PlannedPart,
    PublicationPlan,
    render_artifact,
    sha256_text,
)
from engflow.errors import (
    AccessDeniedError,
    AmbiguousReferenceError,
    ApprovalRequiredError,
    DecisionConflictError,
    DuplicateRequestError,
    NotReadyError,
    SelfApprovalError,
    StalePlanError,
    StaleVersionError,
)
from engflow.security import policy
from engflow.store import repo
from engflow.workflows import idempotency
from engflow.workflows.changes import check_decision, insert_decision
from engflow.workflows.operation import Operation, operation

_NEXT_STEP = {
    "draft": "the requester submits it for approval",
    "submitted": "an approver other than the requester reviews the preview and decides",
    "approved": "a publisher executes it",
    "rejected": "none; draft a new request after addressing the reason",
    "published": "none",
    "stale": "none; the underlying records changed, so draft a new request",
}


@dataclass(frozen=True)
class PublicationView:
    id: str
    status: str
    version: int
    requested_by: str
    plan_hash: str
    plan: dict[str, Any]
    plan_is_current: bool
    preview: str | None
    decision: repo.Decision | None
    failure_reason: str | None
    next_step: str
    next_actors: tuple[str, ...]
    replayed: bool


@dataclass(frozen=True)
class PublishResult:
    artifact: repo.Artifact
    replayed: bool


@dataclass(frozen=True)
class Verification:
    publication_id: str
    checks: dict[str, bool]

    @property
    def ok(self) -> bool:
        return all(self.checks.values())


def _build_plan(
    op: Operation, change: repo.Change, doc: repo.DocumentRevision
) -> tuple[PublicationPlan, str]:
    """Derive the plan and exact output from current records, or list every blocker."""
    failures = []
    if change.status not in ("approved", "applied"):
        failures.append(f"change {change.id} is {change.status}, not approved")
    if doc.status != "approved":
        failures.append(f"document {doc.id} is {doc.status}, not approved")
    if doc.project_id != change.project_id:
        failures.append("the document and the change belong to different projects")

    linked = {
        row["part_revision_id"]
        for row in op.conn.execute(
            "SELECT part_revision_id FROM document_part_links WHERE document_revision_id = ?",
            (doc.id,),
        )
    }
    covered = [item for item in change.items if item.to_revision_id in linked]
    if not covered:
        failures.append(f"document {doc.id} is not linked to a revision introduced by {change.id}")

    introduced = {item.to_revision_id for item in change.items}
    parts = []
    for item in covered:
        rev = op.revision(item.to_revision_id)
        reviewed = rev.lifecycle_state == "in_review" and rev.version == item.pinned_to_version
        if not (reviewed or rev.lifecycle_state == "released"):
            failures.append(
                f"{rev.id} (state {rev.lifecycle_state}, version {rev.version}) is not the "
                f"content submitted at version {item.pinned_to_version}"
            )
        children = []
        for child, quantity in repo.children(op.conn, rev.id):
            if child.lifecycle_state != "released" and child.id not in introduced:
                failures.append(
                    f"{rev.id} uses a child that is {child.lifecycle_state}"
                    if op.can_read(child.project_id)
                    else f"{rev.id} uses a component outside your access"
                )
            children.append(
                PlannedChild(
                    child.id, child.project_id, child.lifecycle_state, child.version, quantity
                )
            )
        parts.append(
            PlannedPart(rev.id, rev.name, rev.lifecycle_state, rev.version, tuple(children))
        )
    if failures:
        raise NotReadyError("the publication is not ready", failures)

    content = render_artifact(
        title=doc.title,
        document_revision_id=doc.id,
        body=doc.body,
        change_id=change.id,
        parts=tuple(parts),
    )
    plan = PublicationPlan(
        change.project_id,
        change.id,
        change.status,
        change.version,
        doc.document_id,
        doc.id,
        doc.version,
        doc.content_sha256,
        tuple(parts),
        sha256_text(content),
    )
    return plan, content


def _require_children_readable(op: Operation, plan_json: str) -> None:
    """A plan lists BOM children, which may belong to a project this actor cannot see."""
    plan = json.loads(plan_json)
    projects = {child["project_id"] for part in plan["parts"] for child in part["children"]}
    if not all(op.can_read(project) for project in projects):
        raise AccessDeniedError("this publication includes components outside your access")


def _load(op: Operation, publication_id: str, capability: str) -> repo.Publication:
    publication = op.publication(publication_id, capability)
    _require_children_readable(op, publication.plan_json)
    op.details["plan_hash"] = publication.plan_hash
    return publication


def _rebuild(op: Operation, publication: repo.Publication) -> tuple[PublicationPlan, str]:
    """Recompute the plan; any difference means the reviewed plan no longer holds."""
    change = op.change(publication.change_id)
    doc = op.document_revision(publication.document_revision_id)
    try:
        plan, content = _build_plan(op, change, doc)
    except NotReadyError as error:
        raise StalePlanError("no longer ready: " + "; ".join(error.failures)) from error
    if plan.plan_hash != publication.plan_hash:
        raise StalePlanError("records changed after this plan was drafted; draft a new request")
    return plan, content


def _mark_stale(ctx: Context, publication_id: str) -> None:
    """Make staleness an explicit terminal status. Versions only increase, so it is final."""
    with operation(ctx, "publication.invalidate", "publication", publication_id) as op:
        publication = op.publication(publication_id)
        op.details["plan_hash"] = publication.plan_hash
        if "stale" in lifecycle.PUBLICATION[publication.status]:
            repo.set_publication_status(
                op.conn,
                publication.id,
                "stale",
                expected_version=publication.version,
                now=op.now,
                failure_reason=StalePlanError.code,
            )


def _next_actors(op: Operation, publication: repo.Publication) -> tuple[str, ...]:
    project, requester = publication.project_id, publication.requested_by
    if publication.status == "draft":
        return tuple(u for u in op.next_actors(policy.DRAFT_PUBLICATION, project) if u == requester)
    if publication.status == "submitted":
        return op.next_actors(policy.DECIDE_PUBLICATION, project, excluding=requester)
    if publication.status == "approved":
        return op.next_actors(policy.EXECUTE_PUBLICATION, project)
    return ()


def _view(
    op: Operation, publication: repo.Publication, *, replayed: bool = False
) -> PublicationView:
    artifact = repo.artifact_for(op.conn, publication.id)
    current, preview = True, None
    if artifact:
        preview = artifact.content
    else:
        try:
            _, preview = _rebuild(op, publication)
        except StalePlanError:
            current = False
    return PublicationView(
        publication.id,
        publication.status,
        publication.version,
        publication.requested_by,
        publication.plan_hash,
        json.loads(publication.plan_json),
        current,
        preview,
        repo.publication_decision(op.conn, publication.id),
        publication.failure_reason,
        _NEXT_STEP[publication.status],
        _next_actors(op, publication),
        replayed,
    )


def _choose_document(op: Operation, change: repo.Change) -> repo.DocumentRevision:
    """Pick the only approved document for the change; never guess between several."""
    candidates = {
        doc.id: doc
        for item in change.items
        for doc in repo.documents_for_part_revision(op.conn, item.to_revision_id)
        if doc.status == "approved" and op.can_read(doc.project_id)
    }
    if not candidates:
        raise NotReadyError(
            "the publication is not ready",
            [f"no approved document is linked to a revision introduced by {change.id}"],
        )
    if len(candidates) > 1:
        raise AmbiguousReferenceError(
            f"{change.id} has {len(candidates)} approved documents; name one", sorted(candidates)
        )
    return next(iter(candidates.values()))


def draft_publication(
    ctx: Context, change_id: str, key: str, document_revision_id: str | None = None
) -> PublicationView:
    """Create a reviewable request. This cannot approve or publish anything."""
    with operation(ctx, "publication.draft", "publication", None) as op:
        change = op.change(change_id, policy.DRAFT_PUBLICATION)
        payload = {"change": change.id, "document": document_revision_id}
        existing = idempotency.previous_result(op, key, payload)
        if existing:
            op.target_id, op.outcome = existing, "replayed"
            return _view(op, _load(op, existing, policy.READ), replayed=True)

        doc = (
            op.document_revision(document_revision_id)
            if document_revision_id
            else _choose_document(op, change)
        )
        plan, _ = _build_plan(op, change, doc)
        _require_children_readable(op, plan.to_json())
        duplicate = repo.live_publication_for(op.conn, change.id, doc.id)
        if duplicate:
            raise DuplicateRequestError(f"{duplicate} already covers {change.id} and {doc.id}")

        publication_id = new_id("PUB")
        op.target_id = publication_id
        op.conn.execute(
            "INSERT INTO publication_requests (id, project_id, change_id, document_revision_id, "
            "status, plan_json, plan_hash, requested_by, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, 'draft', ?, ?, ?, ?, ?)",
            (
                publication_id,
                change.project_id,
                change.id,
                doc.id,
                plan.to_json(),
                plan.plan_hash,
                op.user_id,
                op.now,
                op.now,
            ),
        )
        idempotency.remember(op, key, payload, publication_id)
        op.details.update(document_revision_id=doc.id, change_version=change.version)
        return _view(op, _load(op, publication_id, policy.READ))


def get_publication(ctx: Context, publication_id: str) -> PublicationView:
    with operation(
        ctx, "publication.read", "publication", publication_id, write=False, audit_success=False
    ) as op:
        return _view(op, _load(op, publication_id, policy.READ))


def submit_publication(ctx: Context, publication_id: str) -> PublicationView:
    try:
        with operation(ctx, "publication.submit", "publication", publication_id) as op:
            publication = _load(op, publication_id, policy.DRAFT_PUBLICATION)
            if publication.requested_by != op.user_id:
                raise AccessDeniedError("only the requester can submit this publication")
            lifecycle.check_transition(
                lifecycle.PUBLICATION, publication.id, publication.status, "submitted"
            )
            _rebuild(op, publication)
            repo.set_publication_status(
                op.conn,
                publication.id,
                "submitted",
                expected_version=publication.version,
                now=op.now,
            )
            return _view(op, op.publication(publication.id))
    except StalePlanError:
        _mark_stale(ctx, publication_id)
        raise


def decide_publication(
    ctx: Context, publication_id: str, decision: str, reason: str, *, reviewed_hash: str
) -> PublicationView:
    """Record a human decision about one exact plan, named by its hash."""
    try:
        with operation(ctx, "publication.decide", "publication", publication_id) as op:
            publication = _load(op, publication_id, policy.DECIDE_PUBLICATION)
            check_decision(decision)
            reason = validation.text(reason, "reason")
            op.details["decision"] = decision
            if publication.requested_by == op.user_id:
                raise SelfApprovalError("a requester cannot decide their own publication")
            if publication.status in ("approved", "rejected", "published"):
                raise DecisionConflictError(
                    f"{publication.id} was already decided: {publication.status}"
                )
            lifecycle.check_transition(
                lifecycle.PUBLICATION, publication.id, publication.status, decision
            )
            if reviewed_hash != publication.plan_hash:
                raise StaleVersionError("the hash you reviewed is not this request's plan hash")
            if decision == "approved":
                _rebuild(op, publication)
            insert_decision(
                op,
                publication_id=publication.id,
                decision=decision,
                reviewed_hash=reviewed_hash,
                reason=reason,
            )
            repo.set_publication_status(
                op.conn,
                publication.id,
                decision,
                expected_version=publication.version,
                now=op.now,
            )
            return _view(op, op.publication(publication.id))
    except StalePlanError:
        _mark_stale(ctx, publication_id)
        raise


def publish(ctx: Context, publication_id: str) -> PublishResult:
    """Create the artifact once. A retry returns the artifact that already exists.

    The artifact, the status change and the audit event share one transaction, so a crash
    leaves either all of them or none, and repeating the call is safe.
    """
    try:
        with operation(ctx, "publication.publish", "publication", publication_id) as op:
            publication = _load(op, publication_id, policy.EXECUTE_PUBLICATION)
            existing = repo.artifact_for(op.conn, publication.id)
            if existing:
                op.outcome = "replayed"
                op.details["artifact_id"] = existing.id
                return PublishResult(existing, replayed=True)
            if publication.status in ("draft", "submitted"):
                raise ApprovalRequiredError(f"{publication.id} has not been approved")
            lifecycle.check_transition(
                lifecycle.PUBLICATION, publication.id, publication.status, "published"
            )
            decision = repo.publication_decision(op.conn, publication.id)
            if (
                decision is None
                or decision.decision != "approved"
                or decision.reviewed_hash != publication.plan_hash
                or decision.decided_by == publication.requested_by
            ):
                raise ApprovalRequiredError(f"{publication.id} has no valid approval on record")
            plan, content = _rebuild(op, publication)
            artifact = repo.Artifact(
                new_id("ART"),
                publication.id,
                plan.document_id,
                repo.next_snapshot_version(op.conn, plan.document_id),
                content,
                plan.artifact_sha256,
                op.user_id,
                op.now,
            )
            repo.insert_artifact(op.conn, artifact)
            repo.set_publication_status(
                op.conn,
                publication.id,
                "published",
                expected_version=publication.version,
                now=op.now,
            )
            op.details.update(
                artifact_id=artifact.id,
                artifact_sha256=artifact.content_sha256,
                snapshot_version=artifact.snapshot_version,
            )
            return PublishResult(artifact, replayed=False)
    except StalePlanError:
        _mark_stale(ctx, publication_id)
        raise


def verify_publication(ctx: Context, publication_id: str) -> Verification:
    """Re-read stored state after the fact instead of trusting the publish call's answer."""
    with operation(
        ctx, "publication.verify", "publication", publication_id, write=False, audit_success=False
    ) as op:
        publication = _load(op, publication_id, policy.READ)
        artifact = repo.artifact_for(op.conn, publication.id)
        decision = repo.publication_decision(op.conn, publication.id)
        plan = json.loads(publication.plan_json)
        return Verification(
            publication.id,
            {
                "status_is_published": publication.status == "published",
                "artifact_exists": artifact is not None,
                "content_matches_its_hash": artifact is not None
                and sha256_text(artifact.content) == artifact.content_sha256,
                "content_is_what_was_approved": artifact is not None
                and artifact.content_sha256 == plan["artifact_sha256"],
                "plan_matches_its_hash": sha256_text(publication.plan_json)
                == publication.plan_hash,
                "approved_by_someone_else": decision is not None
                and decision.decision == "approved"
                and decision.reviewed_hash == publication.plan_hash
                and decision.decided_by != publication.requested_by,
            },
        )
