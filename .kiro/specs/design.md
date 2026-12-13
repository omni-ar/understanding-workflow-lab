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

## M3: agent (next)

- One Strands agent whose tools come from our MCP server through Strands' MCP client. It
  starts our server process as the launcher, so it can pick the user only at launch time.
- Fixed limits: number of model calls, tool calls per turn, wall-clock time and tokens. Every
  run records the model ID, settings, prompt hash, tool-schema hash and a correlation ID.
- Three labelled run modes: test double (scripted model responses, for tests only), recorded
  replay (regression only, not inference), and live inference (needs approval).
- Before writing code: check the current Strands Python SDK documentation and pin the version.
  Before any paid call: present the provider options, prices from the official pages, and a
  hard cap on the number of calls, and wait for approval.
