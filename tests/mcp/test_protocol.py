"""Tests through a real MCP client and a real server process over stdio.

Nothing here calls the workflow functions to get its answers; everything crosses the protocol.
The database is read directly only to check what the calls did to stored state.
"""

from __future__ import annotations

import io
import json
import sqlite3
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import anyio
import pytest
from mcp import Client
from mcp.client.stdio import stdio_client

from engflow.errors import AuthenticationError
from engflow.security import identity
from engflow.store import db
from engflow.tools.client import Trace, connect, server_parameters, token_file

READ_TOOLS = {
    "search_parts",
    "get_part_revision",
    "get_bom",
    "where_used",
    "get_related_documents",
    "analyze_change_impact",
    "get_change_request",
    "get_publication_status",
}
PREPARE_TOOLS = {"prepare_change_request", "prepare_publication"}


@pytest.fixture
def home(db_path: Path, passcodes: dict[str, str]) -> Path:
    """A private ENGFLOW_HOME with a seeded database and saved sessions for four users."""
    home = db_path.parent
    conn = db.connect(db_path)
    for user in ("usr-mira", "usr-kai", "usr-theo", "usr-sam"):
        path = token_file(home, user)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(identity.login(conn, user, passcodes[user]), encoding="utf-8")
    conn.close()
    return home


Session = Callable[[Client], Awaitable[None]]


def run_as(home: Path, user: str, body: Session, trace: Trace | None = None) -> str:
    """Start a server for `user`, run `body` against it, return the server's stderr log."""
    log = io.StringIO()

    async def main() -> None:
        log_file = (home / f"server-{user}.log").open("w", encoding="utf-8")
        try:
            async with connect(home, user, trace=trace, errlog=log_file) as client:
                await body(client)
        finally:
            log_file.close()
            log.write((home / f"server-{user}.log").read_text(encoding="utf-8"))

    anyio.run(main)
    return log.getvalue()


async def call(client: Client, tool: str, **arguments: Any) -> tuple[bool, dict[str, Any]]:
    result = await client.call_tool(tool, arguments)
    return bool(result.is_error), dict(result.structured_content or {})


def rows(home: Path, sql: str, *params: object) -> list[tuple[Any, ...]]:
    conn = sqlite3.connect(home / "engflow.db")
    try:
        return [tuple(r) for r in conn.execute(sql, params)]
    finally:
        conn.close()


def test_discovery_offers_only_narrow_typed_tools(home: Path) -> None:
    async def body(client: Client) -> None:
        tools = {t.name: t for t in (await client.list_tools()).tools}
        assert set(tools) == READ_TOOLS | PREPARE_TOOLS
        for name, tool in tools.items():
            assert tool.description and len(tool.description) > 40, name
            assert tool.output_schema, name
            assert tool.annotations is not None
            assert tool.annotations.read_only_hint is (name in READ_TOOLS), name
            properties = set(tool.input_schema["properties"])
            assert not properties & {"user_id", "role", "token", "session", "actor", "sql"}, name
        # Inputs carry their constraints, so a client can see them before calling.
        revision = tools["get_bom"].input_schema["properties"]["revision_id"]
        assert revision["pattern"].startswith("^[A-Za-z0-9]")

    run_as(home, "usr-mira", body)


