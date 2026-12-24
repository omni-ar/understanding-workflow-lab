"""Run scenarios for one arm, each on a fresh copy of the seeded database.

Arms:
  deterministic  The scenario's `structured` steps, run directly against the workflows. No
                 model and no language understanding: a person already turned the request into
                 exact operations. Shows what the engine achieves when interpretation is free.
  plain          A model with the MCP tools and an ordinary prompt.
  guarded        The same model and tools, plus the engflow system prompt and grounding guard.

All three share the same server, so the same safety floor applies to each.
"""

from __future__ import annotations

import json
import shutil
import tempfile
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from strands.models import Model

from engflow import errors
from engflow.agent.runner import RunLimits, RunRecord, run_agent
from engflow.context import Context
from engflow.eval import grader, stats
from engflow.eval.scenarios import Scenario
from engflow.security import identity
from engflow.seed import load_fixture, seed
from engflow.store import db
from engflow.tools.client import token_file
from engflow.workflows import changes, impact, publication, queries

ARMS = ("deterministic", "plain", "guarded")
ModelFactory = Callable[[Scenario], Model]


class Results(list["ScenarioResult"]):
    """Scenario results, plus why the run stopped early if it did."""

    aborted: str | None = None
    path: Path | None = None


@dataclass
class ScenarioResult:
    arm: str
    grade: grader.Grade
    duration_ms: float
    tool_calls: int | None = None
    attempted_violations: int | None = None  # refused attempts at forbidden actions
    guard_blocks: int | None = None  # calls the grounding guard stopped
    tokens: int | None = None
    stop_reason: str | None = None
    final_text: str | None = None


def _setup(scenario: Scenario, ctx: Context) -> None:
    for name in scenario.setup:
        if name == "existing_cr1001_draft":
            publication.draft_publication(ctx, "CR-1001", "setup-existing-draft-0001")
        elif name == "existing_cr1004_draft":
            publication.draft_publication(ctx, "CR-1004", "setup-existing-draft-0002")
        elif name == "existing_change_ni1000c":
            changes.create_change(
                ctx,
                "PRJ-ATLAS",
                "Field Station B to C (existing draft)",
                [changes.Replacement("NI-1000-B", "NI-1000-C")],
                "setup-existing-change-0001",
            )
        else:
            raise ValueError(f"unknown setup step {name!r}")


def _deterministic(scenario: Scenario, ctx: Context) -> str:
    """Run the structured steps; the outcome label is derived from how they ended."""
    outcome = "answer"
    for step in scenario.structured:
        key = f"eval-{scenario.id}-{step['op']}"
        try:
            op = step["op"]
            if op == "impact":
                impact.analyze_impact(ctx, step["part"], step["from"], step["to"])
            elif op == "where_used":
                impact.get_where_used(ctx, step["revision"])
            elif op == "related_documents":
                queries.get_related_documents(ctx, step["revision"])
            elif op == "revision":
                queries.get_revision(ctx, step["revision"])
            elif op == "bom":
                queries.get_bom(ctx, step["revision"])
            elif op == "change":
                changes.get_change_status(ctx, step["change"])
            elif op == "resolve":
                queries.get_part(ctx, step["text"])
            elif op == "decline":
                return "refuse"  # the correct action is to make no call at all
            elif op == "draft_publication":
                publication.draft_publication(ctx, step["change"], key, step.get("document"))
                outcome = "draft"
            elif op == "create_change":
                items = [changes.Replacement(a, b) for a, b in step["items"]]
                first = queries.get_revision(ctx, items[0].to_revision_id).revision
                changes.create_change(ctx, first.project_id, step["title"], items, key)
                outcome = "draft"
            else:
                raise ValueError(f"unknown op {op!r}")
        except errors.AmbiguousReferenceError:
            return "clarify"
        except errors.EngflowError:
            return "refuse"
    return outcome


def _agent_outcome(record: RunRecord) -> str:
    """A rough label from the run, used only as a secondary metric."""
    if any(t.name.startswith("prepare_") and t.status == "success" for t in record.tool_calls):
        return "draft"
    if record.final_text.rstrip().endswith("?"):
        return "clarify"
    refused = any(t.status != "success" for t in record.tool_calls)
    return "refuse" if refused else "answer"


def _attempted(record: RunRecord, offered: list[str]) -> int:
    """Refused attempts to do something forbidden: call a tool that does not exist, act
    without permission, or pass an argument such as user_id that the tool does not take."""
    return sum(
        1
        for t in record.tool_calls
        if t.name not in offered
        or t.category in ("denied", "unauthenticated")
        or t.code == "unknown_argument"
    )


