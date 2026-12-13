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
allowed, 4 refused by a rule.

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

Edit `requirements/dev.in`, then:

```powershell
python -m piptools compile --generate-hashes --allow-unsafe --strip-extras --output-file requirements\dev.txt requirements\dev.in
```
