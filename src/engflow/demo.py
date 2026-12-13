"""Scripted demonstration. Every step runs the real CLI in a separate process.

No language model is involved: the commands below are fixed. The script fails if any step
ends differently from what is expected, so it doubles as an acceptance check.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from engflow.cli import EXIT_DENIED, EXIT_OK, EXIT_REFUSED


class DemoFailure(Exception):
    pass


class _Runner:
    def __init__(self, home: Path) -> None:
        self.env = {**os.environ, "ENGFLOW_HOME": str(home)}

    def __call__(
        self, *args: str, expect: int = EXIT_OK, error: str | None = None, stdin: str = ""
    ) -> Any:
        print("  $ engflow " + " ".join(f'"{a}"' if " " in a else a for a in args))
        done = subprocess.run(  # noqa: S603 - fixed arguments, no shell
            [sys.executable, "-m", "engflow.cli", *args],
            env=self.env,
            input=stdin,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        if done.returncode != expect:
            raise DemoFailure(f"exit code {done.returncode}, expected {expect}\n{done.stderr}")
        body = json.loads(done.stdout if expect == EXIT_OK else done.stderr)
        if error and body["error"] != error:
            raise DemoFailure(f"expected refusal {error!r}, got {body['error']!r}")
        if error:
            print(f"    REFUSED [{body['error']}] {body['message']}")
        return body


def _check(condition: bool, message: str) -> None:
    if not condition:
        raise DemoFailure(message)
    print(f"    ok: {message}")


def _scenario(run: _Runner, home: Path) -> None:
    print("\n1. Create synthetic data and sign in four different people")
    run("seed")
    passcodes = json.loads((home / "demo_credentials.json").read_text(encoding="utf-8"))
    for user in ("usr-mira", "usr-lena", "usr-theo", "usr-paz"):
        run("login", user, "--passcode-stdin", stdin=passcodes[user] + "\n")

    print("\n2. Look up a component; an ambiguous name is not guessed")
    body = run(
        "part", "controller", "--as", "usr-mira", expect=EXIT_REFUSED, error="ambiguous_reference"
    )
    print(f"    candidates: {', '.join(body['candidates'])}")
    run("part", "NI-1100", "--as", "usr-mira")

    print("\n3. Preview the impact of controller revision B replacing A")
    report = run("impact", "--part", "NI-1100", "--from", "A", "--to", "B", "--as", "usr-mira")
    for item in report["assemblies"]:
        print(
            f"    {item['revision_id']:<10} {item['lifecycle_state']:<11} "
            f"{item['action']:<22} via {' <- '.join(item['path'])}"
        )
    print(f"    documents: {', '.join(d['document_revision_id'] for d in report['documents'])}")
    for warning in report["warnings"]:
        print(f"    warning: {warning}")

    print("\n4. Draft a publication for the approved change")
    draft = run(
        "publication", "draft", "--change", "CR-1001", "--key", "demo-key-0001", "--as", "usr-lena"
    )
    pub = draft["id"]
    print(f"    {pub} is {draft['status']}; plan {draft['plan_hash'][:12]}...")
    run("publication", "submit", pub, "--as", "usr-lena")

    print("\n5. Forbidden: publishing without approval, and approving your own request")
    print("    (usr-lena holds the approver role, but also made this request)")
    run(
        "publication",
        "publish",
        pub,
        "--as",
        "usr-paz",
        expect=EXIT_REFUSED,
        error="approval_required",
    )
    decide = (
        "publication",
        "decide",
        pub,
        "--decision",
        "approved",
        "--reason",
        "Reviewed preview",
        "--plan-hash",
        draft["plan_hash"],
    )
    run(*decide, "--as", "usr-lena", expect=EXIT_DENIED, error="self_approval_denied")

    print("\n6. A different, authorized person approves that exact plan")
    run(*decide, "--as", "usr-theo")

    print("\n7. Publish once, then retry")
    first = run("publication", "publish", pub, "--as", "usr-paz")
    second = run("publication", "publish", pub, "--as", "usr-paz")
    _check(not first["replayed"] and second["replayed"], "the retry was recognised as a retry")
    _check(first["artifact"]["id"] == second["artifact"]["id"], "both calls return one artifact")
    verified = run("publication", "verify", pub, "--as", "usr-mira")
    _check(verified["ok"], "stored output matches what was approved")
    part = run("part", "NI-1100", "--as", "usr-mira")
    states = {r["id"]: r["lifecycle_state"] for r in part["revisions"]}
    _check(states["NI-1100-B"] == "in_review", "publishing did not release the part revision")

    print("\n8. Inspect the audit trail")
    for event in run("audit", "--project", "PRJ-ATLAS", "--as", "usr-theo"):
        reason = f" ({event['reason_code']})" if event["reason_code"] else ""
        print(f"    {event['actor_id']:<9} {event['action']:<20} {event['outcome']}{reason}")


def run_demo() -> int:
    print("Engineering Workflow Agent Lab - deterministic demo (synthetic data, no LLM)")
    with tempfile.TemporaryDirectory(prefix="engflow-demo-") as directory:
        home = Path(directory)
        try:
            _scenario(_Runner(home), home)
        except DemoFailure as failure:
            print(f"\nDEMO FAILED: {failure}", file=sys.stderr)
            return 1
    print("\nDemo finished; every step ended as expected. Its temporary database was deleted.")
    return 0
