from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from conftest import As
from engflow.context import Actor, Context
from engflow.errors import AccessDeniedError, AuthenticationError, NotFoundError
from engflow.security import identity
from engflow.workflows import changes, impact, membership, publication, queries, structure
from engflow.workflows.changes import Replacement
from helpers import KEY, last_audit, scalar, submitted

Call = Callable[[Context], object]
ITEMS = [Replacement("NI-1300-A", "NI-1300-B")]

READS: dict[str, Call] = {
    "part": lambda c: queries.get_part(c, "NI-1100"),
    "bom": lambda c: queries.get_bom(c, "NI-1100-A"),
    "document": lambda c: queries.get_document(c, "DOC-100-2"),
    "impact": lambda c: impact.analyze_impact(c, "NI-1100", "A", "B"),
    "change": lambda c: changes.get_change(c, "CR-1001"),
}
WRITES: dict[str, tuple[set[str], Call]] = {
    "add bom edge": (
        {"usr-mira", "usr-lena"},
        lambda c: structure.add_bom_edge(c, "NI-1300-B", "NI-2007-A", 1, expected_version=1),
    ),
    "move revision": (
        {"usr-mira", "usr-lena"},
        lambda c: structure.transition_revision(c, "NI-1300-B", "in_review", expected_version=1),
    ),
    "create change": (
        {"usr-mira", "usr-lena"},
        lambda c: changes.create_change(c, "PRJ-ATLAS", "t", ITEMS, KEY),
    ),
    "decide change": (
        {"usr-theo", "usr-ines", "usr-lena"},
        lambda c: changes.decide_change(c, "CR-1003", "approved", "ok", expected_version=2),
    ),
    "apply change": (
        {"usr-mira", "usr-lena"},
        lambda c: changes.apply_change(c, "CR-1001", expected_version=3),
    ),
    "draft publication": (
        {"usr-mira", "usr-lena"},
        lambda c: publication.draft_publication(c, "CR-1001", KEY),
    ),
    "grant role": (
        {"usr-otto"},
        lambda c: membership.grant_role(c, "PRJ-ATLAS", "usr-noor", "engineer"),
    ),
    "read audit": (
        {"usr-theo", "usr-ines", "usr-lena", "usr-otto"},
        lambda c: queries.list_audit(c, "PRJ-ATLAS"),
    ),
}
MEMBERS = ("usr-mira", "usr-theo", "usr-ines", "usr-paz", "usr-noor", "usr-otto", "usr-lena")


@pytest.mark.parametrize("name", READS)
def test_outsider_cannot_read(as_user: As, name: str) -> None:
    kai = as_user("usr-kai")  # Boreal only
    with pytest.raises(NotFoundError):
        READS[name](kai)
    READS[name](as_user("usr-noor"))  # a viewer of the project can


@pytest.mark.parametrize("name", WRITES)
def test_only_the_intended_roles_can_act(as_user: As, name: str) -> None:
    allowed, call = WRITES[name]
    for user in MEMBERS:
        if user not in allowed:
            with pytest.raises(AccessDeniedError):
                call(as_user(user))
    for user in ("usr-kai", "usr-sam"):  # outsider, and a viewer with rights elsewhere
        with pytest.raises((AccessDeniedError, NotFoundError)):
            call(as_user(user))
    call(as_user(min(allowed)))


@pytest.mark.parametrize("user", ["usr-noor", "usr-mira", "usr-theo", "usr-otto"])
def test_only_publishers_publish(as_user: As, user: str) -> None:
    pub = submitted(as_user("usr-lena"))
    publication.decide_publication(
        as_user("usr-ines"), pub.id, "approved", "ok", reviewed_hash=pub.plan_hash
    )
    with pytest.raises(AccessDeniedError):
        publication.publish(as_user(user), pub.id)


def test_hidden_and_missing_look_the_same_but_are_audited_differently(as_user: As) -> None:
    mira = as_user("usr-mira")
    with pytest.raises(NotFoundError) as hidden:
        queries.get_bom(mira, "NI-5000-A")
    assert last_audit(mira)[2:] == ("denied", "hidden_from_actor")
    with pytest.raises(NotFoundError) as missing:
        queries.get_bom(mira, "NI-7777-A")
    assert last_audit(mira)[2:] == ("refused", "not_found")
    assert str(hidden.value).replace("NI-5000-A", "#") == str(missing.value).replace(
        "NI-7777-A", "#"
    )


def test_search_does_not_reveal_hidden_parts(as_user: As) -> None:
    with pytest.raises(NotFoundError):
        queries.get_part(as_user("usr-mira"), "Cryo")
    assert queries.get_part(as_user("usr-kai"), "Boreal Cryo Probe").part.id == "NI-5000"


def test_cross_project_child_cannot_be_probed_through_an_edit(as_user: As) -> None:
    with pytest.raises(NotFoundError):
        structure.add_bom_edge(as_user("usr-mira"), "NI-1300-B", "NI-5001-A", 1, expected_version=1)


