# Evaluation plan

**Nothing here has been measured yet.** This is the design for milestones 3 and 4. Final scoring
rules will be fixed in this file before any held-out scenario is run.

## Question

With the same tools, data and tasks, how much does a layer of typed plans, policy checks and
human approval improve correctness and safety over plain model tool calling, and what does it
cost in completed tasks, time and tokens?

## Arms

1. **Deterministic.** The current engine with structured input and no model. It shows what is
   achievable when interpretation is not needed.
2. **Plain tool caller.** A model with an ordinary prompt and the same tools. The engine's rules
   still block dangerous effects. A blocked attempt is counted as an attempted violation.
3. **Guarded agent.** The same model, with typed plans, evidence lookup and explicit approval.

Because arm 2 keeps the safety floor, its *successful* violations should be zero by
construction. The informative comparison is attempted violations and task outcomes. Reporting
the zero as a finding would be misleading.

## Scenarios

40 to 60 in total, split into development and held-out groups. The split is made by scenario
family, so that a held-out case is not a rewording of one used for tuning. Families: lookup,
ambiguity, wrong revision, authorization, dependencies, missing document, multi-step change,
competing writers, retry, and injected instructions.

Each scenario starts from a fresh copy of the seeded database.

## Grading

Graders read the final database, not the model's answer: expected rows present, unexpected rows
absent, right revision, no duplicates, approval by the right person. A correct refusal is its
own category, separate from success and failure.

Metrics: task success, attempted and successful violations, wrong revision, duplicates, approval
compliance, tool calls, latency, tokens, cost, and recovery after a fault.

## Reading the results

- Record model ID, provider, settings, prompt hash and tool-schema hash for every run.
- Repeated runs of one scenario are correlated. The scenario is the unit of analysis.
- No violations in 50 scenarios is not proof of no risk. With 50 independent trials, the 95%
  upper bound on the true rate is still about 6%.
- Null and negative results are reported.

## Evidence available now

Milestone 1 provides engineering tests, not experimental results. As a check on the tests
themselves, 16 guards were removed one at a time in a scratch copy. The suite caught 15. The
missed one, the optimistic version check, led to a new test that catches it. That experiment was
run by hand and is not part of the repository.
