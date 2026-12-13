"""Shared steps. These call the real workflows; nothing here is mocked."""

from __future__ import annotations

from engflow.context import Context
from engflow.workflows import publication

KEY = "test-key-0001"


def submitted(requester: Context, change: str = "CR-1001") -> publication.PublicationView:
    draft = publication.draft_publication(requester, change, KEY)
    return publication.submit_publication(requester, draft.id)


def approved(
    requester: Context, approver: Context, change: str = "CR-1001"
) -> publication.PublicationView:
    pub = submitted(requester, change)
    return publication.decide_publication(
        approver, pub.id, "approved", "reviewed", reviewed_hash=pub.plan_hash
    )


def scalar(ctx: Context, sql: str, *params: object) -> object:
    return ctx.conn.execute(sql, params).fetchone()[0]


def last_audit(ctx: Context) -> tuple[object, ...]:
    return tuple(
        ctx.conn.execute(
            "SELECT actor_id, action, outcome, reason_code FROM audit_events "
            "ORDER BY id DESC LIMIT 1"
        ).fetchone()
    )
