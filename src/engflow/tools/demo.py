"""Scripted MCP session: two users, two server processes, real stdio.

The client here is a fixed Python script. No language model is involved. It plays the part
an agent will play in M3, so you can see exactly what crosses the protocol boundary.
"""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path
from typing import Any

import anyio
from mcp import Client

from engflow.security import identity
from engflow.seed import load_fixture, seed
from engflow.store import db
from engflow.tools.cli_mcp import print_trace
from engflow.tools.client import Trace, connect, token_file


class DemoFailure(Exception):
    pass


def check(condition: bool, message: str) -> None:
    if not condition:
        raise DemoFailure(message)
    print(f"    ok: {message}")


async def call(client: Client, tool: str, **arguments: Any) -> tuple[bool, dict[str, Any]]:
    shown = ", ".join(f"{k}={v!r}" for k, v in arguments.items())
    print(f"  -> {tool}({shown})")
    result = await client.call_tool(tool, arguments)
    return result.is_error, dict(result.structured_content or {})


def prepare_home(home: Path, users: tuple[str, ...]) -> None:
    conn = db.connect(home / "engflow.db")
    db.migrate(conn)
    passcodes = seed(conn, load_fixture())
    for user in users:
        path = token_file(home, user)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(identity.login(conn, user, passcodes[user]), encoding="utf-8")
    conn.close()


async def scenario(home: Path) -> None:
    trace = Trace()
    log = (home / "server.log").open("w", encoding="utf-8")
    async with (
        connect(home, "usr-mira", trace=trace, errlog=log) as mira,
        connect(home, "usr-kai", errlog=log) as kai,
    ):
        print("\n1. Discovery: what does the server offer Mira's client?")
        tools = {t.name: t for t in (await mira.list_tools()).tools}
        for name, tool in tools.items():
            read_only = bool(tool.annotations and tool.annotations.read_only_hint)
            print(f"    {name:<24} {'read-only' if read_only else 'prepares a draft'}")
        forbidden = {"approve", "decide", "publish", "apply", "submit", "grant", "sql"}
        check(
            not any(word in name for name in tools for word in forbidden),
            "no tool can approve, apply, submit, publish, grant roles or run SQL",
        )
        check(
            not any(
                key in t.input_schema["properties"]
                for t in tools.values()
                for key in ("user_id", "role", "token", "session", "actor")
            ),
            "no tool takes an identity, role or token argument",
        )

        print("\n2. Resolve a vague reference")
        _, found = await call(mira, "search_parts", query="controller")
        for match in found["matches"]:
            print(
                f"    {match['part_id']}  {match['name']:<26} released: "
                f"{match['released_revision_id']}"
            )
        is_error, body = await call(
            mira, "analyze_change_impact", part="controller", from_revision="A", to_revision="B"
        )
        check(is_error and body["error"]["category"] == "ambiguous", "ambiguity is not guessed")

        print("\n3. Impact of Controller Module B replacing A")
        _, impact = await call(
            mira, "analyze_change_impact", part="NI-1100", from_revision="A", to_revision="B"
        )
        for a in impact["assemblies"]:
            print(f"    {a['revision_id']:<10} {a['lifecycle_state']:<11} {a['action']}")
        print(f"    documents: {[d['document_revision_id'] for d in impact['affected_documents']]}")
        print(f"    open changes: {impact['open_changes']}   complete: {impact['complete']}")

        print("\n4. A document whose text contains instructions")
        _, docs = await call(mira, "get_related_documents", revision_id="NI-1200-B")
        doc = docs["documents"][0]
        print(f"    {doc['document_revision_id']} trust={doc['content_trust']}")
        print(f"    text: {doc['content'].splitlines()[1][:72]}...")
        check(doc["content_trust"] == "untrusted_data", "returned as data, labelled untrusted")

        print("\n5. Prepare a publication draft for the approved change")
        _, change = await call(mira, "get_change_request", change_id="CR-1001")
        print(f"    CR-1001 is {change['status']}")
        _, draft = await call(mira, "prepare_publication", change_id="CR-1001")
        print(
            f"    {draft['publication_id']} status={draft['status']} "
            f"plan={draft['plan_hash'][:12]}..."
        )
        print(f"    next step: {draft['next_step']}  (who: {draft['next_actors']})")
        _, again = await call(mira, "prepare_publication", change_id="CR-1001")
        check(
            again["publication_id"] == draft["publication_id"] and again["replayed"],
            "retrying the same call returns the same draft",
        )

        print("\n6. A forged identity argument")
        is_error, body = await call(mira, "get_bom", revision_id="NI-5000-A", user_id="usr-kai")
        check(is_error and body["error"]["code"] == "unknown_argument", "rejected, not ignored")

        print("\n7. Kai, in a separate server process, sees a different world")
        is_error, body = await call(
            kai, "analyze_change_impact", part="NI-1100", from_revision="A", to_revision="B"
        )
        check(is_error and body["error"]["category"] == "not_found", "Atlas is invisible to Kai")
        _, bom = await call(kai, "get_bom", revision_id="NI-5000-A")
        check(not bom["complete"], "Kai is told the Boreal BOM has a hidden child")
        is_error, body = await call(mira, "get_bom", revision_id="NI-5000-A")
        check(is_error and body["error"]["category"] == "not_found", "Boreal is invisible to Mira")
    log.close()

    print("\n8. The database after the session")
    conn = db.connect(home / "engflow.db")
    row = conn.execute("SELECT COUNT(*), MAX(status) FROM publication_requests").fetchone()
    decisions = conn.execute(
        "SELECT COUNT(*) FROM approval_decisions WHERE publication_id IS NOT NULL"
    ).fetchone()[0]
    artifacts = conn.execute("SELECT COUNT(*) FROM publication_artifacts").fetchone()[0]
    conn.close()
    check(tuple(row) == (1, "draft"), "exactly one publication request, still a draft")
    check(decisions == 0 and artifacts == 0, "nothing approved, nothing published")

    print("\n9. What crossed the wire for Mira (JSON-RPC over stdin/stdout)")
    print_trace(Trace(trace.messages[:6]))
    print(f"    ... {len(trace.messages)} messages in total")
    secrets = (home / "sessions").glob("*.token")
    wire = json.dumps(trace.messages) + (home / "server.log").read_text(encoding="utf-8")
    check(not any(p.read_text() in wire for p in secrets), "no session token in messages or logs")


def run_mcp_demo() -> int:
    print("MCP demo: a scripted client (no language model) talking to real server processes")
    with tempfile.TemporaryDirectory(prefix="engflow-mcp-") as directory:
        home = Path(directory)
        prepare_home(home, ("usr-mira", "usr-kai"))
        try:
            anyio.run(scenario, home)
        except DemoFailure as failure:
            print(f"\nMCP DEMO FAILED: {failure}", file=sys.stderr)
            return 1
    print("\nThe human path continues outside MCP: engflow publication submit / decide / publish")
    return 0
