from __future__ import annotations

import pytest

from conftest import As
from engflow.context import Context
from engflow.errors import (
    BomCycleError,
    BomReferenceError,
    DecisionConflictError,
    DuplicateRequestError,
    IdempotencyConflictError,
    InvalidInputError,
    InvalidTransitionError,
    NotReadyError,
    SelfApprovalError,
    StaleVersionError,
)
from engflow.workflows import changes, structure
from engflow.workflows.changes import Replacement
from helpers import last_audit, scalar


def state(ctx: Context, revision_id: str) -> object:
    return scalar(ctx, "SELECT lifecycle_state FROM part_revisions WHERE id = ?", revision_id)


# Bill of materials ---------------------------------------------------------------------


def test_bom_cycle_is_refused_even_through_another_revision(as_user: As) -> None:
    """NI-1000-B contains NI-1300-A, so NI-1300-B must not contain NI-1000-B."""
    mira = as_user("usr-mira")
    with pytest.raises(BomCycleError):
        structure.add_bom_edge(mira, "NI-1300-B", "NI-1000-B", 1, expected_version=1)
    assert last_audit(mira) == ("usr-mira", "bom.add_child", "refused", "bom_cycle")


def test_bom_edit_rules(as_user: As) -> None:
    mira = as_user("usr-mira")
    with pytest.raises(InvalidTransitionError):  # released, so frozen
        structure.add_bom_edge(mira, "NI-1000-B", "NI-2007-A", 1, expected_version=1)
    with pytest.raises(BomReferenceError):  # superseded child
        structure.add_bom_edge(mira, "NI-1300-B", "NI-2001-A", 1, expected_version=1)
    with pytest.raises(BomReferenceError):  # component as parent
        mira.conn.execute(
            "UPDATE part_revisions SET lifecycle_state='in_work' WHERE id='NI-2203-B'"
        )
        structure.add_bom_edge(mira, "NI-2203-B", "NI-2004-A", 1, expected_version=1)
    with pytest.raises(BomReferenceError):  # second revision of a part already used
        structure.add_bom_edge(mira, "NI-1300-B", "NI-2203-B", 1, expected_version=1)
    with pytest.raises(InvalidInputError):
        structure.add_bom_edge(mira, "NI-1300-B", "NI-2007-A", 0, expected_version=1)


def test_stale_edit_is_refused_and_loses_nothing(as_user: As) -> None:
    mira, lena = as_user("usr-mira"), as_user("usr-lena")
    assert (
        structure.add_bom_edge(mira, "NI-1100-C", "NI-2003-A", 2, expected_version=1).version == 2
    )
    with pytest.raises(StaleVersionError):  # Lena still holds version 1
        structure.add_bom_edge(lena, "NI-1100-C", "NI-2004-A", 1, expected_version=1)
    edges = "SELECT COUNT(*) FROM bom_edges WHERE parent_revision_id = 'NI-1100-C'"
    assert scalar(mira, edges) == 3


def test_engineer_cannot_release_directly(as_user: As) -> None:
    mira = as_user("usr-mira")
    with pytest.raises(InvalidTransitionError):
        structure.transition_revision(mira, "NI-1100-B", "released", expected_version=1)
    assert state(mira, "NI-1100-B") == "in_review"


# Change control ------------------------------------------------------------------------


def test_full_change_releases_new_and_supersedes_old(as_user: As) -> None:
    mira, theo = as_user("usr-mira"), as_user("usr-theo")
    # Finish the two prerequisites through the normal path rather than editing rows.
    structure.transition_revision(mira, "NI-1300-B", "in_review", expected_version=1)
    items = [Replacement("NI-1300-A", "NI-1300-B")]
    change = changes.create_change(mira, "PRJ-ATLAS", "Larger battery", items, "chg-key-0001")
    change = changes.submit_change(mira, change.id, expected_version=1)
    assert change.items[0].pinned_to_version == 2
    change = changes.decide_change(theo, change.id, "approved", "ok", expected_version=2)
    change = changes.apply_change(mira, change.id, expected_version=3)
    assert change.status == "applied"
    assert (state(mira, "NI-1300-A"), state(mira, "NI-1300-B")) == ("superseded", "released")


def test_apply_is_refused_when_a_child_is_not_released(as_user: As) -> None:
    mira = as_user("usr-mira")
    # NI-2007-A is used by NI-1100-B; pretend it was withdrawn after approval.
    mira.conn.execute("UPDATE part_revisions SET lifecycle_state='obsolete' WHERE id='NI-2007-A'")
    with pytest.raises(NotReadyError) as caught:
        changes.apply_change(mira, "CR-1001", expected_version=3)
    assert "obsolete" in caught.value.failures[0]
    assert (state(mira, "NI-1100-A"), state(mira, "NI-1100-B")) == ("released", "in_review")


def test_approval_does_not_carry_over_to_content_edited_afterwards(as_user: As) -> None:
    """CR-1001 approved NI-1100-B at version 1. Pull it back, edit it, return it to review:
    the state looks right again but the content is not what was approved."""
    mira = as_user("usr-mira")
    structure.transition_revision(mira, "NI-1100-B", "in_work", expected_version=1)
    structure.add_bom_edge(mira, "NI-1100-B", "NI-2204-A", 1, expected_version=2)
    structure.transition_revision(mira, "NI-1100-B", "in_review", expected_version=3)
    with pytest.raises(StaleVersionError, match="modified after submission"):
        changes.apply_change(mira, "CR-1001", expected_version=3)
    assert state(mira, "NI-1100-B") == "in_review"


