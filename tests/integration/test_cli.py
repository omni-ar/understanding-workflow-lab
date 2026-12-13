from __future__ import annotations

import io
import json
import sqlite3
from pathlib import Path

import pytest

from engflow import cli
from engflow.demo import run_demo


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("ENGFLOW_HOME", str(tmp_path / "var"))
    return tmp_path / "var"


def test_demo_runs_every_step_through_real_processes(capsys: pytest.CaptureFixture[str]) -> None:
    assert run_demo() == 0
    out = capsys.readouterr().out
    assert "self_approval_denied" in out
    assert "approval_required" in out


def test_a_user_name_alone_is_not_enough(home: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["seed"]) == cli.EXIT_OK
    assert cli.main(["part", "NI-1100", "--as", "usr-theo"]) == cli.EXIT_DENIED
    sessions = home / "sessions"
    sessions.mkdir()
    (sessions / "usr-theo.token").write_text("guess")
    assert cli.main(["part", "NI-1100", "--as", "usr-theo"]) == cli.EXIT_DENIED
    assert cli.main(["part", "NI-1100", "--as", "../../x"]) == cli.EXIT_REFUSED
    assert "unauthenticated" in capsys.readouterr().err


@pytest.mark.parametrize("prefix", [b"", b"\xef\xbb\xbf"], ids=["plain", "powershell-bom"])
def test_login_then_logout(
    home: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], prefix: bytes
) -> None:
    cli.main(["seed"])
    passcode = json.loads((home / "demo_credentials.json").read_text())["usr-noor"]
    piped = io.BytesIO(prefix + passcode.encode() + b"\r\n")
    monkeypatch.setattr("sys.stdin", io.TextIOWrapper(piped))
    assert cli.main(["login", "usr-noor", "--passcode-stdin"]) == cli.EXIT_OK
    assert cli.main(["bom", "show", "NI-1100-B", "--as", "usr-noor"]) == cli.EXIT_OK
    token = (home / "sessions" / "usr-noor.token").read_text()
    assert cli.main(["logout", "--as", "usr-noor"]) == cli.EXIT_OK
    (home / "sessions" / "usr-noor.token").write_text(token)  # a kept copy is useless
    assert cli.main(["part", "NI-1100", "--as", "usr-noor"]) == cli.EXIT_DENIED
    assert passcode not in capsys.readouterr().out


def test_reset_only_deletes_databases_engflow_created(home: Path) -> None:
    assert cli.main(["seed"]) == cli.EXIT_OK
    assert cli.main(["seed"]) == cli.EXIT_FAILED
    assert cli.main(["seed", "--reset"]) == cli.EXIT_OK
    (home / "engflow.db").unlink()
    conn = sqlite3.connect(home / "engflow.db")
    conn.execute("CREATE TABLE precious (x)")
    conn.close()
    assert cli.main(["seed", "--reset"]) == cli.EXIT_FAILED
    conn = sqlite3.connect(home / "engflow.db")
    assert conn.execute("SELECT COUNT(*) FROM precious").fetchone()[0] == 0
    conn.close()


def test_commands_before_seeding_explain_what_to_do(
    home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["part", "NI-1100", "--as", "usr-mira"]) == cli.EXIT_FAILED
    assert "engflow seed" in capsys.readouterr().err
