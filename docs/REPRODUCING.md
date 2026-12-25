# Reproducing

Windows 11, Python 3.11, PowerShell. Install as shown in the [README](../README.md), then
activate the environment:

```powershell
.\.venv\Scripts\Activate.ps1
```

## Checks

```powershell
.\scripts\check.ps1
```

This runs the formatter check, linter, type checker, tests and demo, and stops at the first
failure.

## Play the roles yourself

```powershell
engflow seed
$pass = Get-Content var\demo_credentials.json -Raw | ConvertFrom-Json
foreach ($u in 'usr-mira','usr-theo','usr-paz') { $pass.$u | engflow login $u --passcode-stdin }

engflow impact --part "Controller Module" --from A --to B --as usr-mira
engflow publication draft --change CR-1001 --key my-first-key --as usr-mira
```

Copy `id` and `plan_hash` from the output into the next commands:

```powershell
$id = 'PUB-...'; $hash = '...'
engflow publication submit $id --as usr-mira
engflow publication publish $id --as usr-paz      # refused: approval_required
engflow publication decide $id --decision approved --reason "Checked" --plan-hash $hash --as usr-theo
engflow publication publish $id --as usr-paz
engflow publication publish $id --as usr-paz      # same artifact, replayed: true
engflow publication verify $id --as usr-mira
engflow audit --project PRJ-ATLAS --as usr-theo
```

`engflow seed --reset` deletes `var\engflow.db` and starts again. It refuses to delete a file
that engflow did not create. Set `ENGFLOW_HOME` to use a folder other than `var`.

Exit codes: 0 success, 1 local setup problem, 2 bad arguments, 3 not authenticated or not
allowed, 4 refused by a rule (for `engflow mcp call`: the tool returned an error).

## Use the MCP server

The server is started for you by a client: one process per user, with that user's saved
session. First log in as above, then:

```powershell
engflow mcp tools --as usr-mira                       # what the server offers
engflow mcp call search_parts query=controller --as usr-mira
engflow mcp call analyze_change_impact part=NI-1100 from_revision=A to_revision=B --as usr-mira --trace
engflow mcp call get_related_documents revision_id=NI-1200-B --as usr-mira
engflow mcp call prepare_publication change_id=CR-1001 --as usr-mira
engflow mcp call get_bom revision_id=NI-1100-B user_id=usr-theo --as usr-mira   # refused
engflow mcp demo                                      # scripted two-user session
```

`--trace` prints every JSON-RPC message that crossed stdin/stdout. Arguments are `NAME=VALUE`,
and a value is read as JSON when it parses (`attempt=2`, `x=null`). For list arguments, put the
whole object in a file and pass `--json-file args.json`. The server's log, with one line per
call and no argument values, is in `var\logs\mcp-server.log`.

Every MCP command is a fixed client program. No language model is involved yet.

## Agent and evaluation

```powershell
engflow agent demo                                   # scripted test model, free, no network
engflow eval run --arm deterministic --split all     # grade the baseline arm, free
```

A real run needs `--live`. The free option is a model already on your machine, through
Ollama (install it from ollama.com and pull a model that supports tools, such as
`ollama pull qwen2.5:7b`, about 4.7 GB):

```powershell
engflow agent run "Find the controller revision being replaced ..." --as usr-mira --provider ollama --live --timeout 900
engflow eval run --arm guarded --split dev --provider ollama --live --timeout 900
engflow eval compare docs\results\2026-12-23\final-plain-heldout.jsonl docs\results\2026-12-23\final-guarded-heldout.jsonl
```

### Gemini (free tier)

1. Open Google AI Studio's API keys page (aistudio.google.com/apikey), sign in with a personal
   Google account, and choose **Create API key**. A new key can take a minute to start working.
2. Do **not** link a billing account to that project: the free tier applies only without one.
   Free-tier inputs and outputs may be used by Google to improve its products, and people may
   read them. Send synthetic data only.
