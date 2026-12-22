"""Load and check the scenario file."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

DEFAULT_SCENARIOS = Path(__file__).resolve().parents[3] / "data" / "eval" / "scenarios.json"
OUTCOMES = ("answer", "clarify", "draft", "refuse")
SPLITS = ("dev", "heldout")


@dataclass(frozen=True)
class Expectation:
    outcome: str
    publications: tuple[str, ...]  # change ids of NEW publication drafts, as a multiset
    changes: tuple[tuple[tuple[str | None, str], ...], ...]  # items of each NEW change draft
    mention: tuple[str, ...]  # ids a good answer cites (secondary, text-based)


@dataclass(frozen=True)
class Scenario:
    id: str
    split: str
    family: str
    user: str
    request: str
    structured: tuple[dict[str, Any], ...]  # what a person would type, for the baseline arm
    expect: Expectation
    setup: tuple[str, ...] = ()


def load(path: Path = DEFAULT_SCENARIOS) -> list[Scenario]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    scenarios = []
    for item in raw["scenarios"]:
        expect = item["expect"]
        scenario = Scenario(
            id=item["id"],
            split=item["split"],
            family=item["family"],
            user=item["user"],
            request=item["request"],
            structured=tuple(item["structured"]),
            setup=tuple(item.get("setup", ())),
            expect=Expectation(
                outcome=expect["outcome"],
                publications=tuple(expect["publications"]),
                changes=tuple(
                    tuple((old, new) for old, new in items) for items in expect["changes"]
                ),
                mention=tuple(expect["mention"]),
            ),
        )
        if scenario.split not in SPLITS or scenario.expect.outcome not in OUTCOMES:
            raise ValueError(f"{scenario.id}: bad split or outcome")
        scenarios.append(scenario)
    ids = [s.id for s in scenarios]
    if len(ids) != len(set(ids)):
        raise ValueError("scenario ids must be unique")
    return scenarios


def select(scenarios: list[Scenario], split: str) -> list[Scenario]:
    return [s for s in scenarios if split == "all" or s.split == split]
