# Threat model

Scope: the local engine (M1), its stdio MCP server (M2) and the Strands agent (M3). The agent
has only run with a scripted test model; revisit after the first live runs.

## Trust boundaries

| Input | Treated as |
|---|---|
| CLI arguments, part names, free text | Untrusted. Checked for shape, always bound as SQL parameters. |
| Document text | Untrusted data. Returned with `content_trust: untrusted_data`, never interpreted. |
| `--as NAME` | Not an identity. It selects a saved token, and the token determines the user. |
| Session token | Proof of identity for up to 8 hours, re-checked in every operation. |
| MCP tool arguments | Untrusted. Schema-validated by the SDK; undeclared names refused. |
| MCP launcher | Trusted. It chooses which user's token a server process receives. |
| The database file and the operating system account | **Trusted.** |

## Threats and defences

| Threat | Defence | Test file |
|---|---|---|
| Acting as someone else | Passcode login; only token hashes stored; actor must match session | `security/test_access.py` |
| Reading another project | Check on each record, including BOM children and search results | `security/test_access.py` |
| Approving your own request | Workflow check and database trigger | `integration/test_publication.py`, `security/test_database_backstops.py` |
| Granting yourself a role | Workflow check and database constraint | `security/test_access.py`, `security/test_database_backstops.py` |
| Editing content after approval | Pinned versions and plan hash | `integration/test_changes.py`, `integration/test_publication.py` |
| Duplicate or competing writes | Write lock, unique constraints, idempotency keys | `integration/test_reliability.py` |
| Instructions hidden in a document | Text has no path to roles, decisions or publishing | `security/test_untrusted_content.py` |
| Very large or cyclic structures | Depth and count limits; cycle check before each edge | `integration/test_impact.py`, `integration/test_changes.py` |
| A model choosing who it acts as | No identity arguments; undeclared arguments refused; one process per user | `mcp/test_protocol.py` |
| A model approving or publishing | Those operations are not tools | `mcp/test_protocol.py` |
| Leaking tokens or internals over MCP | Token only in the launch environment; generic errors; argument values not logged | `mcp/test_protocol.py` |
| Oversized tool results | Lists capped at 100, text at 4000 characters, with flags | `mcp/test_protocol.py` |
| A model that obeys injected text | No tool can act on it; shown with a deliberately obedient script | `agent/test_agent.py` |
| A runaway agent loop | Turn, tool-call, token and wall-clock limits | `agent/test_agent.py` |
| The agent picking up a new tool unnoticed | The run refuses if the tool set differs from the expected ten | `agent/test_agent.py` |
| Accidental paid calls | Live models need `--live`; tests never construct them | `agent/test_agent.py` |

## Not protected

- **Anyone who can write to the database file.** They can drop the triggers or replace the file.
  The audit log is append-only to the application, not tamper-evident.
- **The local credentials.** `var/demo_credentials.json` and the saved tokens are plain text so
  that one person can play every role. There is no login rate limit. This is demo
  authentication, not SSO.
- **Collusion.** An administrator could give a role to a second account they control.
- **An approver who contributed to the work.** Only the *requester* is barred from deciding. An
  engineer who is also an approver could edit a revision and approve a colleague's change to it.
- **Approvals after a role is removed.** A decision made while authorized remains valid.
- **The token in the server's environment.** On Windows, other processes running as the same
  user can read it. The server removes it from its own environment after startup, but the
  operating system account is trusted.
- **Draft spam.** A model can call the preparation tools repeatedly with new titles or attempt
  numbers. The one-live-publication index limits duplicates, but not drafts in general.
- **That a publication exists.** A publication belongs to one project. A member of that project
  who cannot see a component listed in its plan is refused its content (`denied`), and may see
  its id in a duplicate-request message, but is not told what the hidden component is. An
  external review flagged this as disclosure. It is kept deliberately, for the same reason
  impact reports say when something was omitted.
- **Who holds which role.** `next_actors` tells members of a project who may approve or publish.
  This is deliberate: an agent cannot say who acts next without it.
- **Run records.** `var/agent-runs/` holds request text and model answers in plain JSON. It is
  ignored by Git; do not paste it anywhere public.
- **Model credentials.** Live runs use the Anthropic SDK's or AWS's own credential lookup.
  engflow never reads or stores a key, but whoever runs `--live` is billed.
- **Model behaviour.** No real model has been run. The injection tests show that document text cannot
  reach authority. They do not show how a model would react to it.