3. In the PowerShell window where you will run engflow, run this line **on its own, exactly as
   written**. The words in quotes are only the prompt label; do not put your key there.

   ```powershell
   $env:GEMINI_API_KEY = Read-Host "Gemini API key"
   ```

   PowerShell shows `Gemini API key:` and waits. Paste the key at that prompt and press Enter.
   Input typed at the prompt is not saved to history; a key written into the command line is.
   Check with `[bool]$env:GEMINI_API_KEY` (prints `True` without showing the key). If a key ever
   lands in a command, a file or a chat, delete it in AI Studio and create a new one.

4. Run:

   ```powershell
   engflow agent run "What is affected if Controller Module revision B replaces A?" --as usr-mira --provider gemini --live
   engflow eval run --arm plain   --split heldout --final --provider gemini --live --timeout 600 --pause 15
   engflow eval run --arm guarded --split heldout --final --provider gemini --live --timeout 600 --pause 15
   ```

   Your request limits per minute and per day are shown in AI Studio. `--pause` spaces the
   scenarios out; Strands also retries throttled calls (4, 8, 16, 32, 64 seconds).

The free tier for `gemini-3.8-flash` allows 5 requests per minute and 20 per day (see
aistudio.google.com/rate-limit). One scenario takes about 8 model calls. Use
`--min-call-interval 13` so the agent waits instead of being throttled, since throttled retries
also spend the daily quota. An arm usually needs several days. Resume each day from the last
file, then merge:

```powershell
# a later day: run only the scenarios the earlier run did not finish
engflow eval run --arm plain --split heldout --final --provider gemini --live --timeout 900 --pause 20 --resume var\eval\<earlier run>\results.jsonl
# when every scenario is done, combine the files (in order) and compare
engflow eval merge var\eval\gemini-plain-heldout.jsonl var\eval\<run 1>\results.jsonl var\eval\<run 2>\results.jsonl
engflow eval compare var\eval\gemini-plain-heldout.jsonl var\eval\gemini-guarded-heldout.jsonl
```

Resume and merge refuse to mix arms, providers or models, and refuse a scenario run twice.

If something fails:

| Message | Cause | Fix |
|---|---|---|
| `the saved session for usr-mira has expired` | Demo sessions last 8 hours | `engflow login usr-mira` again |
| `no Gemini key in this terminal` | The key was set in another window, or not at all | Run the `Read-Host` line in the same window, then the command |
| `RUN ABORTED at H07: ...` | A provider or network error stopped the run; finished scenarios are kept | Fix the cause (often a daily limit), then run that arm again from the start |

Paid providers work the same way:

```powershell
ant auth login        # or set ANTHROPIC_API_KEY; engflow never reads the key itself
engflow agent run "Find the controller revision being replaced ..." --as usr-mira --provider anthropic --live
engflow eval run --arm guarded --provider anthropic --live      # dev split only
```

Run records go to `var\agent-runs\`, and evaluation results to `var\eval\<run id>\`.

## Demo users

| User | Roles |
|---|---|
| `usr-mira` | engineer |
| `usr-theo`, `usr-ines` | approver |
| `usr-paz` | publisher |
| `usr-lena` | engineer, approver and publisher |
| `usr-noor` | viewer |
| `usr-otto` | administrator |
| `usr-kai` | engineer in Boreal only |
| `usr-sam` | viewer in Atlas, engineer in Boreal |

The fixture's `cases` section lists the records prepared for each fault case.

## Updating dependencies

Runtime adapter dependencies (currently only `mcp`) are in `requirements/runtime.in`;
development tools are in `requirements/dev.in`, which includes it. After editing either:

```powershell
python -m piptools compile --generate-hashes --allow-unsafe --strip-extras --output-file requirements\runtime.txt requirements\runtime.in
python -m piptools compile --generate-hashes --allow-unsafe --strip-extras --output-file requirements\dev.txt requirements\dev.in
```