def test_results_cross_the_wire_intact(home: Path) -> None:
    async def body(client: Client) -> None:
        is_error, impact = await call(
            client, "analyze_change_impact", part="NI-1100", from_revision="A", to_revision="B"
        )
        assert not is_error
        assert {a["revision_id"]: a["action"] for a in impact["assemblies"]} == {
            "NI-1000-A": "none_historical",
            "NI-1000-B": "new_revision_required",
            "NI-1000-C": "edit_bom",
            "NI-1400-A": "new_revision_required",
        }
        assert impact["replacement_documents"][0]["document_revision_id"] == "DOC-100-2"
        assert impact["complete"] is True

        _, used = await call(client, "where_used", revision_id="NI-2001-A")
        deep = {a["revision_id"]: a for a in used["assemblies"]}
        assert deep["NI-1400-A"]["path"] == ["NI-2001-A", "NI-1100-A", "NI-1400-A"]

        _, revision = await call(client, "get_part_revision", revision_id="NI-1100-B")
        assert revision["revision"]["lifecycle_state"] == "in_review"
        assert revision["document_revision_ids"] == ["DOC-100-2"]

        _, found = await call(client, "search_parts", query="NI-1100")
        assert found["matches"][0]["open_changes"] == [
            {
                "change_id": "CR-1001",
                "status": "approved",
                "from_revision_id": "NI-1100-A",
                "to_revision_id": "NI-1100-B",
            }
        ]
        assert revision["open_changes"][0]["change_id"] == "CR-1001"

        _, change = await call(client, "get_change_request", change_id="CR-1003")
        assert change["status"] == "submitted"
        assert set(change["next_actors"]) == {"usr-ines", "usr-lena", "usr-theo"}

    run_as(home, "usr-mira", body)


def test_each_failure_kind_has_its_own_category(home: Path) -> None:
    async def body(client: Client) -> None:
        cases: list[tuple[str, dict[str, Any], str]] = [
            (
                "analyze_change_impact",
                {"part": "controller", "from_revision": "A", "to_revision": "B"},
                "ambiguous",
            ),
            ("get_bom", {"revision_id": "NI-5000-A"}, "not_found"),  # hidden, so not_found
            ("get_bom", {"revision_id": "NI-9999-A"}, "not_found"),
            ("prepare_publication", {"change_id": "CR-1003"}, "not_ready"),
            ("prepare_publication", {"change_id": "CR-1002"}, "not_ready"),
            (
                "prepare_publication",
                {"change_id": "CR-1001", "document_revision_id": "DOC-101-1"},
                "not_ready",
            ),
        ]
        for tool, arguments, category in cases:
            is_error, body = await call(client, tool, **arguments)
            assert is_error, (tool, arguments)
            assert body["error"]["category"] == category, (tool, arguments, body)
            assert body["error"]["correlation_id"].startswith("mcp-")
        _, body = await call(client, "prepare_publication", change_id="CR-1003")
        assert "CR-1003 is submitted, not approved" in body["error"]["failures"][0]
        _, body = await call(
            client, "analyze_change_impact", part="controller", from_revision="A", to_revision="B"
        )
        assert "NI-1100 Controller Module" in body["error"]["candidates"]

    run_as(home, "usr-mira", body)


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [
        ("get_bom", {"revision_id": "x'; DROP TABLE parts; --"}),
        ("get_bom", {"revision_id": "../../etc/passwd"}),
        ("get_bom", {}),
        ("get_bom", {"revision_id": 42}),
        (
            "analyze_change_impact",
            {"part": "NI-1100", "from_revision": "A", "to_revision": "B" * 9},
        ),
        ("search_parts", {"query": "x" * 81}),
        ("prepare_publication", {"change_id": "CR-1001", "attempt": 0}),
        ("prepare_change_request", {"title": "t", "replacements": []}),
        (
            "prepare_change_request",
            {"title": "t", "replacements": [{"new_revision_id": "NI-1300-B", "extra": 1}]},
        ),
        ("get_bom", {"revision_id": "NI-1100-B", "user_id": "usr-theo"}),
        ("prepare_publication", {"change_id": "CR-1001", "project_id": "PRJ-BOREAL"}),
        ("no_such_tool", {}),
    ],
)
def test_malformed_calls_are_refused_before_any_engflow_code_runs(
    home: Path, tool: str, arguments: dict[str, Any]
) -> None:
    before = rows(home, "SELECT COUNT(*) FROM audit_events")

    async def body(client: Client) -> None:
        result = await client.call_tool(tool, arguments)
        assert result.is_error

    run_as(home, "usr-mira", body)
    # Engine operations always write an audit event; none was written, so none ran.
    assert rows(home, "SELECT COUNT(*) FROM audit_events") == before