def test_second_decision_conflicts(as_user: As) -> None:
    theo, ines = as_user("usr-theo"), as_user("usr-ines")
    with pytest.raises(DecisionConflictError):  # seeded as rejected by Ines
        changes.decide_change(theo, "CR-1005", "approved", "ok", expected_version=3)
    changes.decide_change(theo, "CR-1003", "approved", "ok", expected_version=2)
    with pytest.raises(DecisionConflictError):
        changes.decide_change(ines, "CR-1003", "rejected", "no", expected_version=3)
    assert scalar(theo, "SELECT status FROM change_requests WHERE id = 'CR-1003'") == "approved"


def test_self_approval_is_refused_even_with_the_approver_role(as_user: As) -> None:
    lena = as_user("usr-lena")
    structure.transition_revision(lena, "NI-1300-B", "in_review", expected_version=1)
    items = [Replacement("NI-1300-A", "NI-1300-B")]
    change = changes.create_change(lena, "PRJ-ATLAS", "Mine", items, "chg-key-0001")
    changes.submit_change(lena, change.id, expected_version=1)
    with pytest.raises(SelfApprovalError):
        changes.decide_change(lena, change.id, "approved", "trust me", expected_version=2)
    assert last_audit(lena) == ("usr-lena", "change.decide", "denied", "self_approval_denied")


def test_create_change_is_idempotent_and_validates_the_replaced_revision(as_user: As) -> None:
    mira = as_user("usr-mira")
    items = [Replacement("NI-1300-A", "NI-1300-B")]
    first = changes.create_change(mira, "PRJ-ATLAS", "Battery", items, "chg-key-0001")
    again = changes.create_change(mira, "PRJ-ATLAS", "Battery", items, "chg-key-0001")
    assert first.id == again.id
    with pytest.raises(IdempotencyConflictError):
        changes.create_change(mira, "PRJ-ATLAS", "Different", items, "chg-key-0001")
    with pytest.raises(InvalidInputError, match="released revision of NI-1000 is NI-1000-B"):
        wrong = [Replacement("NI-1000-A", "NI-1000-C")]
        changes.create_change(mira, "PRJ-ATLAS", "Wrong base", wrong, "chg-key-0002")


def test_a_revision_can_be_proposed_by_only_one_open_change(as_user: As) -> None:
    """Review finding 3: two live changes for the same new revision invite conflicting
    approvals, so the second is refused whatever its key or title."""
    mira, lena, theo = as_user("usr-mira"), as_user("usr-lena"), as_user("usr-theo")
    items = [Replacement("NI-1300-A", "NI-1300-B")]
    first = changes.create_change(mira, "PRJ-ATLAS", "Battery", items, "chg-key-0001")
    with pytest.raises(DuplicateRequestError, match=first.id):
        changes.create_change(lena, "PRJ-ATLAS", "Battery again", items, "chg-key-0002")
    # Once the first is closed by a rejection, the revision may be proposed again.
    structure.transition_revision(mira, "NI-1300-B", "in_review", expected_version=1)
    changes.submit_change(mira, first.id, expected_version=1)
    changes.decide_change(theo, first.id, "rejected", "no", expected_version=2)
    assert changes.create_change(lena, "PRJ-ATLAS", "Retry", items, "chg-key-0002").id != first.id


def test_a_draft_is_not_offered_to_a_requester_who_left_the_project(as_user: As) -> None:
    """Review finding 5."""
    mira, theo = as_user("usr-mira"), as_user("usr-theo")
    items = [Replacement("NI-1300-A", "NI-1300-B")]
    change = changes.create_change(mira, "PRJ-ATLAS", "Battery", items, "chg-key-0001")
    assert changes.get_change_status(theo, change.id).next_actors == ("usr-mira",)
    theo.conn.execute("DELETE FROM project_memberships WHERE user_id = 'usr-mira'")
    assert changes.get_change_status(theo, change.id).next_actors == ()


def test_submitting_unreviewed_work_is_refused(as_user: As) -> None:
    mira = as_user("usr-mira")
    items = [Replacement("NI-1300-A", "NI-1300-B")]
    change = changes.create_change(mira, "PRJ-ATLAS", "Battery", items, "chg-key-0001")
    with pytest.raises(NotReadyError):
        changes.submit_change(mira, change.id, expected_version=1)


def test_old_version_is_refused_even_when_the_state_would_allow_the_step(as_user: As) -> None:
    mira, theo = as_user("usr-mira"), as_user("usr-theo")
    with pytest.raises(StaleVersionError):
        structure.transition_revision(mira, "NI-1300-B", "in_review", expected_version=9)
    with pytest.raises(StaleVersionError):
        changes.decide_change(theo, "CR-1003", "approved", "ok", expected_version=1)
    with pytest.raises(StaleVersionError):
        changes.apply_change(mira, "CR-1001", expected_version=2)
    # Nothing was half-done: no decision row, and no revision moved.
    assert scalar(mira, "SELECT COUNT(*) FROM approval_decisions WHERE change_id='CR-1003'") == 0
    assert state(mira, "NI-1300-B") == "in_work"
    assert (state(mira, "NI-1100-A"), state(mira, "NI-1100-B")) == ("released", "in_review")
