<#
.SYNOPSIS
Start the Dagster development UI for the media-quotes daily digest and governance assets.

.EXAMPLE
powershell -ExecutionPolicy Bypass -File .\scripts\ops\run_dagster.ps1
#>
$ErrorActionPreference = 'Stop'
Set-Location (Join-Path $PSScriptRoot '../..')

$Python = if (Test-Path ".\.venv\Scripts\python.exe") { ".\.venv\Scripts\python.exe" } else { "python" }
$DagsterHome = Join-Path (Get-Location) "var\dagster"
New-Item -ItemType Directory -Force -Path $DagsterHome | Out-Null
$env:DAGSTER_HOME = $DagsterHome

& $Python -m media_quotes dagster
Write-Host "To start existing schedules/sensor enabled via env flags, run scripts\ops\enable_automation.ps1"
Write-Host "Persistence: set PERSIST_TO_POSTGRES=true before starting to write run rows/audit events"
Write-Host "Starting Dagster UI with $Python ..."

& $Python -m dagster dev -m media_quotes.orchestration
