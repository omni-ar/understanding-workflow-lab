from __future__ import annotations

import pytest

from engflow.domain import lifecycle, validation
from engflow.domain.plans import PlannedChild, PlannedPart, canonical_json, render_artifact
from engflow.errors import InvalidInputError, InvalidTransitionError


@pytest.mark.parametrize(
    ("table", "current", "new"),
    [
        (lifecycle.PART_REVISION, "in_work", "released"),
        (lifecycle.PART_REVISION, "released", "in_work"),
        (lifecycle.PART_REVISION, "obsolete", "released"),
        (lifecycle.CHANGE, "draft", "approved"),
        (lifecycle.CHANGE, "rejected", "approved"),
        (lifecycle.PUBLICATION, "draft", "published"),
        (lifecycle.PUBLICATION, "submitted", "published"),
        (lifecycle.PUBLICATION, "published", "published"),
        (lifecycle.PUBLICATION, "draft", "no_such_state"),
    ],
)
def test_shortcuts_are_not_transitions(
    table: lifecycle.Transitions, current: str, new: str
) -> None:
    with pytest.raises(InvalidTransitionError):
        lifecycle.check_transition(table, "X", current, new)


def test_every_target_state_is_itself_defined() -> None:
    for table in (lifecycle.PART_REVISION, lifecycle.CHANGE, lifecycle.PUBLICATION):
        for targets in table.values():
            assert targets <= set(table)


@pytest.mark.parametrize("bad", ["", "../etc", "a b", "x'; DROP TABLE users;--", "a" * 65, "x\n"])
def test_malformed_identifiers_are_rejected(bad: str) -> None:
    with pytest.raises(InvalidInputError):
        validation.identifier(bad, "id")


@pytest.mark.parametrize("bad", ["short", "has space in it", "k" * 129])
def test_malformed_idempotency_keys_are_rejected(bad: str) -> None:
    with pytest.raises(InvalidInputError):
        validation.idempotency_key(bad)


@pytest.mark.parametrize("bad", ["", "   ", "x" * 501, "line\nbreak", "esc\x1b[31m"])
def test_free_text_is_bounded_and_printable(bad: str) -> None:
    with pytest.raises(InvalidInputError):
        validation.text(bad, "reason")


def test_canonical_json_ignores_key_order() -> None:
    assert canonical_json({"b": 1, "a": 2}) == canonical_json({"a": 2, "b": 1})


def test_rendering_is_deterministic_and_reflects_quantity() -> None:
    def render(quantity: int) -> str:
        child = PlannedChild("NI-9-A", "PRJ", "released", 1, quantity)
        part = PlannedPart("NI-1-A", "Thing", "released", 1, (child,))
        return render_artifact(
            title="T", document_revision_id="D-1", body="b", change_id="CR-1", parts=(part,)
        )

    assert render(1) == render(1)
    assert render(1) != render(2)