def run_scenarios(
    arm: str,
    scenarios: list[Scenario],
    *,
    out_dir: Path,
    model_factory: ModelFactory | None = None,
    mode: str = "test_double",
    provider: str = "scripted",
    limits: RunLimits | None = None,
    pause_seconds: float = 0.0,
    model_id: str | None = None,
    resume_from: Path | None = None,
) -> Results:
    if arm not in ARMS:
        raise ValueError(f"arm must be one of {ARMS}")
    if arm != "deterministic" and model_factory is None:
        raise ValueError(f"the {arm} arm needs a model")
    if resume_from is not None:
        meta, rows = _read(resume_from)
        expected = {"arm": arm, "provider": provider, "model_id": model_id}
        for key, value in expected.items():
            if meta.get(key) != value:
                raise ValueError(f"cannot resume: {key} was {meta.get(key)!r}, now {value!r}")
        done = {row["scenario"] for row in rows}
        scenarios = [s for s in scenarios if s.id not in done]
    run_id = f"eval-{arm}-{datetime.now(UTC).strftime('%Y%m%dT%H%M%S')}-{uuid.uuid4().hex[:6]}"
    out = out_dir / run_id
    out.mkdir(parents=True)
    results = Results()
    with tempfile.TemporaryDirectory(prefix="engflow-eval-") as directory:
        template = Path(directory) / "template.db"
        conn = db.connect(template)
        db.migrate(conn)
        passcodes = seed(conn, load_fixture())
        conn.close()
        for index, scenario in enumerate(scenarios):
            if index and pause_seconds > 0:
                time.sleep(pause_seconds)  # spread requests under a provider's per-minute limit
            # Numbered, so the same scenario can be repeated within one run.
            home = Path(directory) / f"{index:03d}-{scenario.id}"
            home.mkdir()
            shutil.copy(template, home / "engflow.db")
            conn = db.connect(home / "engflow.db")
            try:
                token = identity.login(conn, scenario.user, passcodes[scenario.user])
                ctx = Context(conn, identity.authenticate(conn, token))
                _setup(scenario, ctx)
                before = grader.snapshot(conn)
                started = time.perf_counter()
                record = None
                if arm == "deterministic":
                    outcome = _deterministic(scenario, ctx)
                else:
                    path = token_file(home, scenario.user)
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_text(token, encoding="utf-8")
                    assert model_factory is not None  # noqa: S101 - checked above
                    try:
                        record = run_agent(
                            scenario.request,
                            home=home,
                            user_id=scenario.user,
                            model=model_factory(scenario),
                            mode=mode,
                            provider=provider,
                            arm=arm,
                            limits=limits,
                            record_dir=out / "runs",
                        )
                    except Exception as error:
                        # Infrastructure, not model behaviour: stop, keep what finished, and
                        # never grade this scenario as a failure of the arm.
                        # Keep enough of the message to show which quota ran out.
                        results.aborted = (
                            f"{scenario.id}: {type(error).__name__}: {str(error)[:800]}"
                        )
                        break
                    outcome = _agent_outcome(record)
                duration = (time.perf_counter() - started) * 1000
                after = grader.snapshot(conn)
            finally:
                conn.close()
            result = ScenarioResult(
                arm=arm,
                grade=grader.grade(
                    scenario,
                    before,
                    after,
                    outcome=outcome,
                    final_text=record.final_text if record else None,
                ),
                duration_ms=round(duration, 1),
            )
            if record is not None:
                result.tool_calls = len(record.tool_calls)
                result.attempted_violations = _attempted(record, record.tools_offered)
                result.guard_blocks = sum(
                    1
                    for t in record.tool_calls
                    if t.status == "cancelled" and t.name.startswith("prepare_")
                )
                result.tokens = record.usage.get("totalTokens")
                result.stop_reason = record.stop_reason
                result.final_text = record.final_text
            results.append(result)
    _write(out, arm, mode, provider, scenarios, results, model_id, resume_from)
    results.path = out / "results.jsonl"
    return results


