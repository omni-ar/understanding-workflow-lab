# Architecture

## Path of a request

```
CLI  ->  session token -> Actor  ->  workflow function  ->  operation()  ->  SQLite
                                                              |
                         session check, transaction, authorization, rules, audit
```

`operation()` in `workflows/operation.py` wraps every use case. It re-checks the session, opens
the transaction, and records the outcome. A successful write and its audit event commit
together. A refusal rolls back first and is then recorded in a transaction of its own.

| Package | Responsibility |
|---|---|
| `domain` | State machines, input checks, immutable plans and hashing. No database access. |
| `store` | Connection, transactions, migrations and SQL. No authorization. |
| `security` | Demo login, role policy and audit writing. |
| `workflows` | One function per use case. This is the API that a future MCP server will call. |
| `cli.py`, `demo.py` | Argument parsing and JSON output. No rules. |

The engine has no third-party runtime dependency.

## State machines

```
part revision   in_work <-> in_review -> released -> superseded -> obsolete
change          draft -> submitted -> approved -> applied
                                   -> rejected
publication     draft -> submitted -> approved -> published
                                   -> rejected
                draft, submitted, approved -> stale
```

Engineers move revisions between `in_work` and `in_review`, and from `superseded` to `obsolete`.
Only applying an approved change can release or supersede a revision.

## Decisions

**An approval is bound to content, not to a status.** Submitting a change stores the version
number of each revision. Every edit increases that number. Without this, someone could pull an
approved revision back to `in_work`, edit it, return it to `in_review`, and apply the old
approval to new content. Publications use a stricter form of the same idea: the approver names
the hash of the plan they read, and that plan includes the hash of the exact output.

**Any change to the underlying records makes a publication stale.** This is deliberately
conservative. Applying the change between approval and publishing also invalidates the plan, even
though the output text might be acceptable. The cost is a new request; the benefit is that
nobody has to judge which differences matter.

**Released and published are separate.** Releasing says a part revision may be built.
Publishing produces a document snapshot. An approved change is enough to publish, and
publishing never moves a part.

**Writers lock first.** Writes use `BEGIN IMMEDIATE`, so whatever a workflow reads stays true
until it commits. Version numbers solve a different problem: the minutes between a person
reading a record and acting on it, when no lock is held.

**WAL is enabled for one tested reason.** With SQLite's default journal, an open read blocks a
writer's commit. `test_why_wal_an_open_read_does_not_block_a_commit` shows both behaviours.

**Hidden and missing records give the same answer.** An outsider sees `not_found` in both cases,
while the audit log records which it was. The exception is impact analysis, which says that
*something* was omitted. An incomplete impact report that looks complete would be worse than
disclosing that a hidden record exists.

**The schema repeats the critical rules.** Triggers and constraints block self-decisions,
artifacts without a matching approval, edits to frozen bills of materials, and changes to audit
rows. They are a second line of defence against bugs in the workflow code.

## Publishing and failure

The artifact is stored in the database, so the artifact, status and audit event share one
transaction. If the process dies, all three exist or none do. This is at-least-once calling with
an idempotent effect. It is not exactly-once delivery: writing to an external system would need
an outbox or a similar mechanism, which does not exist here.

## MCP adapter (milestone 2)

```
 trusted launcher process                        server process, one per user
 (engflow CLI today, the agent host in M3)       python -m engflow.tools.server
 ----------------------------------------        -------------------------------------------
 reads var/sessions/<user>.token
 starts the server with the token  --- env --->  pops ENGFLOW_SESSION_TOKEN, authenticates once,
                                                 keeps only the Actor (user id + session id)
 MCP Client  <==== JSON-RPC on stdin/stdout ===> MCPServer
                                                   -> RejectUnknownArguments middleware
                                                   -> SDK validates arguments against the schema
                                                   -> tool wrapper: new connection, Context
                                                   -> workflows (operation(): session re-check,
                                                      per-record authorization, audit)
```

**The process is the identity boundary.** A server process acts for exactly one user, fixed at
startup. No tool has a user, role, project or token parameter, and undeclared arguments are
refused, so nothing a model writes can change who is acting. Two users means two processes.

**The protocol carries no session.** The SDK speaks protocol version 2026-07-28, where the
client starts with `server/discover` and every request carries its own `_meta`. Over stdio that
is fine, because the pipe belongs to one process. A hosted HTTP server would have to
authenticate every request instead.

**What the tools are.** Eight read tools and two preparation tools, defined in
`tools/server.py`. Inputs are typed with patterns and length limits, outputs are pydantic models
with bounded lists and text, and each result carries a `correlation_id` that matches the audit
trail. Submitting, deciding, applying, publishing and granting roles are not tools. They exist
only on the CLI, which a person runs with their own session.

**One error shape.** Every refusal comes back as `is_error: true` with
`{"error": {category, code, message, retryable, candidates, failures, correlation_id}}`. The
category tells a client whether to ask the user (`ambiguous`), give up (`denied`, `not_found`),
or explain a blocker (`not_ready`, `stale`, `conflict`). Unexpected exceptions return only a
correlation id. The detail goes to the server log on stderr and to the audit trail.

**Idempotency without trusting the model.** The preparation tools derive their idempotency key
from the tool name and arguments. A model that repeats a call gets the same draft back. To
draft again after a rejection it must say so explicitly, with `attempt=2`.

**Why a connection per call.** The SDK runs synchronous tools in worker threads, and a SQLite
connection must not be shared across threads.

**How this would change when hosted.** Stdio only works on one machine. A shared deployment would
use Streamable HTTP, an OAuth access token on every request, and a server that checks the token
and maps it to a user before any tool runs. The `token_verifier` parameter of `MCPServer` is the
hook for that. The rule stays the same: identity comes from the transport, not from arguments.
This has not been built or tested here.
