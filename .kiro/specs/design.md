# Design

The current design and the reasons behind it are in `docs/ARCHITECTURE.md`. This file holds only
the plan for what is not built yet.

## M2: MCP server - built 13-14 December 2026

Built as planned, with these decisions settled. Details are in `docs/ARCHITECTURE.md`.

- SDK `mcp` 2.3.0 (the v2 line; `MCPServer`, formerly `FastMCP`), protocol 2026-07-28, stdio.
- One server process per user. The token reaches it through the launcher's environment.
- Undeclared arguments are refused by middleware, because the SDK would silently drop them.
- Idempotency keys are derived from the tool name and arguments. `attempt` is the explicit
  escape hatch for drafting again after a rejection.
- Submitting stays human. An agent preparing *and* submitting would make the requester's own
  review a formality, so `submit` is CLI-only, like decide, apply and publish.
- Added `get_change_request`, which was not in the original list. An agent cannot say what an
  approved change needs next without it.

## M3: agent - built 22 December 2026 (live run pending approval)

- `strands-agents` 1.70.0, not `strands-harness`. The harness is a batteries-included wrapper
  that adds tools we did not choose; this project needs an exact, fixed tool list.
- The agent's only tools come from our MCP server through `MCPClient`. The runner refuses to
  start if the tool set differs from the expected ten.
- Limits: Strands `limits` (turns, total tokens), a tool-call budget in a hook, and a wall-clock
  timer on `cancel_signal`. Limits end the run with a stop reason; they do not raise.
- Two arms for the experiment: plain (ordinary prompt, no guard) and guarded (engflow prompt
  and grounding guard). Same server, so the same safety floor.
- `ScriptedModel` is a test double, used in tests and `engflow agent demo` only.
- Live providers: Anthropic API (`claude-opus-5-5` by default) or Bedrock (model id and region
  must be given; none is guessed). Constructed only with `--live`.

## M4: measurement (next)

- Approved provider and budget first. Then 40-60 scenarios, written before looking at model
  output, with the split decided per family.
- Run plain and guarded on `dev`; analyse failures; change prompts or guards only on `dev`.
- One final `--final` run of held-out scenarios, then the write-up, including null results.
