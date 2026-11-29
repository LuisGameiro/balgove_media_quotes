<#
.SYNOPSIS
Register the approved quarterly Postgres restore rehearsal at 02:00 UTC on quarter boundaries.

.DESCRIPTION
Runs as the current interactive Windows user without elevation. The runner creates a unique
scratch database, invokes the guarded rehearsal, drops that database and records the result.
For an unattended server, replace the interactive task principal with a dedicated service account.

.EXAMPLE
powershell -ExecutionPolicy Bypass -File .\scripts\ops\schedule_restore_rehearsal.ps1

.EXAMPLE
powershell -ExecutionPolicy Bypass -File .\scripts\ops\schedule_restore_rehearsal.ps1 -Unregister
#>
[CmdletBinding()]
param(
    [string]$TaskName = '\Media Quotes\Quarterly Restore Rehearsal',
    [switch]$Unregister
)

$ErrorActionPreference = 'Stop'
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '../..')).Path
$Python = Join-Path $RepoRoot '.venv\Scripts\python.exe'
$Runner = Join-Path $RepoRoot 'scripts\ops\quarterly_restore_rehearsal.py'

if ($Unregister) {
    & schtasks.exe /Delete /TN $TaskName /F
    if ($LASTEXITCODE -ne 0) { throw "Failed to unregister scheduled task '$TaskName'." }
    Write-Host "Unregistered '$TaskName'."
    return
}

if (-not (Test-Path -LiteralPath $Python -PathType Leaf)) {
    throw "Missing project Python: $Python"
}
if (-not (Test-Path -LiteralPath $Runner -PathType Leaf)) {
    throw "Missing restore runner: $Runner"
}

$action = '"{0}" "{1}"' -f $Python, $Runner
& schtasks.exe /Create /TN $TaskName /TR $action /SC MONTHLY /D 1 /M JAN,APR,JUL,OCT /ST 02:00 /IT /RL LIMITED /F
if ($LASTEXITCODE -ne 0) { throw "Failed to register scheduled task '$TaskName'." }

$taskPath = Split-Path -Path $TaskName -Parent
if ([string]::IsNullOrEmpty($taskPath)) { $taskPath = '\' }
if (-not $taskPath.EndsWith('\')) { $taskPath += '\' }
$taskLeaf = Split-Path -Path $TaskName -Leaf
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Hours 4) -MultipleInstances IgnoreNew
Set-ScheduledTask -TaskPath $taskPath -TaskName $taskLeaf -Settings $settings | Out-Null

$task = Get-ScheduledTask -TaskPath $taskPath -TaskName $taskLeaf
$info = Get-ScheduledTaskInfo -TaskPath $taskPath -TaskName $taskLeaf
Write-Host "Registered '$TaskName' ($($task.State)); next run: $($info.NextRunTime)"
Write-Host 'Schedule: 02:00 UTC on 01 Jan/Apr/Jul/Oct. Use -Unregister to remove it.'