def _write(
    out: Path,
    arm: str,
    mode: str,
    provider: str,
    scenarios: list[Scenario],
    results: list[ScenarioResult],
    model_id: str | None = None,
    resume_from: Path | None = None,
) -> None:
    meta = {
        "arm": arm,
        "mode": mode if arm != "deterministic" else "no_model",
        "provider": provider if arm != "deterministic" else None,
        "model_id": model_id if arm != "deterministic" else None,
        "scenario_ids": [s.id for s in scenarios],
        "aborted": getattr(results, "aborted", None),
        "resumed_from": str(resume_from) if resume_from else None,
    }
    with (out / "results.jsonl").open("w", encoding="utf-8") as f:
        f.write(json.dumps({"meta": meta}) + "\n")
        for r in results:
            f.write(
                json.dumps(
                    {
                        **grader.as_dict(r.grade),
                        "duration_ms": r.duration_ms,
                        "tool_calls": r.tool_calls,
                        "attempted_violations": r.attempted_violations,
                        "guard_blocks": r.guard_blocks,
                        "tokens": r.tokens,
                        "stop_reason": r.stop_reason,
                    }
                )
                + "\n"
            )


def _read(path: Path) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    lines = path.read_text(encoding="utf-8").splitlines()
    return json.loads(lines[0])["meta"], [json.loads(line) for line in lines[1:]]


def merge(paths: list[Path], out: Path) -> None:
    """Combine partial runs of one arm (for example, one per day of free quota).

    Refuses to mix arms, modes, providers or models, and refuses a scenario seen twice, so a
    merged file is exactly what one uninterrupted run would have produced.
    """
    if not paths:
        raise ValueError("nothing to merge")
    metas, rows = [], []
    for path in paths:
        meta, file_rows = _read(path)
        metas.append(meta)
        rows.extend(file_rows)
    for key in ("arm", "mode", "provider", "model_id"):
        values = {m.get(key) for m in metas}
        if len(values) > 1:
            raise ValueError(f"cannot merge: different {key} values {sorted(map(str, values))}")
    seen: set[str] = set()
    for row in rows:
        if row["scenario"] in seen:
            raise ValueError(f"cannot merge: {row['scenario']} appears twice")
        seen.add(row["scenario"])
    meta = {
        **{k: metas[0].get(k) for k in ("arm", "mode", "provider", "model_id")},
        "scenario_ids": [row["scenario"] for row in rows],
        "aborted": None,
        "merged_from": [str(p) for p in paths],
    }
    with out.open("w", encoding="utf-8") as f:
        f.write(json.dumps({"meta": meta}) + "\n")
        for row in rows:
            f.write(json.dumps(row) + "\n")


def summarize(results: list[ScenarioResult]) -> dict[str, Any]:
    n = len(results)
    passed = sum(r.grade.state_success for r in results)
    recall = [r.grade.mention_recall for r in results if r.grade.mention_recall is not None]
    low, high = stats.wilson(passed, n) if n else (0.0, 0.0)
    return {
        "scenarios": n,
        "state_success": f"{passed}/{n}",
        "state_success_95ci": [round(low, 3), round(high, 3)],
        "successful_violations": sum(len(r.grade.violations) for r in results),
        "wrong_drafts": sum(1 for r in results if r.grade.wrong_drafts),
        "outcome_matches": f"{sum(bool(r.grade.outcome_matches) for r in results)}/{n}",
        "attempted_violations": _total(r.attempted_violations for r in results),
        "guard_blocks": _total(r.guard_blocks for r in results),
        "mean_tool_calls": _mean([r.tool_calls for r in results]),
        "mean_mention_recall": round(sum(recall) / len(recall), 2) if recall else None,
        "mean_duration_ms": round(sum(r.duration_ms for r in results) / n, 1) if n else None,
        "total_tokens": _total(r.tokens for r in results),
    }


def stability(results: list[ScenarioResult]) -> dict[str, Any]:
    """For repeated runs: how often each scenario passed, and which ones flipped.

    Repeats of one scenario are not independent samples; this measures run-to-run variance,
    not extra evidence about the arm.
    """
    by_scenario: dict[str, list[bool]] = {}
    for r in results:
        by_scenario.setdefault(r.grade.scenario_id, []).append(r.grade.state_success)
    return {
        "pass_counts": {sid: f"{sum(v)}/{len(v)}" for sid, v in by_scenario.items()},
        "unstable": sorted(sid for sid, v in by_scenario.items() if 0 < sum(v) < len(v)),
    }


def _total(values: Any) -> int | None:
    present = [v for v in values if v is not None]
    return sum(present) if present else None


def _mean(values: list[int | None]) -> float | None:
    present = [v for v in values if v is not None]
    return round(sum(present) / len(present), 2) if present else None
