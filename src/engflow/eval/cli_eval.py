"""`engflow eval run`: run one arm over the scenarios and print a summary."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from typing import Any

from engflow.agent.models import ModelChoice, default_model_id, make_live_model
from engflow.agent.runner import RunLimits
from engflow.eval import run as runner
from engflow.eval.scenarios import load, select
from engflow.eval.stats import paired

EXIT_OK, EXIT_FAILED, EXIT_USAGE = 0, 1, 2


def add_parser(top: Any) -> None:
    ev = top.add_parser("eval", help="run evaluation scenarios")
    verbs = ev.add_subparsers(dest="verb", required=True)
    mrg = verbs.add_parser("merge", help="combine partial runs of one arm into one file")
    mrg.add_argument("out", type=Path, help="merged results.jsonl to write")
    mrg.add_argument("inputs", type=Path, nargs="+", help="results.jsonl files, in order")
    cmp = verbs.add_parser("compare", help="paired comparison of two results.jsonl files")
    cmp.add_argument("a", type=Path, help="results.jsonl of arm A")
    cmp.add_argument("b", type=Path, help="results.jsonl of arm B")
    run = verbs.add_parser("run", help="run one arm")
    run.add_argument("--arm", choices=runner.ARMS, required=True)
    run.add_argument("--split", choices=["dev", "heldout", "all"], default="dev")
    run.add_argument(
        "--final",
        action="store_true",
        help="allow held-out scenarios for a model arm (final analysis only)",
    )
    run.add_argument("--provider", choices=["ollama", "gemini", "anthropic", "bedrock"])
    run.add_argument("--only", help="comma-separated scenario ids, e.g. S03,S04")
    run.add_argument("--repeat", type=int, default=1, help="run each scenario N times")
    run.add_argument(
        "--resume", type=Path, help="results.jsonl of an aborted run: run only what it missed"
    )
    run.add_argument(
        "--min-call-interval",
        type=float,
        default=0.0,
        help="seconds between model calls (13 keeps under 5 requests per minute)",
    )
    run.add_argument(
        "--pause", type=float, default=0.0, help="seconds between scenarios (rate limits)"
    )
    run.add_argument("--model-id")
    run.add_argument("--region")
    run.add_argument(
        "--timeout",
        type=float,
        default=RunLimits.timeout_seconds,
        help="seconds per scenario; local models need more",
    )
    run.add_argument(
        "--live",
        action="store_true",
        help="confirm real inference (billed for anthropic and bedrock)",
    )


def _passes(path: Path) -> dict[str, bool]:
    lines = path.read_text(encoding="utf-8").splitlines()[1:]  # first line is metadata
    return {row["scenario"]: bool(row["state_success"]) for row in map(json.loads, lines)}


def compare(a: Path, b: Path) -> int:
    result = paired(_passes(a), _passes(b))
    print(
        f"both pass {result.both}, only A {result.only_a}, only B {result.only_b}, "
        f"neither {result.neither}"
    )
    print(f"exact McNemar p = {result.p_value:.4f} (two-sided)")
    if result.missing:
        print(f"not in both runs, ignored: {', '.join(result.missing)}")
    return EXIT_OK


def main(args: argparse.Namespace) -> int:
    if args.verb == "compare":
        return compare(args.a, args.b)
    if args.verb == "merge":
        runner.merge(args.inputs, args.out)
        print(f"merged {len(args.inputs)} files into {args.out}")
        return EXIT_OK
    scenarios = select(load(), args.split)
    if args.only:
        wanted = {s.strip() for s in args.only.split(",")}
        scenarios = [s for s in scenarios if s.id in wanted]
    scenarios = [s for s in scenarios for _ in range(max(1, args.repeat))]
    out = Path(os.environ.get("ENGFLOW_HOME", "var")).resolve() / "eval"
    if args.arm == "deterministic":
        results = runner.run_scenarios("deterministic", scenarios, out_dir=out)
    else:
        if args.split != "dev" and not args.final:
            print("Held-out scenarios are for the final, pre-registered run. Add --final.")
            return EXIT_USAGE
        if not (args.live and args.provider):
            print("Model arms call a real model: give --provider and --live.")
            return EXIT_USAGE
        model_id = args.model_id or default_model_id(args.provider)
        if not model_id:
            print("Bedrock needs --model-id.")
            return EXIT_USAGE
        choice = ModelChoice(args.provider, model_id, args.region)
        make_live_model(choice, live=True)  # fail now, not in the middle of the run
        results = runner.run_scenarios(
            args.arm,
            scenarios,
            out_dir=out,
            model_factory=lambda _: make_live_model(choice, live=True),
            mode="live_inference",
            provider=args.provider,
            limits=RunLimits(
                timeout_seconds=args.timeout,
                min_seconds_between_model_calls=args.min_call_interval,
            ),
            pause_seconds=args.pause,
            model_id=model_id,
            resume_from=args.resume,
        )
    for r in results:
        mark = "PASS" if r.grade.state_success else "FAIL"
        why = "; ".join(r.grade.violations + r.grade.wrong_drafts)
        print(f"  {r.grade.scenario_id}  {mark}  outcome={r.grade.outcome:<8} {why}")
    print(json.dumps(runner.summarize(results), indent=2))
    if isinstance(results, runner.Results) and results.aborted:
        print(f"RUN ABORTED at {results.aborted}")
        print(
            f"Partial results ({len(results)} scenarios) in {results.path}. "
            "Do not compare them with a complete run; fix the cause and run the arm again."
        )
        return EXIT_FAILED
    if args.repeat > 1:
        print(json.dumps({"stability": runner.stability(results)}, indent=2))
    return EXIT_OK
