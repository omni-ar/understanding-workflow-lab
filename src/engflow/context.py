"""What every operation needs: a connection, an authenticated actor and a clock."""

from __future__ import annotations

import sqlite3
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime

Clock = Callable[[], datetime]


def utc_now() -> datetime:
    return datetime.now(UTC)


def new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:12]}"


@dataclass(frozen=True)
class Actor:
    """Produced by identity.authenticate from a session token, never from a user name."""

    user_id: str
    session_id: str


@dataclass(frozen=True)
class Context:
    conn: sqlite3.Connection
    actor: Actor
    clock: Clock = utc_now
    correlation_id: str = field(default_factory=lambda: uuid.uuid4().hex)