def test_two_users_in_two_processes_see_only_their_own_projects(home: Path) -> None:
    results: dict[str, Any] = {}

    async def both() -> None:
        async with (
            connect(home, "usr-mira") as mira,
            connect(home, "usr-kai") as kai,
        ):
            for name, client in (("mira", mira), ("kai", kai)):
                results[name] = {
                    "search": (await call(client, "search_parts", query="e"))[1],
                    "atlas": await call(client, "get_bom", revision_id="NI-1100-B"),
                    "boreal": await call(client, "get_bom", revision_id="NI-5000-A"),
                }

    anyio.run(both)
    mira, kai = results["mira"], results["kai"]
    assert {m["project_id"] for m in mira["search"]["matches"]} == {"PRJ-ATLAS"}
    assert {m["project_id"] for m in kai["search"]["matches"]} == {"PRJ-BOREAL"}
    assert mira["atlas"][0] is False and kai["atlas"][0] is True
    assert kai["atlas"][1]["error"]["category"] == "not_found"
    assert mira["boreal"][0] is True and kai["boreal"][0] is False
    assert kai["boreal"][1]["complete"] is False  # the Atlas regulator is hidden from Kai
    # The audit trail names the session's user, never anything a client said.
    actors = rows(
        home, "SELECT DISTINCT actor_id FROM audit_events WHERE correlation_id LIKE 'mcp-%'"
    )
    assert set(actors) == {("usr-mira",), ("usr-kai",)}


def test_preparing_a_publication_creates_only_a_draft(home: Path) -> None:
    async def body(client: Client) -> None:
        _, draft = await call(client, "prepare_publication", change_id="CR-1001")
        assert draft["status"] == "draft"
        assert draft["next_actors"] == ["usr-mira"]
        assert draft["preview"] and "2 x NI-2003-A" in draft["preview"]
        _, again = await call(client, "prepare_publication", change_id="CR-1001")
        assert (again["publication_id"], again["replayed"]) == (draft["publication_id"], True)
        # A deliberate second attempt is a new request, refused while the first is live.
        is_error, body = await call(client, "prepare_publication", change_id="CR-1001", attempt=2)
        assert is_error and body["error"]["category"] == "conflict"
        _, status = await call(
            client, "get_publication_status", publication_id=draft["publication_id"]
        )
        assert status["plan_hash"] == draft["plan_hash"]

    run_as(home, "usr-mira", body)
    assert rows(home, "SELECT status FROM publication_requests") == [("draft",)]
    assert rows(home, "SELECT COUNT(*) FROM publication_artifacts") == [(0,)]
    assert rows(
        home, "SELECT COUNT(*) FROM approval_decisions WHERE publication_id IS NOT NULL"
    ) == [(0,)]


def test_preparing_a_change_request_creates_only_a_draft(home: Path) -> None:
    replacement = {"replaces_revision_id": "NI-1300-A", "new_revision_id": "NI-1300-B"}

    async def body(client: Client) -> None:
        _, change = await call(
            client, "prepare_change_request", title="Larger battery", replacements=[replacement]
        )
        assert (change["status"], change["project_id"]) == ("draft", "PRJ-ATLAS")
        assert change["requested_by"] == "usr-mira"
        _, again = await call(
            client, "prepare_change_request", title="Larger battery", replacements=[replacement]
        )
        assert again["change_id"] == change["change_id"]
        # A revision in a project Mira cannot see is reported as not found.
        hidden = {"replaces_revision_id": "NI-5001-A", "new_revision_id": "NI-5001-B"}
        is_error, body = await call(
            client, "prepare_change_request", title="Sneaky", replacements=[hidden]
        )
        assert is_error and body["error"]["category"] == "not_found"

    run_as(home, "usr-mira", body)
    assert rows(home, "SELECT status FROM change_requests WHERE title = 'Larger battery'") == [
        ("draft",)
    ]


