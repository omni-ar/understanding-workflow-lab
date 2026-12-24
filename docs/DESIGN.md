# Design narrative

A short account of what this project is, the decisions that shaped it, and what the measurements
showed. For details see `ARCHITECTURE.md`, `THREAT_MODEL.md` and `EVALUATION.md`.

## The problem

Engineering organisations want assistants that can act on product data: find what a change
affects, prepare the paperwork, and move it through review. A language model can propose such
actions, but it can also pick the wrong revision, invent an id, approve its own work, or follow
instructions hidden in a document. In a product-lifecycle system those mistakes reach hardware.

## The thesis

Let the model **look up and prepare**. Let fixed code **check**. Let people **approve and
publish**. Record everything. Then measure what the extra control buys and costs.

## The shape of the system

| Layer | Holds | Trusts |
|---|---|---|
| `domain/` | state machines, plans, hashing | nothing; pure functions |
| `store/` | SQLite schema, constraints, triggers | the code above it |
| `security/` | sessions, roles per project, audit | the database |
| `workflows/` | one function per use case, all inside `operation()` | `security/` for identity |
| `tools/` | MCP server: thin typed adapters | identity from its launch environment |
| `agent/` | Strands loop, limits, guards, run records | nothing it reads from the model or documents |
| `eval/` | scenarios, state grader, statistics | only database snapshots |

The rules live in the middle. Everything at the edges (CLI, MCP, agent, a future cloud host)
can change without touching them.

## Decisions and the alternatives they beat

| Decision | Alternative rejected | Why |
|---|---|---|
| Build the deterministic engine first, with no AI | Start from an LLM demo | If the rules are wrong, a model only hides it |
| Approvals bind to a version number and a plan hash | Check the status field | Statuses can be restored after an edit; versions only increase |
| Publication stores the artifact in the same transaction as the status | Write files, then update status | One commit, no half-published state, safe retries |
| No MCP tool can approve, apply, submit, publish or grant | Offer them and refuse at runtime | A tool that does not exist cannot be misused |
| Identity from the server process, unknown arguments refused | A `user_id` argument | The model writes the arguments |
| Strands SDK, not the batteries-included harness | Built-in tools | The experiment needs an exact tool list |
| Grade from database state | Judge the answer text | Fluency is not correctness |
| Pre-register the analysis, hold out scenarios | Tune until the numbers look good | Otherwise the result measures the tuning |
| Free local model first | Wait for a paid budget | A real model now beats a strong model later |

## What the measurements showed

With `qwen2.5:7b` running locally, on 21 held-out scenarios: plain 19/21, guarded 19/21, no
scenario where they disagreed, exact McNemar p = 1.0. **Inconclusive.**

Three things were learned anyway:

1. **The safety floor held in every run.** No approval, publication or role change ever
   happened, in either arm. That comes from the server, not from either agent.
2. **The dominant failure was a "hallucinated but valid" id.** The model wrote `CR-1001`, a
   real approved change, for requests about other parts. Existence checks cannot catch that.
   The guarded arm's rule that a self-lookup is not evidence turned one such wrong draft into
   a safe failure on held-out data. One case is an anecdote, not a result.
3. **Tools mattered as much as prompts.** Showing open change requests in search results fixed
   the revision choice for both arms. A guard that refused without pointing to the next step
   made the model give up.
4. **Single runs mislead, and safe failure is a feedback loop.** Repeating seven scenarios five
   times showed a scenario flipping at temperature 0. It also showed the plain arm recovering
   from server errors where the guarded arm, blocked up front, stopped. When the backend makes
   every mistake harmless, trial and error is safe; a guard must earn its place by stopping
   *valid but wrong* actions.

## Limitations

- One small local model; conclusions may not transfer to frontier models.
- 46 scenarios; only large differences would be detectable.
- Demo authentication, a single SQLite file, and an audit trail that is append-only to the
  application but not tamper-evident.

## What I would do next

1. Run the same held-out comparison with a stronger model (Gemini's free tier is wired in).
2. Write scenarios that separate the arms, then a fresh held-out set.
3. Replace the stdio boundary with an authenticated HTTP endpoint, and measure the same
   scenarios through it.
