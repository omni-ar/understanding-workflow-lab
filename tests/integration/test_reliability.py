"""Competing writers and interrupted work, using real connections, threads and processes."""

from __future__ import annotations

import subprocess
import sys
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from conftest import As
from engflow.context import Context
from engflow.errors import BomCycleError, DecisionConflictError, EngflowError
from engflow.security import identity
from engflow.store import db, repo
from engflow.workflows import publication, structure
from helpers import KEY, approved, last_audit, scalar, submitted


def race(db_path: Path, tokens: list[str], work: Callable[[Context, int], object]) -> list[object]:
    """Start every worker at once, each on its own connection; return results or errors."""
    barrier = threading.Barrier(len(tokens))

    def run(index: int) -> object:
        conn = db.connect(db_path, timeout=30)
        try:
            ctx = Context(conn, identity.authenticate(conn, tokens[index]))
            barrier.wait(timeout=30)
            return work(ctx, index)
        except EngflowError as error:
            return error
        finally:
            conn.close()

    with ThreadPoolExecutor(len(tokens)) as pool:
        return list(pool.map(run, range(len(tokens))))


def login(db_path: Path, passcodes: dict[str, str], *users: str) -> list[str]:
    conn = db.connect(db_path)
    tokens = [identity.login(conn, user, passcodes[user]) for user in users]
    conn.close()
    return tokens


def test_two_approvers_at_once_produce_one_decision(
    as_user: As, db_path: Path, passcodes: dict[str, str]
) -> None:
    mira = as_user("usr-mira")
    pub = submitted(mira)
    verdicts = ("approved", "rejected")

    def decide(ctx: Context, index: int) -> object:
        return publication.decide_publication(
            ctx, pub.id, verdicts[index], "reviewed", reviewed_hash=pub.plan_hash
        )

    results = race(db_path, login(db_path, passcodes, "usr-theo", "usr-ines"), decide)
    winners = [r for r in results if isinstance(r, publication.PublicationView)]
    losers = [r for r in results if isinstance(r, DecisionConflictError)]
    assert (len(winners), len(losers)) == (1, 1)
    stored = publication.get_publication(mira, pub.id)
    assert stored.decision is not None
    assert stored.decision.decision == stored.status == winners[0].status


def test_eight_publishers_at_once_produce_one_artifact(
    as_user: As, db_path: Path, passcodes: dict[str, str]
) -> None:
    mira = as_user("usr-mira")
    pub = approved(mira, as_user("usr-theo"))
    results = race(
        db_path,
        login(db_path, passcodes, *["usr-paz"] * 8),
        lambda ctx, _: publication.publish(ctx, pub.id),
    )
    assert all(isinstance(r, publication.PublishResult) for r in results), results
    published = [r for r in results if isinstance(r, publication.PublishResult)]
    assert [r.replayed for r in published].count(False) == 1
    assert len({r.artifact.id for r in published}) == 1
    assert scalar(mira, "SELECT COUNT(*) FROM publication_artifacts") == 1


def test_same_key_at_once_creates_one_request(
    as_user: As, db_path: Path, passcodes: dict[str, str]
) -> None:
    results = race(
        db_path,
        login(db_path, passcodes, *["usr-mira"] * 6),
        lambda ctx, _: publication.draft_publication(ctx, "CR-1001", KEY),
    )
    assert len({r.id for r in results if isinstance(r, publication.PublicationView)}) == 1
    assert scalar(as_user("usr-mira"), "SELECT COUNT(*) FROM publication_requests") == 1


def test_two_edges_that_are_only_a_cycle_together(
    as_user: As, db_path: Path, passcodes: dict[str, str]
) -> None:
    """Each edge is legal alone. Checking outside the write transaction would accept both."""
    edges = (("NI-1100-C", "NI-1300-B"), ("NI-1300-B", "NI-1100-C"))
    results = race(
        db_path,
        login(db_path, passcodes, "usr-mira", "usr-lena"),
        lambda ctx, i: structure.add_bom_edge(ctx, *edges[i], 1, expected_version=1),
    )
    assert sum(isinstance(r, repo.PartRevision) for r in results) == 1, results
    assert sum(isinstance(r, BomCycleError) for r in results) == 1, results


def test_error_halfway_rolls_back_is_audited_and_can_be_retried(
    as_user: As, monkeypatch: pytest.MonkeyPatch
) -> None:
    paz = as_user("usr-paz")
    pub = approved(as_user("usr-mira"), as_user("usr-theo"))

    def fail(*args: object, **kwargs: object) -> None:
        raise OSError("injected failure after the artifact insert")

    monkeypatch.setattr(repo, "set_publication_status", fail)
    with pytest.raises(OSError, match="injected"):
        publication.publish(paz, pub.id)
    monkeypatch.undo()
    assert scalar(paz, "SELECT COUNT(*) FROM publication_artifacts") == 0
    assert publication.get_publication(paz, pub.id).status == "approved"
    assert last_audit(paz) == ("usr-paz", "publication.publish", "failed", "unexpected_error")
    assert not publication.publish(paz, pub.id).replayed


CRASH = """
import os, sys
from pathlib import Path
from engflow.context import Context
from engflow.security import identity
from engflow.store import db, repo
from engflow.workflows import publication

conn = db.connect(Path(sys.argv[1]))
ctx = Context(conn, identity.authenticate(conn, sys.argv[2]))
store = repo.insert_artifact

def store_then_die(conn, artifact):
    store(conn, artifact)
    assert conn.execute("SELECT COUNT(*) FROM publication_artifacts").fetchone()[0] == 1
    os._exit(77)  # no cleanup, no rollback: the process is simply gone

repo.insert_artifact = store_then_die
publication.publish(ctx, sys.argv[3])
"""


def test_process_killed_between_writes_leaves_a_resumable_state(
    as_user: As, db_path: Path, passcodes: dict[str, str]
) -> None:
    pub = approved(as_user("usr-mira"), as_user("usr-theo"))
    token = login(db_path, passcodes, "usr-paz")[0]
    died = subprocess.run(
        [sys.executable, "-c", CRASH, str(db_path), token, pub.id], timeout=60, check=False
    )
    assert died.returncode == 77  # reached the point after the first insert
    paz = as_user("usr-paz")
    assert scalar(paz, "SELECT COUNT(*) FROM publication_artifacts") == 0
    assert publication.get_publication(paz, pub.id).status == "approved"
    assert not publication.publish(paz, pub.id).replayed
    assert publication.verify_publication(paz, pub.id).ok