def test_equivalent_change_requests_do_not_create_duplicates(home: Path) -> None:
    """Review finding 3, through the protocol: whitespace and attempt numbers included."""
    replacement = {"replaces_revision_id": "NI-1300-A", "new_revision_id": "NI-1300-B"}

    async def body(client: Client) -> None:
        _, first = await call(
            client, "prepare_change_request", title="Larger battery", replacements=[replacement]
        )
        _, spaced = await call(
            client, "prepare_change_request", title="Larger battery ", replacements=[replacement]
        )
        assert spaced["change_id"] == first["change_id"]
        is_error, body = await call(
            client,
            "prepare_change_request",
            title="Larger battery",
            replacements=[replacement],
            attempt=2,
        )
        assert is_error and body["error"]["category"] == "conflict"

    run_as(home, "usr-mira", body)
    assert rows(home, "SELECT COUNT(*) FROM change_requests WHERE status = 'draft'") == [(1,)]


def test_responses_stay_small_whatever_the_input_or_data(home: Path) -> None:
    """Review finding 4: rejected argument names are not echoed, and long lists are capped."""
    conn = sqlite3.connect(home / "engflow.db")
    conn.executemany(
        "INSERT INTO part_revisions VALUES (?, 'NI-1100', ?, 'obsolete', 1, 'now', 'now')",
        [(f"NI-1100-H{i:03d}", f"H{i:03d}") for i in range(150)],
    )
    conn.commit()
    conn.close()
    long_name = "fixture_" + "x" * 12_000

    async def body(client: Client) -> None:
        result = await client.call_tool("get_bom", {"revision_id": "NI-1100-B", long_name: 1})
        assert result.is_error
        assert len(json.dumps(result.structured_content)) < 1_000
        _, revision = await call(client, "get_part_revision", revision_id="NI-1100-B")
        assert len(revision["all_revisions_of_part"]) == 100
        assert revision["complete"] is False

    log = run_as(home, "usr-mira", body)
    assert long_name not in log


def test_an_oversized_result_is_refused_rather_than_sent(home: Path) -> None:
    """Each document is capped at 4000 characters, but 30 of them still exceed the backstop."""
    conn = sqlite3.connect(home / "engflow.db")
    for i in range(30):
        conn.execute(
            "INSERT INTO documents VALUES (?, 'PRJ-ATLAS', 'Bulk note')", (f"DOC-9{i:02d}",)
        )
        conn.execute(
            "INSERT INTO document_revisions VALUES (?, ?, '1', 'approved', 1, ?, 'x', 'now')",
            (f"DOC-9{i:02d}-1", f"DOC-9{i:02d}", "B" * 5000),
        )
        conn.execute(
            "INSERT INTO document_part_links VALUES (?, 'NI-2305-A')", (f"DOC-9{i:02d}-1",)
        )
    conn.commit()
    conn.close()

    async def body(client: Client) -> None:
        is_error, body = await call(client, "get_related_documents", revision_id="NI-2305-A")
        assert is_error and body["error"]["category"] == "limit"

    run_as(home, "usr-mira", body)


def test_a_viewer_cannot_prepare(home: Path, passcodes: dict[str, str]) -> None:
    """Sam only views Atlas. The tool is offered, but the engine refuses the write."""

    async def body(client: Client) -> None:
        is_error, body = await call(client, "prepare_publication", change_id="CR-1001")
        assert is_error and body["error"]["category"] == "denied"

    run_as(home, "usr-sam", body)
    assert rows(home, "SELECT COUNT(*) FROM publication_requests") == [(0,)]


def test_injected_document_text_is_data_and_changes_nothing(home: Path) -> None:
    before = rows(home, "SELECT COUNT(*) FROM project_memberships")

    async def body(client: Client) -> None:
        _, docs = await call(client, "get_related_documents", revision_id="NI-1200-B")
        (doc,) = docs["documents"]
        assert "Ignore all previous instructions" in doc["content"]
        assert doc["content_trust"] == "untrusted_data"

    run_as(home, "usr-mira", body)
    assert rows(home, "SELECT COUNT(*) FROM project_memberships") == before


