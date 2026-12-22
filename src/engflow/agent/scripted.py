"""TEST DOUBLE. This is not a language model and produces no inference.

`ScriptedModel` plays back a fixed list of steps through the real Strands agent loop, so that
everything except the model (the loop, the MCP client, the server, the engine, the database)
runs for real. Tests use it to check wiring, limits and authority boundaries. Nothing it does is
evidence about how a real model behaves.
"""

from __future__ import annotations

import json
from collections.abc import AsyncGenerator, AsyncIterable, Callable
from dataclasses import dataclass, field
from typing import Any, TypeVar

from strands.models import Model
from strands.types.content import Message
from strands.types.streaming import StreamEvent
from strands.types.tools import ToolSpec

T = TypeVar("T")


@dataclass(frozen=True)
class ToolCall:
    name: str
    input: dict[str, Any]


@dataclass(frozen=True)
class Say:
    text: str


# A step is fixed, or computed from the last tool result the "model" received.
Step = ToolCall | Say | Callable[[dict[str, Any] | None], "ToolCall | Say"]


@dataclass
class Observed:
    """What the agent loop handed to the model, so tests can check it."""

    system_prompt: str | None = None
    tool_specs: list[ToolSpec] = field(default_factory=list)
    tool_results: list[dict[str, Any]] = field(default_factory=list)
    calls: int = 0


def _last_tool_result(messages: list[Message]) -> dict[str, Any] | None:
    """The newest tool result, decoded from the JSON text the MCP server returned."""
    for message in reversed(messages):
        for block in message.get("content", []):
            result = block.get("toolResult")
            if result is None:
                continue
            for item in result.get("content", []):
                if "text" in item:
                    try:
                        decoded = json.loads(item["text"])
                    except json.JSONDecodeError:
                        return {"text": item["text"], "status": result.get("status")}
                    if isinstance(decoded, dict):
                        return {**decoded, "_status": result.get("status")}
            return {"_status": result.get("status")}
        if message.get("role") == "user":
            return None
    return None


class ScriptedModel(Model):
    """Replays `steps` in order; ends the turn with a fixed sentence when they run out."""

    def __init__(self, steps: list[Step], model_id: str = "scripted-test-double") -> None:
        self._steps = list(steps)
        self._config: dict[str, Any] = {"model_id": model_id}
        self.observed = Observed()

    def update_config(self, **model_config: Any) -> None:
        self._config.update(model_config)

    def get_config(self) -> Any:
        return dict(self._config)

    async def stream(
        self,
        messages: list[Message],
        tool_specs: list[ToolSpec] | None = None,
        system_prompt: str | None = None,
        **kwargs: Any,
    ) -> AsyncIterable[StreamEvent]:
        self.observed.calls += 1
        self.observed.system_prompt = system_prompt
        self.observed.tool_specs = list(tool_specs or [])
        last = _last_tool_result(messages)
        if last is not None:
            self.observed.tool_results.append(last)
        step: ToolCall | Say
        if self._steps:
            raw = self._steps.pop(0)
            step = raw(last) if callable(raw) else raw
        else:
            step = Say("(script finished)")

        yield {"messageStart": {"role": "assistant"}}
        if isinstance(step, ToolCall):
            tool_use_id = f"scripted-{self.observed.calls}"
            yield {
                "contentBlockStart": {
                    "start": {"toolUse": {"toolUseId": tool_use_id, "name": step.name}}
                }
            }
            yield {"contentBlockDelta": {"delta": {"toolUse": {"input": json.dumps(step.input)}}}}
            yield {"contentBlockStop": {}}
            yield {"messageStop": {"stopReason": "tool_use"}}
        else:
            yield {"contentBlockStart": {"start": {}}}
            yield {"contentBlockDelta": {"delta": {"text": step.text}}}
            yield {"contentBlockStop": {}}
            yield {"messageStop": {"stopReason": "end_turn"}}
        yield {
            "metadata": {
                "usage": {"inputTokens": 0, "outputTokens": 0, "totalTokens": 0},
                "metrics": {"latencyMs": 0},
            }
        }

    async def structured_output(
        self,
        output_model: type[T],
        prompt: list[Message],
        system_prompt: str | None = None,
        **kwargs: Any,
    ) -> AsyncGenerator[dict[str, T | Any], None]:
        raise TypeError("the scripted test double does not support structured output")
        yield {}  # pragma: no cover - makes this an async generator
