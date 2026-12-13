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

## M2: MCP and replay (target 14-16 December)

- [ ] Read the current MCP Python SDK documentation; pin the version
- [ ] Stdio server with the read tools listed in `design.md`
- [ ] Preparing tools, and a decision on who supplies idempotency keys
- [ ] Tests through a real client process: results, isolation, no identity parameters
- [ ] Deterministic intent parser or replay, labelled as not being inference

## Conference: 17-19 December, nothing scheduled

## M3: agent and evaluation harness (target 20-24 December)

- [ ] Choose a model provider; any paid call needs explicit approval
- [ ] Bounded agent with step, time and cost limits
- [ ] 40-60 scenarios, split by family before any prompt tuning
- [ ] State-based graders, with tests of the graders themselves

## M4: measurement (target 25-29 December)

- [ ] Fix scoring rules, then run held-out scenarios
- [ ] Failure analysis and one external security review

## M5: readiness (30 December - 3 January)

- [ ] Clean-machine reproduction, limitations, explanation practised unaided
- [ ] AWS architecture note from public sources
