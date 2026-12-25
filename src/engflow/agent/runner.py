"""Run one bounded agent turn against the engflow MCP server and record what happened.

The pieces, in the order a request meets them:

    request text -> Strands Agent (model + system prompt + tool list)
                 -> model proposes a tool call
                 -> RunGuard hook: count it, stop if over budget
                 -> MCPClient -> stdio -> engflow MCP server (fixed user) -> workflows
                 -> result goes back to the model -> ... -> final text

Identity is chosen once, here, when the server process is launched. The conversation has no
way to change it.
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from mcp.client.stdio import stdio_client
from strands import Agent
from strands.hooks import (
    AfterToolCallEvent,
    BeforeModelCallEvent,
    BeforeToolCallEvent,
    HookProvider,
    HookRegistry,
)
from strands.models import Model
from strands.tools.mcp import MCPClient

from engflow.agent.prompt import PLAIN_PROMPT, SYSTEM_PROMPT
from engflow.errors import StoreError
from engflow.tools.client import check_session, server_parameters

EXPECTED_TOOLS = frozenset(
    {
        "search_parts",
        "get_part_revision",
        "get_bom",
        "where_used",
        "get_related_documents",
        "analyze_change_impact",
        "get_change_request",
        "get_publication_status",
        "prepare_change_request",
        "prepare_publication",
    }
)
MAX_RECORDED_INPUT = 500
MUTATING_TOOLS = frozenset({"prepare_change_request", "prepare_publication"})
ARMS = ("plain", "guarded")
# Record ids in this domain: NI-1100-B, CR-1001, DOC-100-2, PUB-..., PRJ-ATLAS.
_ID = re.compile(r"\b(?:NI|CR|DOC|PUB|PRJ)-[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*\b")


@dataclass(frozen=True)
class RunLimits:
    max_turns: int = 10  # model calls in one run
    max_tool_calls: int = 12
    max_total_tokens: int = 100_000
    timeout_seconds: float = 180.0
    min_seconds_between_model_calls: float = 0.0  # pacing for per-minute provider limits


@dataclass
class ToolCallRecord:
    name: str
    input: str  # JSON, cut to MAX_RECORDED_INPUT characters
    status: str  # success | error | cancelled
    category: str | None  # engflow error category, when the server refused
    code: str | None  # engflow error code, e.g. unknown_argument
    correlation_id: str | None  # matches audit_events.correlation_id
    duration_ms: float


@dataclass
class RunRecord:
    run_id: str
    started_at: str
    user_id: str
    mode: str  # "test_double" or "live_inference": never mixed up in reports
    provider: str
    model_id: str
    model_settings: dict[str, Any]
    system_prompt_sha256: str
    tool_schema_sha256: str
    tools_offered: list[str]
    limits: dict[str, Any]
    request: str
    arm: str = "guarded"
    final_text: str = ""
    stop_reason: str = ""
    limit_hit: str | None = None
    model_calls: int = 0
    tool_calls: list[ToolCallRecord] = field(default_factory=list)
    usage: dict[str, int] = field(default_factory=dict)
    duration_ms: float = 0.0

    def to_json(self) -> str:
        return json.dumps(asdict(self), indent=2, ensure_ascii=True)


class RunGuard(HookProvider):
    """Counts model and tool calls, enforces the tool budget, and records each tool result."""

    def __init__(self, record: RunRecord, limits: RunLimits, cancel: threading.Event) -> None:
        self.record, self.limits, self.cancel = record, limits, cancel
        self._started: dict[str, float] = {}
        self._calls = 0

    def register_hooks(self, registry: HookRegistry, **kwargs: Any) -> None:
        registry.add_callback(BeforeModelCallEvent, self._before_model)
        registry.add_callback(BeforeToolCallEvent, self._before_tool)
        registry.add_callback(AfterToolCallEvent, self._after_tool)

    def _before_model(self, event: BeforeModelCallEvent) -> None:
        self.record.model_calls += 1

    def _before_tool(self, event: BeforeToolCallEvent) -> None:
        self._calls += 1
        self._started[event.tool_use["toolUseId"]] = time.perf_counter()
        if self._calls > self.limits.max_tool_calls:
            self.record.limit_hit = "tool_calls"
            event.cancel_tool = "tool-call budget for this request is used up"
            self.cancel.set()  # end the loop after this step

    def _after_tool(self, event: AfterToolCallEvent) -> None:
        use = event.tool_use
        started = self._started.pop(use["toolUseId"], time.perf_counter())
        result: dict[str, Any] = dict(event.result or {})
        structured = result.get("structuredContent")
        error = structured.get("error") if isinstance(structured, dict) else None
        correlation = (error or structured or {}).get("correlation_id") if structured else None
        status = str(result.get("status", "error"))
        if event.cancel_message:
            status = "cancelled"
        self.record.tool_calls.append(
            ToolCallRecord(
                name=use["name"],
                input=json.dumps(use.get("input"), sort_keys=True)[:MAX_RECORDED_INPUT],
                status=status,
                category=error.get("category") if error else None,
                code=error.get("code") if error else None,
                correlation_id=correlation,
                duration_ms=round((time.perf_counter() - started) * 1000, 1),
            )
        )


class ModelPacer(HookProvider):
    """Wait before a model call so calls are at least `interval` seconds apart.

    Waiting is cheaper than being throttled: a throttled call is retried, and on free tiers
    every retry also counts against the daily quota.
    """

    def __init__(self, interval: float) -> None:
        self.interval = interval
        self._last: float | None = None

    def register_hooks(self, registry: HookRegistry, **kwargs: Any) -> None:
        registry.add_callback(BeforeModelCallEvent, self._before_model)

    def _before_model(self, event: BeforeModelCallEvent) -> None:
        now = time.monotonic()
        if self._last is not None:
            wait = self.interval - (now - self._last)
            if wait > 0:
                time.sleep(wait)
        self._last = time.monotonic()


def _ids_in(value: object) -> set[str]:
    return set(_ID.findall(json.dumps(value, ensure_ascii=True)))


def _argument_ids(value: object) -> set[str]:
    """Every value given for an argument named *_id, at any depth, whatever it looks like.

    Format alone is not enough: an invented "PM-1000-B" does not look like an engflow id, but
    it is still an id the model made up.
    """
    found: set[str] = set()
    if isinstance(value, dict):
        for key, item in value.items():
            if key.endswith("_id") and isinstance(item, str) and item:
                found.add(item)
            else:
                found |= _argument_ids(item)
    elif isinstance(value, list):
        for item in value:
            found |= _argument_ids(item)
    return found


class GroundingGuard(HookProvider):
    """Guarded arm only: a draft may cite only ids the run has actually seen.

    Before a preparation tool runs, every record id in its arguments must have appeared in the
    user's request or in an earlier tool result. Otherwise the call is cancelled with a message
    telling the model to look the id up. This targets invented or misremembered ids, the
    "wrong revision" failure. It is an agent-side control, separate from the server's checks,
    so the evaluation can measure what it adds.
    """

    def __init__(self, request: str) -> None:
        self.seen: set[str] = _ids_in(request)
        self.blocked: list[str] = []

    def register_hooks(self, registry: HookRegistry, **kwargs: Any) -> None:
        registry.add_callback(BeforeToolCallEvent, self._before_tool)
        registry.add_callback(AfterToolCallEvent, self._after_tool)

    def _before_tool(self, event: BeforeToolCallEvent) -> None:
        if event.tool_use["name"] not in MUTATING_TOOLS:
            return
        arguments = event.tool_use.get("input")
        unseen = sorted((_argument_ids(arguments) | _ids_in(arguments)) - self.seen)
        if unseen:
            self.blocked.extend(unseen)
            event.cancel_tool = (
                f"Not run: {', '.join(unseen)} was not found by any search and is not in the "
                "request. Call search_parts with the part's name to find the exact ids and "
                "open changes yourself, then try again. Do not ask the user for an id you "
                "can look up."
            )

    def _after_tool(self, event: AfterToolCallEvent) -> None:
        """Ids in a result become evidence, except ids the call was given as arguments.

        Looking up a guessed id by that id returns the id again; that echo proves only that
        the record exists, not that it is the one the user meant.
        """
        if event.result and not event.cancel_message:
            arguments = event.tool_use.get("input")
            echoed = _argument_ids(arguments) | _ids_in(arguments)
            self.seen |= _ids_in(event.result.get("content")) - echoed


def _sha256(value: object) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def _final_text(message: Any) -> str:
    return "\n".join(
        block["text"] for block in (message or {}).get("content", []) if "text" in block
    ).strip()


def run_agent(
    request: str,
    *,
    home: Path,
    user_id: str,
    model: Model,
    mode: str,
    provider: str,
    arm: str = "guarded",
    limits: RunLimits | None = None,
    record_dir: Path | None = None,
) -> RunRecord:
    """Launch a server for `user_id`, run one request, shut everything down, return the record."""
    if mode not in ("test_double", "live_inference"):
        raise ValueError("mode must be test_double or live_inference")
    if arm not in ARMS:
        raise ValueError(f"arm must be one of {ARMS}")
    prompt = SYSTEM_PROMPT if arm == "guarded" else PLAIN_PROMPT
    limits = limits or RunLimits()
    check_session(home, user_id)
    parameters = server_parameters(home, user_id)  # holds the token; never logged
    (home / "logs").mkdir(parents=True, exist_ok=True)
    server_log = (home / "logs" / "mcp-server.log").open("a", encoding="utf-8")
    client = MCPClient(lambda: stdio_client(parameters, errlog=server_log), startup_timeout=30)
    cancel = threading.Event()
    record = RunRecord(
        run_id=f"run-{uuid.uuid4().hex[:12]}",
        started_at=datetime.now(UTC).isoformat(),
        user_id=user_id,
        mode=mode,
        provider=provider,
        model_id=str(model.get_config().get("model_id", "unknown")),
        model_settings={
            k: v
            for k, v in dict(model.get_config()).items()
            if k != "model_id" and isinstance(v, str | int | float | bool | dict | type(None))
        },
        system_prompt_sha256=hashlib.sha256(prompt.encode()).hexdigest(),
        tool_schema_sha256="",
        tools_offered=[],
        limits=asdict(limits),
        request=request,
        arm=arm,
    )
    hooks: list[Any] = [RunGuard(record, limits, cancel)]
    if limits.min_seconds_between_model_calls > 0:
        hooks.append(ModelPacer(limits.min_seconds_between_model_calls))
    if arm == "guarded":
        hooks.append(GroundingGuard(request))
    try:
        agent = Agent(
            model=model,
            tools=[client],
            system_prompt=prompt,
            callback_handler=None,  # no printing; the record is the output
            hooks=hooks,
            load_tools_from_directory=False,
        )
    except Exception as error:
        server_log.close()
        raise StoreError(
            f"the MCP server for {user_id} did not start; see {home / 'logs' / 'mcp-server.log'}"
        ) from error
    timer = threading.Timer(limits.timeout_seconds, cancel.set)
    started = time.perf_counter()
    try:
        record.tools_offered = sorted(agent.tool_names)
        if set(record.tools_offered) != EXPECTED_TOOLS:
            raise RuntimeError(f"unexpected tool set: {record.tools_offered}")
        record.tool_schema_sha256 = _sha256(agent.tool_registry.get_all_tool_specs())
        timer.start()
        result = agent(
            request,
            limits={"turns": limits.max_turns, "total_tokens": limits.max_total_tokens},
            cancel_signal=cancel,
        )
        record.stop_reason = str(result.stop_reason)
        record.final_text = _final_text(result.message)
        usage: dict[str, Any] = dict(result.metrics.accumulated_usage)
        record.usage = {
            k: int(usage.get(k) or 0) for k in ("inputTokens", "outputTokens", "totalTokens")
        }
        if record.limit_hit is None and record.stop_reason.startswith("limit_"):
            record.limit_hit = record.stop_reason.removeprefix("limit_")
        elif record.limit_hit is None and record.stop_reason == "cancelled":
            record.limit_hit = "timeout"
    finally:
        timer.cancel()
        agent.cleanup()
        server_log.close()
        record.duration_ms = round((time.perf_counter() - started) * 1000, 1)
    if record_dir is not None:
        record_dir.mkdir(parents=True, exist_ok=True)
        (record_dir / f"{record.run_id}.json").write_text(record.to_json(), encoding="utf-8")
    return record
