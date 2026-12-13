"""Each test gets its own copy of one seeded database, so no state leaks between tests."""

from __future__ import annotations

import shutil
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from engflow.context import Context
from engflow.security import identity
from engflow.seed import load_fixture, seed
from engflow.store import db

As = Callable[[str], Context]


@pytest.fixture(scope="session")
def template(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, dict[str, str]]:
    path = tmp_path_factory.mktemp("template") / "engflow.db"
    conn = db.connect(path)
    db.migrate(conn)
    passcodes = seed(conn, load_fixture())
    conn.close()
    return path, passcodes


@pytest.fixture
def db_path(template: tuple[Path, dict[str, str]], tmp_path: Path) -> Path:
    return Path(shutil.copy(template[0], tmp_path / "engflow.db"))


@pytest.fixture
def passcodes(template: tuple[Path, dict[str, str]]) -> dict[str, str]:
    return template[1]


@pytest.fixture
def as_user(db_path: Path, passcodes: dict[str, str]) -> Iterator[As]:
    """Log in for real and return a context with its own connection."""
    contexts: list[Context] = []

    def make(user_id: str) -> Context:
        conn = db.connect(db_path)
        token = identity.login(conn, user_id, passcodes[user_id])
        ctx = Context(conn, identity.authenticate(conn, token))
        contexts.append(ctx)
        return ctx

    yield make
    for ctx in contexts:
        ctx.conn.close()
