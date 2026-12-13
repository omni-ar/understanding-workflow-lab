from __future__ import annotations

import pytest

from conftest import As
from engflow.domain.plans import sha256_text
from engflow.errors import (
    AccessDeniedError,
    AmbiguousReferenceError,
    ApprovalRequiredError,
    DecisionConflictError,
    DuplicateRequestError,
    IdempotencyConflictError,
    InvalidTransitionError,
    NotReadyError,
    SelfApprovalError,
    StalePlanError,
    StaleVersionError,
)
from engflow.workflows import changes, publication, structure
from helpers import KEY, approved, last_audit, scalar, submitted


def test_authorized_sequence_end_to_end(as_user: As) -> None:
    mira, theo, paz = as_user("usr-mira"), as_user("usr-theo"), as_user("usr-paz")
    draft = publication.draft_publication(mira, "CR-1001", KEY)
    assert draft.status == "draft"
    assert draft.plan["document_revision_id"] == "DOC-100-2"
    assert draft.preview and "2 x NI-2003-A" in draft.preview
    assert scalar(mira, "SELECT COUNT(*) FROM publication_artifacts") == 0

    publication.submit_publication(mira, draft.id)
    publication.decide_publication(
        theo, draft.id, "approved", "reviewed", reviewed_hash=draft.plan_hash
    )
    result = publication.publish(paz, draft.id)
    assert not result.replayed
    assert result.artifact.content == draft.preview  # what was previewed is what came out
    assert result.artifact.content_sha256 == sha256_text(draft.preview)
    assert result.artifact.snapshot_version == 1
    assert publication.verify_publication(mira, draft.id).ok

    retry = publication.publish(paz, draft.id)
    assert retry.replayed and retry.artifact == result.artifact
    assert scalar(paz, "SELECT COUNT(*) FROM publication_artifacts") == 1
    assert last_audit(paz) == ("usr-paz", "publication.publish", "replayed", None)


def test_publishing_does_not_change_any_part_or_change_record(as_user: As) -> None:
    mira = as_user("usr-mira")
    pub = approved(mira, as_user("usr-theo"))
    parts = "SELECT group_concat(id || lifecycle_state || version) FROM part_revisions"
    change = "SELECT status || version FROM change_requests WHERE id = 'CR-1001'"
    before = scalar(mira, parts), scalar(mira, change)
    publication.publish(as_user("usr-paz"), pub.id)
    assert (scalar(mira, parts), scalar(mira, change)) == before


def test_refusal_sequence_without_approval(as_user: As) -> None:
    mira, paz = as_user("usr-mira"), as_user("usr-paz")
    draft = publication.draft_publication(mira, "CR-1001", KEY)
    with pytest.raises(ApprovalRequiredError):
        publication.publish(paz, draft.id)
    publication.submit_publication(mira, draft.id)
    with pytest.raises(ApprovalRequiredError):
        publication.publish(paz, draft.id)
    assert last_audit(paz) == ("usr-paz", "publication.publish", "refused", "approval_required")
    assert scalar(paz, "SELECT COUNT(*) FROM publication_artifacts") == 0


def test_rejected_request_cannot_be_published_or_reopened(as_user: As) -> None:
    mira, theo, paz = as_user("usr-mira"), as_user("usr-theo"), as_user("usr-paz")
    pub = submitted(mira)
    publication.decide_publication(theo, pub.id, "rejected", "no", reviewed_hash=pub.plan_hash)
    with pytest.raises(InvalidTransitionError):
        publication.publish(paz, pub.id)
    with pytest.raises(DecisionConflictError):
        publication.decide_publication(
            as_user("usr-ines"), pub.id, "approved", "yes", reviewed_hash=pub.plan_hash
        )
    # A rejection frees the slot for a new request under a new key.
    assert publication.draft_publication(mira, "CR-1001", "test-key-0002").id != pub.id


@pytest.mark.parametrize(
    ("change", "document", "expected"),
    [
        ("CR-1003", None, "CR-1003 is submitted, not approved"),
        ("CR-1005", "DOC-100-2", "CR-1005 is rejected, not approved"),
        ("CR-1002", None, "no approved document is linked"),
        ("CR-1001", "DOC-101-1", "not linked to a revision introduced by CR-1001"),
        ("CR-1001", "DOC-100-1", "DOC-100-1 is superseded, not approved"),
    ],
)
def test_unready_requests_are_refused_with_the_reason(
    as_user: As, change: str, document: str | None, expected: str
) -> None:
    mira = as_user("usr-mira")
    with pytest.raises(NotReadyError) as caught:
        publication.draft_publication(mira, change, KEY, document)
    assert expected in " ".join(caught.value.failures)
    assert scalar(mira, "SELECT COUNT(*) FROM publication_requests") == 0


def test_several_candidate_documents_need_a_choice(as_user: As) -> None:
    mira = as_user("usr-mira")
    mira.conn.execute("INSERT INTO document_part_links VALUES ('DOC-101-1', 'NI-1100-B')")
    with pytest.raises(AmbiguousReferenceError) as caught:
        publication.draft_publication(mira, "CR-1001", KEY)
    assert caught.value.candidates == ("DOC-100-2", "DOC-101-1")


