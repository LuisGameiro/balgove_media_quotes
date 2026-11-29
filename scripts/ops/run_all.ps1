<#
.SYNOPSIS
Consolidated turnkey execution script for Media Quotes.

.DESCRIPTION
Thin wrapper that delegates to the canonical scripts:
1. Docker Postgres verification / startup
2. Local CI gate via scripts/ci/check.ps1 (skipped with -SkipCI)
3. Database initialization & schema bootstrap
4. Fixture-backed pipeline via scripts/ops/manual_validate.ps1 -Date $Date
5. Gold-set evals only when -SkipCI, because check.ps1 already runs them
6. Dagster asset materializations (DAGSTER_HOME pinned to var/dagster)
7. Optional dashboard launch via scripts/ops/run_dashboard.ps1

.PARAMETER Date
Report partition date to validate (default: 2026-11-19).

.PARAMETER SkipCI
Skip the full CI check (tests + lint + types) and run the evals directly instead.

.PARAMETER LaunchDashboard
Start the Streamlit dashboard upon successful verification.

.EXAMPLE
powershell -ExecutionPolicy Bypass -File .\scripts\ops\run_all.ps1

.EXAMPLE
powershell -ExecutionPolicy Bypass -File .\scripts\ops\run_all.ps1 -Date 2026-11-19 -LaunchDashboard
#>
param(
    [string]$Date = "2026-11-19",
    [switch]$SkipCI,
    [switch]$LaunchDashboard
)

$ErrorActionPreference = "Stop"
$Root = (Resolve-Path (Join-Path $PSScriptRoot '../..')).Path
Set-Location $Root

$Python = if (Test-Path ".\.venv\Scripts\python.exe") { ".\.venv\Scripts\python.exe" } else { "python" }
$Dagster = if (Test-Path ".\.venv\Scripts\dagster.exe") { ".\.venv\Scripts\dagster.exe" } else { "dagster" }

function Step {
    param([string]$Title, [scriptblock]$Action)
    Write-Host "`n>>> $Title" -ForegroundColor Cyan
    & $Action
    if ($LASTEXITCODE -ne 0) {
        throw "Step '$Title' failed with exit code $LASTEXITCODE"
    }
}

Write-Host "=== Media Quotes Turnkey Verification Pipeline ===" -ForegroundColor Green
Write-Host "Target Date: $Date | Root: $PWD`n"

# 1. Database
Step "Checking & Starting PostgreSQL Stack" {
    docker compose up -d --wait
}

# 2. CI Gate (check.ps1 already runs both gold-set evals)
if (-not $SkipCI) {
    Step "Running Local CI Quality Gate (lint, types, tests, build)" {
        powershell -ExecutionPolicy Bypass -File .\scripts\ci\check.ps1
    }
} else {
    Write-Host ">>> Skipping CI Gate (-SkipCI specified)" -ForegroundColor Yellow
}

# 3. Bootstrap Schema
Step "Bootstrapping Database Schema & Syncing Sources" {
    & $Python -m media_quotes bootstrap
}

# 4. Pipeline Execution & Audit (delegated to the canonical manual validator)
Step "Executing End-to-End Pipeline & Audit ($Date)" {
    powershell -ExecutionPolicy Bypass -File .\scripts\ops\manual_validate.ps1 -Date $Date
}

# 5. Benchmark Evaluations (only when the CI gate did not already run them)
if ($SkipCI) {
    foreach ($GoldSet in @('synthetic-v1', 'synthetic-v2')) {
        Step "Evaluating $GoldSet (Date: $Date)" {
            & $Python -m media_quotes eval --gold-set $GoldSet --date $Date
        }
    }
}

# 6. Dagster Materialization
$env:DAGSTER_HOME = Join-Path $Root 'var/dagster'
New-Item -ItemType Directory -Force -Path $env:DAGSTER_HOME | Out-Null
$envFile = Join-Path $Root '.env'
if (Test-Path -LiteralPath $envFile) {
    . (Join-Path $PSScriptRoot 'dotenv.ps1')
    Import-DotEnv -Path $envFile
}
Step "Materializing Dagster Daily Digest (partition $Date)" {
    & $Dagster asset materialize -m media_quotes.orchestration --select daily_quotes_digest --partition $Date
}

Step "Materializing Dagster Governance Assets" {
    & $Dagster asset materialize -m media_quotes.orchestration --select "gold_set_evaluation,retention_readiness_report"
}

Write-Host "`n=== ALL VERIFICATION STEPS PASSED SUCCESSFULLY ===" -ForegroundColor Green
Write-Host "Deliverables (fixture scope):"
Write-Host "  - Digest: var/output/digests/fixtures/$Date.md"
Write-Host "  - Quotes: var/output/quotes/fixtures/quotes-$Date.jsonl"
Write-Host "  - Audit:  var/output/audit/fixtures/audit-$Date.md"

if ($LaunchDashboard) {
    Step "Launching Governance Dashboard" {
        powershell -ExecutionPolicy Bypass -File .\scripts\ops\run_dashboard.ps1
    }
}
