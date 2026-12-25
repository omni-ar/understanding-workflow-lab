"""`engflow agent ...` commands."""

from __future__ import annotations

import argparse
import os
from pathlib import Path
from typing import Any

from engflow.agent.models import ModelChoice, default_model_id, make_live_model
from engflow.agent.runner import RunLimits, run_agent

EXIT_OK, EXIT_USAGE = 0, 2


def add_parser(top: Any) -> None:
    agent = top.add_parser("agent", help="run the Strands agent against the MCP server")
    verbs = agent.add_subparsers(dest="verb", required=True)
    verbs.add_parser("demo", help="scripted scenarios with a test-double model (free)")

    run = verbs.add_parser("run", help="one request with a real model (needs --live)")
    run.add_argument("request")
    run.add_argument("--as", dest="actor", required=True, metavar="USER_ID")
    run.add_argument(
        "--provider", choices=["ollama", "gemini", "anthropic", "bedrock"], required=True
    )
    run.add_argument(
        "--model-id",
        help="defaults: ollama qwen2.5:7b, gemini gemini-3.8-flash, anthropic claude-opus-5-5",
    )
    run.add_argument("--arm", choices=["guarded", "plain"], default="guarded")
    run.add_argument("--region", help="AWS region, required for bedrock")
    run.add_argument(
        "--live",
        action="store_true",
        help="confirm real inference (billed for anthropic and bedrock)",
    )
    run.add_argument("--max-turns", type=int, default=RunLimits.max_turns)
    run.add_argument("--max-tool-calls", type=int, default=RunLimits.max_tool_calls)
    run.add_argument("--max-total-tokens", type=int, default=RunLimits.max_total_tokens)
    run.add_argument("--timeout", type=float, default=RunLimits.timeout_seconds)
    run.add_argument(
        "--min-call-interval",
        type=float,
        default=0.0,
        help="seconds between model calls (13 keeps under 5 requests per minute)",
    )


def main(args: argparse.Namespace) -> int:
    if args.verb == "demo":
        from engflow.agent.demo import run_agent_demo

        return run_agent_demo()
    if not args.live:
        print(
            "Refusing: `agent run` calls a real model (billed unless --provider ollama). "
            "Add --live to confirm."
        )
        return EXIT_USAGE
    model_id = args.model_id or default_model_id(args.provider)
    if not model_id:
        print("Bedrock needs --model-id (copy it from the Bedrock console for your region).")
        return EXIT_USAGE
    home = Path(os.environ.get("ENGFLOW_HOME", "var")).resolve()
    model = make_live_model(ModelChoice(args.provider, model_id, args.region), live=True)
    record = run_agent(
        args.request,
        home=home,
        user_id=args.actor,
        model=model,
        mode="live_inference",
        provider=args.provider,
        arm=args.arm,
        limits=RunLimits(
            args.max_turns,
            args.max_tool_calls,
            args.max_total_tokens,
            args.timeout,
            args.min_call_interval,
        ),
        record_dir=home / "agent-runs",
    )
    print(record.to_json())
    return EXIT_OK
