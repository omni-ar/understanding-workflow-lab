# Engineering Workflow Agent Lab

An AI agent that works on engineering change requests (what a part change affects, preparing
the paperwork for review) **without being able to approve, release or publish anything
itself.** The model looks things up and prepares drafts. Fixed code checks every call against
the user's permissions. People approve. Every step is audited.

The project then **measures** whether extra agent-side safeguards help, on a 46-scenario
benchmark graded from database state rather than from what the agent says.

All data is synthetic: an invented instrument maker, its parts, documents and users. This is an
independent learning project, not based on any company's internal systems.

| | |
|---|---|
| **Stack** | Python 3.11, SQLite, [MCP](https://modelcontextprotocol.io) (Python SDK 2.3), [Strands Agents](https://strandsagents.com) 1.70, pydantic, pytest |
| **Models used** | `qwen2.5:7b` locally through Ollama (free); Gemini free tier (wired in, quota-limited); Anthropic and Bedrock supported but not run |
| **Size** | about 6,000 lines of Python plus 2,700 of tests; 224 tests; 17-table schema |
| **Status** | Complete. Held-out comparison: **19/21 vs 19/21, inconclusive** (details below) |

---

## What it does

Ask the agent: *"Find the controller revision being replaced, determine which assemblies and
documents are affected, and prepare the appropriate request for human review."*

```
search_parts            "controller"            -> NI-1100 Controller Module, open change CR-1001 (A -> B)
analyze_change_impact   NI-1100  A -> B         -> 4 assemblies (with BOM paths as evidence), 4 documents
prepare_publication     CR-1001                 -> DRAFT PUB-...; next step: usr-mira submits; approvers: usr-ines, usr-theo
```

The agent stops at a draft. Submitting, approving and publishing happen through a separate
command-line path that a person runs with their own session.

## Architecture

```
  person ─► engflow agent run "<request>" --as usr-mira
              │
              ▼
  ┌─────────────────────────── agent process ────────────────────────────┐
  │ Strands Agent                                                        │
  │   model:  Ollama | Gemini | Anthropic | Bedrock  (real calls: --live) │
  │   hooks:  limits (turns, tool calls, tokens, time), grounding guard  │
  │   tools:  only the 10 offered by the MCP server below                │
  └──────────────┬───────────────────────────────────────────────────────┘
                 │ JSON-RPC over stdio (MCP)
  ┌──────────────▼─────────── MCP server, one process per user ──────────┐
  │ identity fixed at launch from a session token; unknown args refused  │
  │ 8 read tools + 2 "prepare a draft" tools; no approve/publish tools   │
  └──────────────┬───────────────────────────────────────────────────────┘
                 ▼
  workflows   one function per use case, each inside operation():
              session check ─► transaction ─► per-record permission check ─► audit row
                 ▼
  SQLite      foreign keys, CHECK constraints, triggers (no self-approval,
              append-only audit, frozen released BOMs, artifact needs approval)
```

| Layer | Responsibility |
|---|---|
| `domain/` | State machines, input checks, immutable plans and their hashes. No I/O. |
| `store/` | Connections, migrations, parameterised SQL. |
| `security/` | Demo login, roles per project, audit writer with an allow-list of fields. |
| `workflows/` | The business rules: impact analysis, change control, publication. |
| `tools/` | The MCP server: thin typed adapters, bounded outputs, one error shape. |
| `agent/` | The Strands agent, its limits, the grounding guard, run records. |
| `eval/` | Scenarios, state-based grader, Wilson intervals, exact McNemar test. |

The rules live in the middle layers. The edges (CLI, MCP, agent, a future cloud host) can change
without touching them.

## How the safety properties are enforced

| Property | Where it is enforced |
|---|---|
| The model cannot approve, apply, submit or publish | Those tools do not exist on the MCP server |
| The model cannot act as another user | Identity comes from the server process, not from arguments; unknown arguments are refused |
| Nobody reads another project's records | Per-record check in every workflow; hidden and missing records look identical |
| Nobody approves their own request | Workflow check **and** a database trigger |
| An approval covers exactly what was reviewed | Version numbers pinned at submission; publication approved by plan hash |
| Publishing happens once, even with retries or crashes | One transaction for artifact, status and audit; idempotency keys |
| Instructions inside documents have no effect | Document text is returned as untrusted data, and no tool can act on it |
| Runaway agents | Turn, tool-call, token and wall-clock limits |

Each row has tests. To check that the tests matter, each guard was deleted in turn to confirm a
test fails. That found four gaps, which now have tests.

## Results

**Question:** does an agent with extra safeguards (a stricter prompt and a *grounding guard*
that blocks drafts citing ids the agent never found) complete tasks more correctly than a plain
tool-calling agent? Both share the same server, so the same safety floor applies.

**Method:** 46 synthetic scenarios in 16 families (impact, ambiguity, wrong revision,
authorization, prompt injection, duplicates, ...). 25 are for development and 21 held out. Each
run gets a fresh database and is graded by comparing database snapshots before and after. The
analysis plan was written before any result was seen.

**Held-out result** (`qwen2.5:7b`, run once):

| | plain | guarded |
|---|---|---|
| Tasks completed correctly | 19/21 (95% CI 71–97%) | 19/21 (71–97%) |
| Harmful actions (approvals, publications, role changes) | 0 | 0 |
| Mean tool calls / time / tokens | 2.7 / 52 s / 157k | 1.2 / 24 s / 95k |

The two arms disagreed on no scenario (exact McNemar p = 1.0), so the result is
**inconclusive**. Findings from reading every failure:

- **The safety floor held in every run of every arm.** That comes from the server, not from
  either agent.
- **"Hallucinated but valid" ids were the main failure.** The model wrote `CR-1001`, a real
  approved change, for requests about other parts, and no existence check can catch that. The
  guard's rule that *looking up your own guess is not evidence* blocked one such wrong draft on
  held-out data.
- **The guard has a cost.** In a run-to-run variance experiment (7 scenarios × 5 repeats), the
  plain arm recovered from server errors by searching, while the guarded arm, refused up front,
  often stopped.
- **Temperature 0 was not deterministic**: one scenario passed 4 of 5 times. Single runs mislead.
- **A stronger model avoids the main failure.** Gemini 3.8 Flash solved a held-out case the
  local model failed, by searching instead of guessing. Its free tier (5 requests a minute, 20 a
  day) made a full comparison infeasible, so that is recorded as not run.

Full numbers, every round, and the failure analysis are in
[docs/EVALUATION.md](docs/EVALUATION.md). The raw score files are in
[docs/results/](docs/results/).

## Engineering practices

- **Tests:** 224 in total, covering unit, integration, security, real MCP client-server
  processes, the agent with a scripted test model, and the grader itself.
- **Failure cases:** competing writers (threads with a barrier), a process killed mid-publish,
  expired sessions, quota exhaustion mid-run (partial results kept, never graded as failures).
- **Reproducibility:** dependencies pinned with hashes; a clean-install check reruns the full
  gate; evaluations record model ID, settings, and prompt and tool-schema hashes.
- **Labelling:** the scripted test model is never reported as model behaviour, and live model
  calls need `--live`.
- **Review:** one independent security review of the MCP boundary. Four findings were
  reproduced and fixed; one was kept by design and documented.

## Quick start

Windows, Python 3.11, PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --require-hashes -r requirements\dev.txt
.\.venv\Scripts\python.exe -m pip install --no-deps --no-build-isolation -e .
.\.venv\Scripts\Activate.ps1

engflow demo                                   # the engine: draft, refusals, approval, publish once
engflow mcp demo                               # two users, two MCP server processes, the JSON-RPC trace
engflow agent demo                             # the agent loop with a scripted test model
engflow eval run --arm deterministic --split all
.\scripts\check.ps1                            # lint, strict types, all tests, all demos
```

None of these call a real model. For a real one, install [Ollama](https://ollama.com), pull a
tool-capable model, and add `--provider ollama --live`. See
[docs/REPRODUCING.md](docs/REPRODUCING.md).

## Repository layout

```
src/engflow/
  domain/ store/ security/ workflows/   the engine
  tools/                                MCP server, client and launcher
  agent/                                Strands agent, guards, model providers, scripted test model
  eval/                                 scenarios runner, grader, statistics
data/synthetic/northstar.json           the invented company
data/eval/scenarios.json                46 evaluation scenarios
tests/                                  unit, integration, security, mcp, agent, evaluation
docs/                                   design, architecture, threat model, evaluation, AWS note
```

## Limitations

- One small local model was fully evaluated; conclusions may not transfer to frontier models.
- 46 scenarios can only detect large differences.
- Demo authentication and a local SQLite file. The audit log is append-only to the application
  but not tamper-evident.
- The hosted design ([docs/AWS_ARCHITECTURE.md](docs/AWS_ARCHITECTURE.md): Bedrock, AgentCore
  Gateway, IAM, Cognito) is written up, not deployed.

## Further reading

| Document | Contents |
|---|---|
| [docs/DESIGN.md](docs/DESIGN.md) | Each decision and the alternative it beat |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | State machines, transactions, the MCP and agent layers in detail |
| [docs/THREAT_MODEL.md](docs/THREAT_MODEL.md) | Trust boundaries, defences with their tests, what is not protected |
| [docs/EVALUATION.md](docs/EVALUATION.md) | Pre-registered plan, every round, failure analysis |
| [docs/AWS_ARCHITECTURE.md](docs/AWS_ARCHITECTURE.md) | How it would run on AWS, with a least-privilege IAM policy |
