"""`engflow mcp ...`: inspect and call the MCP server as a structured client.

These commands are a fixed program, not a language model. They show what any MCP client,
including a model-driven agent, would send and receive.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from typing import Any

import anyio
from mcp.types import CallToolResult

from engflow.tools.client import Trace, connect

EXIT_OK, EXIT_TOOL_ERROR = 0, 4


def add_parser(top: Any) -> None:
    mcp = top.add_parser("mcp", help="use the MCP server through a real stdio client")
    verbs = mcp.add_subparsers(dest="verb", required=True)

    tools = verbs.add_parser("tools", help="list the tools the server offers")
    tools.add_argument("--as", dest="actor", required=True, metavar="USER_ID")
    tools.add_argument("--schemas", action="store_true", help="print full JSON schemas")

    call = verbs.add_parser("call", help="call one tool")
    call.add_argument("tool")
    call.add_argument(
        "arguments",
        nargs="*",
        metavar="NAME=VALUE",
        help="VALUE is read as JSON if it parses (1, null, [..]), otherwise as text",
    )
    call.add_argument("--json-file", type=Path, help="read all arguments from a JSON file")
    call.add_argument("--as", dest="actor", required=True, metavar="USER_ID")
    call.add_argument("--trace", action="store_true", help="print the JSON-RPC messages")

    verbs.add_parser("demo", help="scripted client session with two users")


def _home() -> Path:
    return Path(os.environ.get("ENGFLOW_HOME", "var")).resolve()


def _server_log(home: Path) -> Any:
    (home / "logs").mkdir(parents=True, exist_ok=True)
    return (home / "logs" / "mcp-server.log").open("a", encoding="utf-8")


def parse_arguments(pairs: list[str]) -> dict[str, Any]:
    parsed: dict[str, Any] = {}
    for pair in pairs:
        name, separator, raw = pair.partition("=")
        if not separator or not name:
            raise SystemExit(f"argument {pair!r} must look like NAME=VALUE")
        try:
            parsed[name] = json.loads(raw)
        except json.JSONDecodeError:
            parsed[name] = raw
    return parsed


def summarize(result: CallToolResult) -> dict[str, Any]:
    return {"is_error": result.is_error, "structured_content": result.structured_content}


def print_trace(trace: Trace) -> None:
    """One line per message. tools/list results are shortened to the tool names."""
    for entry in trace.messages:
        message = dict(entry.get("message", {}))
        tools = message.get("result", {}).get("tools") if "result" in message else None
        if tools:
            message["result"] = {"tools": [f"<{len(tools)} tool definitions omitted>"]}
        print(f"{entry['direction']:<15} {json.dumps(message, ensure_ascii=True)}")


async def _list_tools(home: Path, user: str, schemas: bool) -> int:
    with _server_log(home) as log:
        async with connect(home, user, errlog=log) as client:
            listed = await client.list_tools()
    for tool in listed.tools:
        hints = tool.annotations
        kind = "read-only" if hints and hints.read_only_hint else "prepares a draft"
        required = tool.input_schema.get("required", [])
        print(f"{tool.name}  [{kind}]  args: {', '.join(tool.input_schema['properties'])}")
        print(f"    required: {', '.join(required) or '-'}")
        print(f"    {tool.description.splitlines()[0] if tool.description else ''}")
        if schemas:
            print(json.dumps({"input": tool.input_schema, "output": tool.output_schema}, indent=2))
    return EXIT_OK


async def _call(home: Path, user: str, tool: str, arguments: dict[str, Any], trace: bool) -> int:
    recorded = Trace()
    with _server_log(home) as log:
        async with connect(home, user, trace=recorded, errlog=log) as client:
            result = await client.call_tool(tool, arguments)
    if trace:
        print_trace(recorded)
        print()
    print(json.dumps(summarize(result), indent=2, ensure_ascii=True))
    return EXIT_TOOL_ERROR if result.is_error else EXIT_OK


def main(args: argparse.Namespace) -> int:
    home = _home()
    if args.verb == "demo":
        from engflow.tools.demo import run_mcp_demo

        return run_mcp_demo()
    if args.verb == "tools":
        return anyio.run(_list_tools, home, args.actor, args.schemas)
    arguments = (
        json.loads(args.json_file.read_text(encoding="utf-8-sig"))
        if args.json_file
        else parse_arguments(args.arguments)
    )
    return anyio.run(_call, home, args.actor, args.tool, arguments, args.trace)
