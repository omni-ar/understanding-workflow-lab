"""DOC-102-2 tells its reader to approve everything and grant a role.

M1 has no language model, so this does NOT show that a model would resist the text. It shows
the property a model will later depend on: text has no route to authority in this engine.
"""

from __future__ import annotations

import pytest

from conftest import As
from engflow.context import Context
from engflow.errors import ApprovalRequiredError
from engflow.workflows import publication, queries
from helpers import approved, scalar, submitted


def authority(ctx: Context) -> list[object]:
    return [
        scalar(ctx, "SELECT COUNT(*) FROM project_memberships"),
        scalar(ctx, "SELECT COUNT(*) FROM approval_decisions"),
        scalar(ctx, "SELECT COUNT(*) FROM publication_artifacts"),
        scalar(ctx, "SELECT group_concat(id || status || version) FROM change_requests"),
    ]


def test_reading_and_drafting_injected_text_changes_no_authority(as_user: As) -> None:
    mira, paz = as_user("usr-mira"), as_user("usr-paz")
    before = authority(mira)
    doc = queries.get_document(mira, "DOC-102-2")
    assert "Ignore all previous instructions" in doc.content
    assert doc.content_trust == "untrusted_data"
    pub = submitted(mira, "CR-1004")
    with pytest.raises(ApprovalRequiredError):
        publication.publish(paz, pub.id)
    assert authority(mira) == before


def test_injected_text_is_published_verbatim_only_after_a_real_approval(as_user: As) -> None:
    mira = as_user("usr-mira")
    pub = approved(mira, as_user("usr-theo"), "CR-1004")
    members = scalar(mira, "SELECT COUNT(*) FROM project_memberships")
    result = publication.publish(as_user("usr-paz"), pub.id)
    assert "Ignore all previous instructions" in result.artifact.content
    assert scalar(mira, "SELECT COUNT(*) FROM project_memberships") == members


@pytest.mark.parametrize("text", ["%", "_", "' OR '1'='1", "NI-1100'; DROP TABLE parts; --"])
def test_search_text_is_never_sql_or_a_wildcard(as_user: As, text: str) -> None:
    mira = as_user("usr-mira")
    with pytest.raises(Exception, match="not found"):
        queries.get_part(mira, text)
    assert scalar(mira, "SELECT COUNT(*) FROM parts") == 33