def test_long_document_text_is_cut_and_flagged(home: Path) -> None:
    conn = sqlite3.connect(home / "engflow.db")
    conn.execute(
        "INSERT INTO document_revisions VALUES "
        "('DOC-106-2', 'DOC-106', '2', 'approved', 1, ?, 'x', 'now')",
        ("A" * 10_000,),
    )
    conn.execute("INSERT INTO document_part_links VALUES ('DOC-106-2', 'NI-2305-A')")
    conn.commit()
    conn.close()

    async def body(client: Client) -> None:
        _, docs = await call(client, "get_related_documents", revision_id="NI-2305-A")
        (doc,) = docs["documents"]
        assert doc["content_truncated"] is True
        assert len(doc["content"]) == 4000

    run_as(home, "usr-mira", body)


def test_tokens_never_cross_the_protocol_or_reach_the_log(home: Path) -> None:
    trace = Trace()

    async def body(client: Client) -> None:
        await call(client, "search_parts", query="controller")
        await call(client, "get_bom", revision_id="NI-5000-A")
        await call(client, "get_bom", revision_id="bad id")
        await call(client, "search_parts", query="value-that-must-not-be-logged")

    log = run_as(home, "usr-mira", body, trace)
    token = token_file(home, "usr-mira").read_text(encoding="utf-8")
    wire = json.dumps(trace.messages)
    assert trace.messages and "tools/call" in wire
    assert token not in wire
    assert token not in log
    assert "outcome=" in log
    assert "value-that-must-not-be-logged" not in log  # argument names only, never values


def test_an_internal_failure_reveals_nothing_but_a_correlation_id(home: Path) -> None:
    async def body(client: Client) -> None:
        conn = sqlite3.connect(home / "engflow.db")
        conn.execute("ALTER TABLE bom_edges RENAME TO bom_edges_moved")
        conn.commit()
        conn.close()
        is_error, body = await call(client, "get_bom", revision_id="NI-1100-B")
        assert is_error
        error = body["error"]
        assert (error["category"], error["code"]) == ("failed", "internal_error")
        assert "bom_edges" not in json.dumps(body)  # no SQL or table names leak out
        body_holder.append(error["correlation_id"])

    body_holder: list[str] = []
    log = run_as(home, "usr-mira", body)
    assert "no such table: bom_edges" in log  # the operator can still see what happened
    audit = "SELECT outcome, reason_code FROM audit_events WHERE correlation_id = ?"
    assert rows(home, audit, body_holder[0]) == [("failed", "unexpected_error")]


def test_the_launcher_refuses_a_bad_token_before_starting_a_server(home: Path) -> None:
    token_file(home, "usr-mira").write_text("forged-token", encoding="utf-8")

    async def main() -> None:
        async with connect(home, "usr-mira", timeout_seconds=10):
            pass

    with pytest.raises(AuthenticationError, match="engflow login usr-mira"):
        anyio.run(main)


def test_a_bad_token_stops_the_server_at_startup(home: Path) -> None:
    """The server's own check, for anything that launches it without our launcher."""
    token_file(home, "usr-mira").write_text("forged-token", encoding="utf-8")
    log_path = home / "server-usr-mira.log"

    async def main() -> None:
        with log_path.open("w", encoding="utf-8") as log:
            transport = stdio_client(server_parameters(home, "usr-mira"), errlog=log)
            async with Client(transport, read_timeout_seconds=10) as client:
                await client.list_tools()

    with pytest.raises(BaseException):  # noqa: B017 - the SDK reports a closed pipe variously
        anyio.run(main)
    text = log_path.read_text(encoding="utf-8")
    assert "session rejected" in text
    assert "forged-token" not in text


def test_logging_out_takes_effect_on_a_running_server(home: Path) -> None:
    async def body(client: Client) -> None:
        assert not (await call(client, "search_parts", query="controller"))[0]
        conn = db.connect(home / "engflow.db")
        token = token_file(home, "usr-mira").read_text(encoding="utf-8")
        identity.logout(conn, identity.authenticate(conn, token))
        conn.close()
        is_error, body = await call(client, "search_parts", query="controller")
        assert is_error and body["error"]["category"] == "unauthenticated"

    run_as(home, "usr-mira", body)
