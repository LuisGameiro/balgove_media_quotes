<#
.SYNOPSIS
Windows-native equivalent of `make check` (docs/02-architecture.md).

.DESCRIPTION
Runs the local/CI gate from the repository root: env-key drift, data validation, docs QA,
format check, lint, strict type-check (mypy + basedpyright), offline gold-set evaluation for
both synthetic sets, tests with 85% coverage, package build, CLI smoke tests and generated
requirements freshness. The eval step forces local inference and disables Postgres/Neo4j so a
local .env cannot trigger side effects. The pytest run includes integration tests: they use
local services when .env opts in and skip otherwise. Requires the activated project
virtualenv (or uv) with dev/test extras installed.

.EXAMPLE
.\scripts\ci\check.ps1
.EXAMPLE
powershell -ExecutionPolicy Bypass -File .\scripts\ci\check.ps1
#>
$ErrorActionPreference = 'Stop'
Set-Location (Join-Path $PSScriptRoot '../..')

$Python = if (Test-Path ".\.venv\Scripts\python.exe") { ".\.venv\Scripts\python.exe" } else { "python" }

function Invoke-Step {
    param([string]$Name, [scriptblock]$Command)
    Write-Host "== $Name ==" -ForegroundColor Cyan
    & $Command
    if ($LASTEXITCODE -ne 0) { throw "$Name failed with exit code $LASTEXITCODE" }
}

function Invoke-EvalStep {
    param([string]$GoldSet)
    $saved = @{}
    foreach ($key in @('LLM_PROVIDER', 'AI_JUDGE_MODE', 'TRANSLATION_MODE', 'PERSIST_TO_POSTGRES', 'SYNC_TO_NEO4J')) {
        $saved[$key] = [Environment]::GetEnvironmentVariable($key, 'Process')
    }
    try {
        $env:LLM_PROVIDER = 'local'
        $env:AI_JUDGE_MODE = 'off'
        $env:TRANSLATION_MODE = 'off'
        $env:PERSIST_TO_POSTGRES = 'false'
        $env:SYNC_TO_NEO4J = 'false'
        Invoke-Step "eval $GoldSet" { & $Python -m media_quotes eval --gold-set $GoldSet }
    }
    finally {
        foreach ($key in $saved.Keys) {
            $value = $saved[$key]
            if ([string]::IsNullOrEmpty($value)) {
                Remove-Item -LiteralPath "Env:\$key" -ErrorAction SilentlyContinue
            }
            else {
                [Environment]::SetEnvironmentVariable($key, $value, 'Process')
            }
        }
    }
}

Invoke-Step 'env sync'      { & $Python scripts/ci/check_env_sync.py }
Invoke-Step 'validate data' { & $Python scripts/ci/validate_data.py }
Invoke-Step 'docs QA'       { & $Python scripts/ci/docs_qa.py }
Invoke-Step 'format check'  { & $Python -m ruff format --check . }
Invoke-Step 'lint'          { & $Python -m ruff check . }
Invoke-Step 'mypy'          { & $Python -m mypy --strict src/ }
Invoke-Step 'basedpyright'  { & $Python -m basedpyright }
Invoke-EvalStep 'synthetic-v1'
Invoke-EvalStep 'synthetic-v2'
Invoke-Step 'tests'         { & $Python -m pytest --cov=media_quotes --cov-report=term-missing }
Invoke-Step 'build'         { & $Python -m build }
Invoke-Step 'CLI smoke'     {
    & $Python -m media_quotes --help | Out-Null
    & $Python -m media_quotes.cli --help | Out-Null
    if (Get-Command mq -ErrorAction SilentlyContinue) { & mq --help | Out-Null }
}
Invoke-Step 'requirements'  { & $Python scripts/ci/check_requirements.py }

Write-Host 'ALL CHECKS PASSED' -ForegroundColor Green
