# Evaluation results

Each `.jsonl` file is the output of one `engflow eval run`: a metadata line, then one line per
scenario (grade, tool calls, tokens, time). Run records with full model text are kept locally
under `var/` and are not committed.

| File | Arm | Split | Model | Notes |
|---|---|---|---|---|
| `2026-12-23/dev1-*-dev.jsonl` | plain, guarded | dev, 9 original scenarios | qwen2.5:7b (local) | round 1, before fixes |
| `2026-12-23/dev2-*-dev.jsonl` | plain, guarded | dev, 25 scenarios | qwen2.5:7b | round 2, after tool and guard fixes |
| `2026-12-23/final-guarded-dev.jsonl` | guarded | dev, 25 | qwen2.5:7b | round 3, after the last guard change |
| `2026-12-23/final-*-heldout.jsonl` | plain, guarded | held-out, 21 | qwen2.5:7b | the confirmatory run, `--final` |

| `2026-12-24/variance-*-dev.jsonl` | plain, guarded | 7 dev scenarios x 5 repeats | qwen2.5:7b | run-to-run variance; a selected subset |

Reproduce a comparison: `engflow eval compare docs/results/2026-12-23/final-plain-heldout.jsonl docs/results/2026-12-23/final-guarded-heldout.jsonl`
