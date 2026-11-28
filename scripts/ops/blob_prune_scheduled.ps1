<#
.SYNOPSIS
Operator-run, tombstone-gated blob prune. No tombstone is ever invented.

.DESCRIPTION
Plan-only by default: passes --dry-run to this checkout's CLI. Deletions require an explicit
-Execute, which passes --execute instead. -DryRun remains as an explicit, mutually
exclusive spelling of the safe default. Refuses to run when the manifest path is absent
or the file is empty.

.PARAMETER Tombstones
Path to the tombstone manifest. Required; there is no default.

.PARAMETER Execute
Opt in to deletions by passing --execute to `python -m media_quotes.cli blob-prune`.

.PARAMETER DryRun
Compatibility spelling of the default plan-only mode; mutually exclusive with -Execute.

.EXAMPLE
powershell -ExecutionPolicy Bypass -File .\scripts\ops\blob_prune_scheduled.ps1 -Tombstones .\var\output\tombstones.json

.EXAMPLE
powershell -ExecutionPolicy Bypass -File .\scripts\ops\blob_prune_scheduled.ps1 -Tombstones .\var\output\tombstones.json -Execute
#>
param(
    [Parameter(Mandatory = $true)]
    [string]$Tombstones,

    [switch]$Execute,

    [switch]$DryRun
)
$ErrorActionPreference = 'Stop'

if ($Execute -and $DryRun) {
    throw 'BLOB PRUNE ABORTED: -Execute and -DryRun are mutually exclusive.'
}
if ([string]::IsNullOrWhiteSpace($Tombstones)) {
    throw 'BLOB PRUNE ABORTED: an explicit -Tombstones path is required; no tombstones are invented.'
}
if (-not (Test-Path -LiteralPath $Tombstones -PathType Leaf)) {
    throw "BLOB PRUNE ABORTED: tombstone file not found: $Tombstones"
}
$tombstonePath = (Resolve-Path -LiteralPath $Tombstones).Path
if ((Get-Item -LiteralPath $tombstonePath).Length -le 0) {
    throw "BLOB PRUNE ABORTED: tombstone file is empty: $Tombstones"
}

Set-Location (Join-Path $PSScriptRoot '../..')

# This checkout's interpreter/module, never a stray `mq` from PATH.
$Python = if (Test-Path ".\.venv\Scripts\python.exe") { ".\.venv\Scripts\python.exe" } else { "python" }
$pruneArgs = @('-m', 'media_quotes.cli', 'blob-prune', '--tombstones', $tombstonePath)
if ($Execute) { $pruneArgs += '--execute' } else { $pruneArgs += '--dry-run' }
$mode = if ($Execute) { 'EXECUTE' } else { 'DRY RUN (no deletions)' }
Write-Host "blob-prune: $mode using $tombstonePath" -ForegroundColor Cyan

& $Python @pruneArgs
if ($LASTEXITCODE -ne 0) {
    throw "media_quotes.cli blob-prune failed with exit code $LASTEXITCODE"
}
