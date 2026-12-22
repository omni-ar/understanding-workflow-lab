"""`engflow eval run`: run one arm over the scenarios and print a summary."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from typing import Any

from engflow.agent.models import DEFAULT_ANTHROPIC_MODEL, ModelChoice, make_live_model
from engflow.eval import run as runner
from engflow.eval.scenarios import load, select

EXIT_OK, EXIT_USAGE = 0, 2


def add_parser(top: Any) -> None:
    ev = top.add_parser("eval", help="run evaluation scenarios")
    verbs = ev.add_subparsers(dest="verb", required=True)
    run = verbs.add_parser("run", help="run one arm")
    run.add_argument("--arm", choices=runner.ARMS, required=True)
    run.add_argument("--split", choices=["dev", "heldout", "all"], default="dev")
    run.add_argument(
        "--final",
        action="store_true",
        help="allow held-out scenarios for a model arm (final analysis only)",
    )
    run.add_argument("--provider", choices=["anthropic", "bedrock"])
    run.add_argument("--model-id")
    run.add_argument("--region")
    run.add_argument("--live", action="store_true", help="confirm billed model calls")


def main(args: argparse.Namespace) -> int:
    scenarios = select(load(), args.split)
    out = Path(os.environ.get("ENGFLOW_HOME", "var")).resolve() / "eval"
    if args.arm == "deterministic":
        results = runner.run_scenarios("deterministic", scenarios, out_dir=out)
    else:
        if args.split != "dev" and not args.final:
            print("Held-out scenarios are for the final, pre-registered run. Add --final.")
            return EXIT_USAGE
        if not (args.live and args.provider):
            print("Model arms call a paid model: give --provider and --live.")
            return EXIT_USAGE
        model_id = args.model_id or (
            DEFAULT_ANTHROPIC_MODEL if args.provider == "anthropic" else ""
        )
        if not model_id:
            print("Bedrock needs --model-id.")
            return EXIT_USAGE
        choice = ModelChoice(args.provider, model_id, args.region)
        results = runner.run_scenarios(
            args.arm,
            scenarios,
            out_dir=out,
            model_factory=lambda _: make_live_model(choice, live=True),
            mode="live_inference",
            provider=args.provider,
        )
    for r in results:
        mark = "PASS" if r.grade.state_success else "FAIL"
        why = "; ".join(r.grade.violations + r.grade.wrong_drafts)
        print(f"  {r.grade.scenario_id}  {mark}  outcome={r.grade.outcome:<8} {why}")
    print(json.dumps(runner.summarize(results), indent=2))
    return EXIT_OK
