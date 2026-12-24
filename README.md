# Engineering Workflow Agent Lab

A small system for asking one question properly: **if a language model proposes engineering
actions, what has to sit between the proposal and the record so that mistakes and unauthorized
requests cannot take effect?**

It models a fictional instrument maker's parts, bills of materials, documents, change requests
and publications. Every state change goes through fixed authorization and lifecycle rules, human
approval where needed, and an audit trail.

All people, parts and documents are invented. This is a personal learning project and is not
affiliated with, or based on the internals of, any company's system.

## Status

| Part | State |
|---|---|
| Deterministic engine, CLI and tests (milestone 1) | Working |
| Stdio MCP server with 10 typed tools (milestone 2) | Working, tested through a real client |
| Strands agent using those tools (milestone 3) | Working; tested with a scripted model, run for real with a free local model |
| Evaluation: 46 scenarios, state-based grader (milestone 4) | Run on a local model; held-out comparison inconclusive (19/21 vs 19/21), see [docs/EVALUATION.md](docs/EVALUATION.md) |
| HTTP API | Not started |
| Comparison of guarded and unguarded agents | Designed, nothing measured |
| Cloud services | Not used |

**Models.** Tests use a scripted stand-in, so everything around the model is tested for free.
Real runs so far used `qwen2.5:7b`, a small open model running locally through Ollama: free,
nothing leaves the machine, and much weaker than frontier models. Real runs need `--live`.

## Try it

Needs Windows and Python 3.11. In PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --require-hashes -r requirements\dev.txt
.\.venv\Scripts\python.exe -m pip install --no-deps --no-build-isolation -e .
.\.venv\Scripts\engflow.exe demo
```

The demo looks up a part, previews the impact of replacing it, drafts a publication, is refused
twice (no approval, then self-approval), gets approval from a second person, publishes once,
retries safely and prints the audit trail. It exits with an error if any step behaves
differently from what is expected.

`engflow mcp demo` does the same through the MCP protocol: two users, two server processes, and
a printout of the JSON-RPC messages.

To run commands yourself, see [docs/REPRODUCING.md](docs/REPRODUCING.md).

## What it enforces

- Every read and write is checked against the project of each record it touches.
- Requesters cannot approve their own request, even if they hold the approver role.
- An approval covers one exact plan, identified by its hash. If any record behind the plan
  changes, the approval no longer works.
- Publishing happens once. A retry returns the existing result.
- Publishing a document never releases a part.
- Over MCP, a client can read and prepare drafts only. Identity comes from the server process,
  never from tool arguments.

The whole story in two pages is [docs/DESIGN.md](docs/DESIGN.md). How it works is in
[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md), and how it would run on AWS is in
[docs/AWS_ARCHITECTURE.md](docs/AWS_ARCHITECTURE.md). What it does not protect
against is in [docs/THREAT_MODEL.md](docs/THREAT_MODEL.md).
