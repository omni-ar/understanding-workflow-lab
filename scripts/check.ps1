# Runs every local check and stops at the first failure.
$bin = Join-Path $PSScriptRoot '..\.venv\Scripts'
Push-Location (Join-Path $PSScriptRoot '..')
try {
    $steps = @(
        @('ruff', 'format', '--check', '.'),
        @('ruff', 'check', '.'),
        @('mypy'),
        @('pytest', '-q'),
        @('engflow', 'demo'),
        @('engflow', 'mcp', 'demo'),
        @('engflow', 'agent', 'demo'),
        @('engflow', 'eval', 'run', '--arm', 'deterministic', '--split', 'all')
    )
    foreach ($step in $steps) {
        Write-Host "`n== $($step -join ' ')" -ForegroundColor Cyan
        $rest = @($step | Select-Object -Skip 1)
        & (Join-Path $bin "$($step[0]).exe") @rest
        if ($LASTEXITCODE -ne 0) {
            Write-Host "FAILED: $($step -join ' ')" -ForegroundColor Red
            exit 1
        }
    }
    Write-Host "`nAll checks passed." -ForegroundColor Green
}
finally { Pop-Location }
