# Threat model

Scope: the local deterministic engine from milestone 1. It must be revisited when an MCP server
or a model is added.

## Trust boundaries

| Input | Treated as |
|---|---|
| CLI arguments, part names, free text | Untrusted. Checked for shape, always bound as SQL parameters. |
| Document text | Untrusted data. Returned with `content_trust: untrusted_data`, never interpreted. |
| `--as NAME` | Not an identity. It selects a saved token, and the token determines the user. |
| Session token | Proof of identity for up to 8 hours, re-checked in every operation. |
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
- **Model behaviour.** No model is connected. The injection tests show that document text cannot
  reach authority. They do not show how a model would react to it.