def test_draft_idempotency(as_user: As) -> None:
    mira = as_user("usr-mira")
    first = publication.draft_publication(mira, "CR-1001", KEY)
    again = publication.draft_publication(mira, "CR-1001", KEY)
    assert again.id == first.id and again.replayed
    with pytest.raises(IdempotencyConflictError):
        publication.draft_publication(mira, "CR-1004", KEY)
    with pytest.raises(DuplicateRequestError):  # same output requested under a new key
        publication.draft_publication(mira, "CR-1001", "test-key-0002")
    # Keys are scoped to the actor, so Lena's use of the same key is a separate request.
    assert publication.draft_publication(as_user("usr-lena"), "CR-1004", KEY).id != first.id


def test_reusing_a_key_after_publication_returns_the_published_request(as_user: As) -> None:
    mira = as_user("usr-mira")
    pub = approved(mira, as_user("usr-theo"))
    publication.publish(as_user("usr-paz"), pub.id)
    again = publication.draft_publication(mira, "CR-1001", KEY)
    assert (again.id, again.status, again.replayed) == (pub.id, "published", True)


def test_self_approval_is_refused_even_with_every_role(as_user: As) -> None:
    lena = as_user("usr-lena")
    pub = submitted(lena)
    with pytest.raises(SelfApprovalError):
        publication.decide_publication(
            lena, pub.id, "approved", "fine", reviewed_hash=pub.plan_hash
        )
    with pytest.raises(ApprovalRequiredError):
        publication.publish(lena, pub.id)


def test_next_actors_name_who_may_act_and_exclude_the_requester(as_user: As) -> None:
    lena, theo = as_user("usr-lena"), as_user("usr-theo")
    draft = publication.draft_publication(lena, "CR-1001", KEY)
    assert draft.next_actors == ("usr-lena",)
    pub = publication.submit_publication(lena, draft.id)
    assert pub.next_actors == ("usr-ines", "usr-theo")  # Lena is an approver, but asked
    theo.conn.execute("UPDATE users SET active = 0 WHERE id = 'usr-ines'")
    assert publication.get_publication(theo, pub.id).next_actors == ("usr-theo",)
    pub = publication.decide_publication(
        theo, pub.id, "approved", "ok", reviewed_hash=pub.plan_hash
    )
    assert pub.next_actors == ("usr-lena", "usr-paz")
    # Ines is still deactivated, so is not offered as a change approver either.
    assert changes.get_change_status(theo, "CR-1003").next_actors == ("usr-lena", "usr-theo")


def test_a_draft_publication_is_not_offered_to_a_former_member(as_user: As) -> None:
    """Review finding 5."""
    draft = publication.draft_publication(as_user("usr-mira"), "CR-1001", KEY)
    theo = as_user("usr-theo")
    theo.conn.execute("DELETE FROM project_memberships WHERE user_id = 'usr-mira'")
    assert publication.get_publication(theo, draft.id).next_actors == ()


def test_only_the_requester_submits(as_user: As) -> None:
    """Otherwise an approver could push through a colleague's unfinished draft."""
    draft = publication.draft_publication(as_user("usr-mira"), "CR-1001", KEY)
    with pytest.raises(AccessDeniedError):
        publication.submit_publication(as_user("usr-lena"), draft.id)


def test_approver_must_name_the_plan_they_reviewed(as_user: As) -> None:
    theo = as_user("usr-theo")
    pub = submitted(as_user("usr-mira"))
    with pytest.raises(StaleVersionError):
        publication.decide_publication(theo, pub.id, "approved", "ok", reviewed_hash="0" * 64)
    assert publication.get_publication(theo, pub.id).status == "submitted"


@pytest.mark.parametrize("stage", ["draft", "submitted", "approved"])
def test_a_plan_overtaken_by_events_becomes_stale(as_user: As, stage: str) -> None:
    mira, theo, paz = as_user("usr-mira"), as_user("usr-theo"), as_user("usr-paz")
    pub = publication.draft_publication(mira, "CR-1001", KEY)
    if stage != "draft":
        publication.submit_publication(mira, pub.id)
    if stage == "approved":
        publication.decide_publication(theo, pub.id, "approved", "ok", reviewed_hash=pub.plan_hash)
    changes.apply_change(mira, "CR-1001", expected_version=3)
    with pytest.raises(StalePlanError):
        if stage == "draft":
            publication.submit_publication(mira, pub.id)
        elif stage == "submitted":
            publication.decide_publication(
                theo, pub.id, "approved", "ok", reviewed_hash=pub.plan_hash
            )
        else:
            publication.publish(paz, pub.id)
    after = publication.get_publication(mira, pub.id)
    assert (after.status, after.failure_reason, after.preview) == ("stale", "stale_plan", None)
    assert scalar(mira, "SELECT COUNT(*) FROM publication_artifacts") == 0
    # Recovery: a fresh request against current records goes through.
    fresh = publication.draft_publication(mira, "CR-1001", "test-key-0002")
    publication.submit_publication(mira, fresh.id)
    publication.decide_publication(theo, fresh.id, "approved", "ok", reviewed_hash=fresh.plan_hash)
    assert publication.publish(paz, fresh.id).artifact.snapshot_version == 1


def test_content_edited_after_change_approval_is_not_publishable(as_user: As) -> None:
    mira = as_user("usr-mira")
    structure.transition_revision(mira, "NI-1100-B", "in_work", expected_version=1)
    structure.add_bom_edge(mira, "NI-1100-B", "NI-2204-A", 1, expected_version=2)
    structure.transition_revision(mira, "NI-1100-B", "in_review", expected_version=3)
    with pytest.raises(NotReadyError) as caught:
        publication.draft_publication(mira, "CR-1001", KEY)
    assert "not the content submitted at version 1" in caught.value.failures[0]
