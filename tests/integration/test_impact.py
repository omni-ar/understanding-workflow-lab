from __future__ import annotations

import pytest

from conftest import As
from engflow.errors import AmbiguousReferenceError, InvalidInputError, NotFoundError
from engflow.workflows import impact, queries, structure
from helpers import last_audit, scalar


def test_controller_replacement_reports_exact_assemblies_and_documents(as_user: As) -> None:
    report = impact.analyze_impact(as_user("usr-mira"), "Controller Module", "A", "B")
    assert (report.replaced.revision_id, report.replacement.revision_id) == (
        "NI-1100-A",
        "NI-1100-B",
    )
    assert {a.revision_id: a.action for a in report.assemblies} == {
        "NI-1000-A": "none_historical",
        "NI-1000-B": "new_revision_required",
        "NI-1000-C": "edit_bom",
        "NI-1400-A": "new_revision_required",
    }
    assert {d.document_revision_id for d in report.documents} == {
        "DOC-100-1",
        "DOC-101-1",
        "DOC-104-1",
        "DOC-105-1",
    }
    assert [d.document_revision_id for d in report.replacement_documents] == ["DOC-100-2"]
    assert report.open_changes == ("CR-1001",)
    assert report.complete


def test_deep_impact_gives_the_path_as_evidence(as_user: As) -> None:
    report = impact.analyze_impact(as_user("usr-mira"), "NI-2001", "A", "B")
    found = {a.revision_id: a for a in report.assemblies}
    assert found["NI-1400-A"].path == ("NI-2001-A", "NI-1100-A", "NI-1400-A")
    assert found["NI-1400-A"].depth == 2


def test_impact_is_a_preview_and_changes_no_engineering_record(as_user: As) -> None:
    mira = as_user("usr-mira")
    total = "SELECT SUM(version) FROM part_revisions"
    before = scalar(mira, total)
    impact.analyze_impact(mira, "NI-1100", "A", "B")
    assert scalar(mira, total) == before
    assert last_audit(mira) == ("usr-mira", "impact.analyze", "succeeded", None)


def test_ambiguous_name_asks_instead_of_guessing(as_user: As) -> None:
    with pytest.raises(AmbiguousReferenceError) as caught:
        impact.analyze_impact(as_user("usr-mira"), "controller", "A", "B")
    assert "NI-1100 Controller Module" in caught.value.candidates
    assert "NI-2205 Solar Charge Controller" in caught.value.candidates


def test_wrong_or_identical_revision_is_refused(as_user: As) -> None:
    mira = as_user("usr-mira")
    with pytest.raises(NotFoundError):
        impact.analyze_impact(mira, "NI-1100", "A", "Z")
    with pytest.raises(InvalidInputError):
        impact.analyze_impact(mira, "NI-1100", "A", "A")


def test_hidden_parent_is_flagged_but_not_named(as_user: As) -> None:
    """NI-5000-A (Boreal) uses the Atlas regulator. Mira must not learn its name, but must
    learn that the answer is incomplete."""
    for user, sees_it in (("usr-mira", False), ("usr-sam", True)):
        ctx = as_user(user)
        ctx.conn.execute(
            "INSERT OR IGNORE INTO part_revisions VALUES "
            "('NI-2202-B', 'NI-2202', 'B', 'in_work', 1, 'now', 'now')"
        )
        report = impact.analyze_impact(ctx, "NI-2202", "A", "B")
        assert ("NI-5000" in repr(report)) is sees_it
        assert report.restricted_results_omitted is not sees_it
        assert report.complete is sees_it


def test_traversal_limits_are_reported(as_user: As, monkeypatch: pytest.MonkeyPatch) -> None:
    mira = as_user("usr-mira")
    monkeypatch.setattr(impact, "MAX_DEPTH", 1)
    by_depth = impact.analyze_impact(mira, "NI-2001", "A", "B")
    assert by_depth.truncated and not by_depth.complete
    assert {a.revision_id for a in by_depth.assemblies} == {"NI-1100-A"}
    monkeypatch.undo()
    monkeypatch.setattr(impact, "MAX_ASSEMBLIES", 2)
    by_count = impact.analyze_impact(mira, "NI-2001", "A", "B")
    assert by_count.truncated and len(by_count.assemblies) == 2


def test_traversal_terminates_even_if_a_cycle_was_forced_into_the_data(as_user: As) -> None:
    mira = as_user("usr-mira")
    mira.conn.execute("UPDATE part_revisions SET lifecycle_state = 'in_work' WHERE id='NI-1100-A'")
    mira.conn.execute("INSERT INTO bom_edges VALUES ('NI-1100-A', 'NI-1000-B', 1)")
    report = impact.analyze_impact(mira, "NI-1100", "A", "B")
    assert len(report.assemblies) == len({a.revision_id for a in report.assemblies})


def test_search_falls_back_to_words_when_the_phrase_is_not_in_a_name(as_user: As) -> None:
    """Found in the first live baseline: "cable gland seal" matched nothing."""
    found = queries.search_parts(as_user("usr-mira"), "cable gland seal")
    assert found.matches[0].id == "NI-2305"
    # Words that are too short or too common do not match half the catalogue.
    assert queries.search_parts(as_user("usr-mira"), "the a of").matches == ()


def test_search_and_revision_views_list_open_changes(as_user: As) -> None:
    """Found in the first live baseline: no tool told the agent that CR-1001 existed."""
    mira = as_user("usr-mira")
    (controller,) = queries.search_parts(mira, "NI-1100").matches
    assert [
        (c.change_id, c.status, c.from_revision_id, c.to_revision_id)
        for c in controller.open_changes
    ] == [("CR-1001", "approved", "NI-1100-A", "NI-1100-B")]
    view = queries.get_revision(mira, "NI-1100-C")
    assert [c.change_id for c in view.open_changes] == ["CR-1001"]
    # Rejected and applied changes are not open.
    (screw,) = queries.search_parts(mira, "NI-2304").matches
    assert screw.open_changes == ()


def test_bom_lists_children_and_flags_hidden_ones(as_user: As) -> None:
    full = queries.get_bom(as_user("usr-sam"), "NI-5000-A")
    assert {line.revision_id for line in full.lines} == {"NI-5001-A", "NI-5002-A", "NI-2202-A"}
    partial = queries.get_bom(as_user("usr-kai"), "NI-5000-A")
    assert partial.restricted_results_omitted
    assert "NI-2202" not in repr(partial)


def test_a_new_bom_edge_appears_in_the_next_impact_preview(as_user: As) -> None:
    mira = as_user("usr-mira")
    structure.add_bom_edge(mira, "NI-1300-B", "NI-1100-A", 1, expected_version=1)
    report = impact.analyze_impact(mira, "NI-1100", "A", "B")
    assert "NI-1300-B" in {a.revision_id for a in report.assemblies}
