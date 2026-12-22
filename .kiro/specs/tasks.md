# Tasks

A box is ticked only when the evidence has been run. Continue from the first unticked task.

## M1: deterministic slice (target 11-14 December) - done 11 December 2026

- [x] Schema, migrations, synthetic seed: 33 parts, 6 Atlas assemblies and 1 Boreal, 9 users
- [x] Demo login, project roles, audit trail
- [x] Impact analysis with limits and access flags
- [x] BOM edits and change control
- [x] Publication: draft, submit, decide, publish, verify
- [x] CLI and scripted demo
- [x] Tests, including concurrency, a killed process and injected text

Evidence: `.\scripts\check.ps1`

| Gate | State | Note |
|---|---|---|
| G0 static and reproducible | passed | format, lint, strict types, hashed lockfile, clean install |
| G1 domain | passed | |
| G2 security | passed for the engine | no model exists to test |
| G3 reliability | passed | threads and one killed process, on one machine |
| G4 interfaces | partial | CLI only; API and MCP not built |
| G5 applied science | not run | needs M3 |

## Before M2: learning

- [ ] Answer the three questions at the end of `understanding.md` without looking
- [ ] Exercise: let a requester withdraw a draft or submitted publication

## M2: MCP server (target 14-16 December) - done 14 December 2026

- [x] Read the current MCP Python SDK; pinned `mcp==2.3.0` with hashes (`requirements/runtime.*`)
- [x] Stdio server: 8 read tools, `prepare_change_request`, `prepare_publication`
- [x] Identity from the launcher; undeclared arguments refused; structured error categories
- [x] Workflow additions: part search, revision view, related documents, where-used,
      change status, and who acts next
- [x] Tests through a real client process: discovery, results, each error category, malformed
      calls, two users at once, tokens, startup failure, logout, internal failure
- [x] `engflow mcp tools | call --trace | demo`
- [ ] Deterministic intent parser or replay: moved to M3, where the agent needs it
- [x] One read-only Codex review of the MCP boundary (14 December). Five findings: four
      reproduced by failing tests and fixed; one (a publication's existence being visible to
      members of its own project) kept by design and recorded in `docs/THREAT_MODEL.md`

Evidence: `.\scripts\check.ps1` (now also runs `engflow mcp demo`).

| Gate | State | Note |
|---|---|---|
| G4 interfaces | passed for CLI and MCP | HTTP API not built |

## Before M3: learning

- [ ] Exercise: add a `get_document` MCP tool, with its negative tests (see `understanding.md`)
- [ ] Answer the three MCP questions in `understanding.md`

## Conference: 17-19 December, nothing scheduled

## M3: agent and evaluation harness (target 20-24 December)

- [x] Checked the current Strands docs; pinned `strands-agents[anthropic]==1.70.0` with hashes
- [x] Bounded agent: MCP tools only, turn/tool/token/time limits, run records (`src/engflow/agent/`)
- [x] Test double (`ScriptedModel`), clearly labelled; `engflow agent demo`
- [x] Plain and guarded arms; grounding guard
- [x] 14 scenarios (9 dev, 5 held-out, 10 families); state-based grader with its own tests
- [x] Deterministic arm run: 14/14, 0 violations (a check on the scenarios, not a model result)
- [ ] **Choose a model provider and budget (needs approval)**
- [ ] First real inference run of the flagship request, recorded as live_inference
- [ ] Run plain and guarded arms on `dev`

Evidence: `.\scripts\check.ps1` (204 tests, four demos, deterministic evaluation).

## M4: measurement (target 25-29 December)

- [ ] Fix scoring rules, then run held-out scenarios
- [ ] Failure analysis and one external security review

## M5: readiness (30 December - 3 January)

- [ ] Clean-machine reproduction, limitations, explanation practised unaided
- [ ] AWS architecture note from public sources