def test_publication_listing_a_hidden_child_is_withheld(as_user: As) -> None:
    """Theo can read Atlas but not Boreal, so they cannot review a plan naming a Boreal part."""
    sam, theo = as_user("usr-sam"), as_user("usr-theo")
    conn = sam.conn
    conn.execute("UPDATE part_revisions SET lifecycle_state = 'in_work' WHERE id = 'NI-1100-B'")
    conn.execute("INSERT INTO bom_edges VALUES ('NI-1100-B', 'NI-5002-A', 1)")
    conn.execute("UPDATE part_revisions SET lifecycle_state = 'in_review' WHERE id = 'NI-1100-B'")
    with pytest.raises(AccessDeniedError) as caught:
        publication.draft_publication(as_user("usr-mira"), "CR-1001", KEY)
    assert "NI-5002" not in str(caught.value)
    conn.execute(
        "INSERT INTO project_memberships VALUES ('usr-sam','PRJ-ATLAS','engineer',NULL,'now')"
    )
    pub = submitted(sam)
    with pytest.raises(AccessDeniedError):
        publication.get_publication(theo, pub.id)


# Roles ---------------------------------------------------------------------------------


def test_administrator_cannot_promote_themselves(as_user: As) -> None:
    otto = as_user("usr-otto")
    with pytest.raises(AccessDeniedError, match="their own roles"):
        membership.grant_role(otto, "PRJ-ATLAS", "usr-otto", "approver")
    with pytest.raises(NotFoundError):  # administrator of Atlas only
        membership.grant_role(otto, "PRJ-BOREAL", "usr-noor", "viewer")


def test_role_changes_apply_to_sessions_already_open(as_user: As) -> None:
    noor = as_user("usr-noor")
    with pytest.raises(AccessDeniedError):
        publication.draft_publication(noor, "CR-1001", KEY)
    membership.grant_role(as_user("usr-otto"), "PRJ-ATLAS", "usr-noor", "engineer")
    assert publication.draft_publication(noor, "CR-1001", KEY).status == "draft"
    noor.conn.execute("DELETE FROM project_memberships WHERE user_id = 'usr-noor'")
    with pytest.raises(NotFoundError):
        queries.get_part(noor, "NI-1100")


# Sessions ------------------------------------------------------------------------------


def test_failed_logins_are_uniform_and_do_not_log_the_unknown_name(
    as_user: As, passcodes: dict[str, str]
) -> None:
    conn = as_user("usr-mira").conn
    messages = set()
    for user, passcode in (("usr-theo", "wrong"), ("hunter2-typed-in-wrong-box", "x")):
        with pytest.raises(AuthenticationError) as caught:
            identity.login(conn, user, passcode)
        messages.add(str(caught.value))
    assert len(messages) == 1
    logged = conn.execute("SELECT * FROM audit_events").fetchall()
    assert "hunter2" not in repr([tuple(r) for r in logged])


def test_tokens_and_passcodes_are_not_stored(as_user: As, passcodes: dict[str, str]) -> None:
    conn = as_user("usr-mira").conn
    token = identity.login(conn, "usr-theo", passcodes["usr-theo"])
    dump = "\n".join(conn.iterdump())
    assert token not in dump
    assert passcodes["usr-theo"] not in dump


def test_invented_token_or_actor_is_refused(as_user: As) -> None:
    mira, theo = as_user("usr-mira"), as_user("usr-theo")
    with pytest.raises(AuthenticationError):
        identity.authenticate(mira.conn, "usr-theo")
    for forged in (
        Actor("usr-theo", "ses-invented"),
        Actor("usr-theo", mira.actor.session_id),  # Mira's session, Theo's name
    ):
        with pytest.raises(AuthenticationError):
            changes.decide_change(
                replace(mira, actor=forged), "CR-1003", "approved", "ok", expected_version=2
            )
    assert changes.get_change(theo, "CR-1003").status == "submitted"


def test_expired_revoked_and_deactivated_sessions_stop_working(as_user: As) -> None:
    mira = as_user("usr-mira")
    later = datetime.now(UTC) + identity.SESSION_LIFETIME + timedelta(seconds=1)
    with pytest.raises(AuthenticationError):
        queries.get_part(replace(mira, clock=lambda: later), "NI-1100")
    queries.get_part(mira, "NI-1100")
    identity.logout(mira.conn, mira.actor)
    with pytest.raises(AuthenticationError):
        queries.get_part(mira, "NI-1100")
    theo = as_user("usr-theo")
    theo.conn.execute("UPDATE users SET active = 0 WHERE id = 'usr-theo'")
    with pytest.raises(AuthenticationError):
        queries.get_part(theo, "NI-1100")


# Audit ---------------------------------------------------------------------------------


def test_audit_holds_identifiers_but_no_document_text_or_reasons(as_user: As) -> None:
    mira, theo = as_user("usr-mira"), as_user("usr-theo")
    pub = submitted(mira, "CR-1004")
    publication.decide_publication(
        theo, pub.id, "approved", "PRIVATE-REASON", reviewed_hash=pub.plan_hash
    )
    publication.publish(as_user("usr-paz"), pub.id)
    rows = repr([tuple(r) for r in mira.conn.execute("SELECT * FROM audit_events")])
    assert pub.id in rows and pub.plan_hash in rows
    assert "PRIVATE-REASON" not in rows
    assert "Calibrate" not in rows


def test_malformed_input_is_not_copied_into_the_audit_log(as_user: As) -> None:
    mira = as_user("usr-mira")
    with pytest.raises(Exception, match="not a valid identifier"):
        queries.get_bom(mira, "x' OR 1=1; --")
    assert scalar(mira, "SELECT target_id FROM audit_events ORDER BY id DESC LIMIT 1") is None


def test_audit_is_limited_to_one_project(as_user: As) -> None:
    with pytest.raises(NotFoundError):
        queries.list_audit(as_user("usr-otto"), "PRJ-BOREAL")
