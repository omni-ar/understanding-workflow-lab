"""State machines. A transition absent from these tables does not exist."""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType

from engflow.errors import InvalidTransitionError

Transitions = Mapping[str, frozenset[str]]

PART_REVISION: Transitions = MappingProxyType(
    {
        "in_work": frozenset({"in_review"}),
        "in_review": frozenset({"in_work", "released"}),
        "released": frozenset({"superseded"}),
        "superseded": frozenset({"obsolete"}),
        "obsolete": frozenset(),
    }
)

CHANGE: Transitions = MappingProxyType(
    {
        "draft": frozenset({"submitted"}),
        "submitted": frozenset({"approved", "rejected"}),
        "approved": frozenset({"applied"}),
        "rejected": frozenset(),
        "applied": frozenset(),
    }
)

PUBLICATION: Transitions = MappingProxyType(
    {
        "draft": frozenset({"submitted", "stale"}),
        "submitted": frozenset({"approved", "rejected", "stale"}),
        "approved": frozenset({"published", "stale"}),
        "rejected": frozenset(),
        "published": frozenset(),
        "stale": frozenset(),
    }
)

# 'released' and 'superseded' are reachable only by applying an approved change, so they
# are deliberately missing from the set an engineer can request directly.
DIRECT_REVISION_TARGETS = frozenset({"in_work", "in_review", "obsolete"})


def check_transition(table: Transitions, subject: str, current: str, new: str) -> None:
    if new not in table.get(current, frozenset()):
        raise InvalidTransitionError(f"{subject} cannot move from {current!r} to {new!r}")
