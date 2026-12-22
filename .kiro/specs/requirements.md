# Requirements

Milestone 1 unless marked otherwise. Each line is checked by the named test file.

| ID | The system shall | Checked in |
|---|---|---|
| R1 | resolve a part by id or unique name, and ask when several match | `test_impact.py` |
| R2 | report assemblies and documents affected by a revision change, with the path to each | `test_impact.py` |
| R3 | say so when an impact report is incomplete because of access or limits | `test_impact.py` |
| R4 | check every record read or written against the actor's project roles | `test_access.py` |
| R5 | take identity only from a session token | `test_access.py`, `test_cli.py` |
| R6 | refuse cycles, frozen BOM edits, unusable children and stale versions | `test_changes.py` |
| R7 | release or supersede revisions only by applying an approved change | `test_changes.py` |
| R8 | refuse decisions by the requester, and second decisions | `test_changes.py`, `test_publication.py` |
| R9 | draft a publication without approving or publishing it | `test_publication.py` |
| R10 | publish only the exact plan that was approved, once | `test_publication.py`, `test_reliability.py` |
| R11 | survive competing writers and a killed process without partial results | `test_reliability.py` |
| R12 | record successes, refusals and failures without document text or reasons | `test_access.py` |
| R13 | treat document text as data | `test_untrusted_content.py` |
| R14 | expose narrow typed tools over stdio MCP with the same checks | `mcp/test_protocol.py` |
| R14a | take MCP identity from the server process, and refuse undeclared tool arguments | `mcp/test_protocol.py` |
| R14b | offer no MCP tool that submits, decides, applies, publishes or grants roles | `mcp/test_protocol.py` |
| R14c | return every MCP refusal in one structured shape with a category | `mcp/test_protocol.py` |
| R15 | run one bounded agent with turn, tool-call, token and time limits | `agent/test_agent.py` |
| R15a | keep the agent's identity fixed by the launcher, whatever the conversation says | `agent/test_agent.py` |
| R15b | label every run as test double or live inference, and call no paid model without `--live` | `agent/test_agent.py` |
| R16 | grade final database state across three comparison arms | `evaluation/test_grader.py` (model arms not yet run live) |

Out of scope: real PLM or CAD integration, production SSO, multi-agent designs, a web frontend,
and any real company's data.
