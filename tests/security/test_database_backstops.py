"""Skip the workflow code entirely: these rules must also hold in the schema."""

from __future__ import annotations

import sqlite3

import pytest

from conftest import As
from engflow.workflows import publication
from helpers import approved, submitted


def test_artifact_without_approval_is_impossible(as_user: As) -> None:
    mira = as_user("usr-mira")
    pub = submitted(mira)
    with pytest.raises(sqlite3.IntegrityError, match="requires an approval"):
        mira.conn.execute(
            "INSERT INTO publication_artifacts VALUES "
            "('ART-x', ?, 'DOC-100', 1, 'c', 'h', 'usr-paz', 'now')",
            (pub.id,),
        )


def test_self_decision_is_impossible(as_user: As) -> None:
    mira = as_user("usr-mira")
    pub = submitted(mira)
    with pytest.raises(sqlite3.IntegrityError, match="cannot decide their own"):
        mira.conn.execute(
            "INSERT INTO approval_decisions VALUES "
            "('d', NULL, ?, 'approved', 'usr-mira', 'h', 'r', 'now')",
            (pub.id,),
        )


def test_self_granted_role_is_impossible(as_user: As) -> None:
    otto = as_user("usr-otto")
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        otto.conn.execute(
            "INSERT INTO project_memberships VALUES "
            "('usr-otto', 'PRJ-ATLAS', 'approver', 'usr-otto', 'now')"
        )


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE audit_events SET outcome = 'succeeded'",
        "DELETE FROM audit_events",
        "UPDATE approval_decisions SET decision = 'approved'",
        "DELETE FROM approval_decisions",
        "UPDATE publication_artifacts SET content = 'forged'",
        "DELETE FROM publication_artifacts",
        "UPDATE document_revisions SET body = 'forged' WHERE id = 'DOC-100-2'",
        "INSERT INTO bom_edges VALUES ('NI-1000-B', 'NI-2007-A', 1)",
        "DELETE FROM bom_edges WHERE parent_revision_id = 'NI-1000-B'",
        "UPDATE bom_edges SET quantity = 99",
        "UPDATE part_revisions SET lifecycle_state = 'released' WHERE id = 'NI-1100-B'",
        "INSERT INTO bom_edges VALUES ('NI-1100-C', 'NI-9999-A', 1)",
        "INSERT INTO bom_edges VALUES ('NI-1100-C', 'NI-2003-A', 0)",
        "INSERT INTO bom_edges VALUES ('NI-1100-C', 'NI-1100-C', 1)",
    ],
)
def test_records_that_must_not_change_cannot(as_user: As, sql: str) -> None:
    pub = approved(as_user("usr-mira"), as_user("usr-theo"))
    paz = as_user("usr-paz")
    publication.publish(paz, pub.id)
    with pytest.raises(sqlite3.IntegrityError):
        paz.conn.execute(sql)
