<#
.SYNOPSIS
Rehearse a real Postgres backup/restore into an empty scratch database, then run a
live_feed restore drill against the canonical dated export. Production data is only
read by pg_dump; every child `mq` command uses scratch URLs and scratch artifacts.

.EXAMPLE
powershell -ExecutionPolicy Bypass -File .\scripts\ops\backup_restore_rehearsal.ps1 `
  -ScratchDatabaseUrl 'postgresql+psycopg://news:news@127.0.0.1:5432/mq_scratch' `
  -DrillDate 2026-11-23

.PARAMETER CleanupArtifacts
Remove the scratch artifact directory after a successful rehearsal. Failed runs keep it for diagnosis.

.PARAMETER PostgresClientImage
Run pg_dump, pg_restore and psql from this Docker image instead of PATH. Use a client version
matching the server, for example postgres:16-alpine.

.EXAMPLE
# Legacy live_bing retag is destructive, so it stays an explicit opt-in:
powershell -ExecutionPolicy Bypass -File .\scripts\ops\backup_restore_rehearsal.ps1 `
  -ScratchDatabaseUrl 'postgresql+psycopg://news:news@127.0.0.1:5432/mq_scratch' `
  -DrillDate 2026-11-23 -AllowLegacyRetag
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$ScratchDatabaseUrl,

    [Parameter(Mandatory = $true)]
    [string]$DrillDate,

    [switch]$AllowLegacyRetag,

    [switch]$CleanupArtifacts,

    [string]$PostgresClientImage
)

$ErrorActionPreference = 'Stop'
Set-Location (Join-Path $PSScriptRoot '../..')
$RepoRoot = (Get-Location).Path
$ProdUrl = $null
$ScratchUrl = $null
$TempRoot = $null
$DumpPath = $null
$Success = $false

function Fail([string]$Message) {
    throw $Message
}

function Convert-ToLibpqUrl([string]$Url) {
    # SQLAlchemy's +driver suffix is not understood by pg_dump/pg_restore/psql.
    return [regex]::Replace(
        $Url,
        '^(?:postgresql(?:\+[a-z0-9_]+)?|postgres)://',
        'postgresql://',
        [System.Text.RegularExpressions.RegexOptions]::IgnoreCase
    )
}

function Get-DbUrlParts([string]$Url) {
    $libpq = Convert-ToLibpqUrl $Url
    $match = [regex]::Match(
        $libpq,
        '^postgresql://(?:[^@/]*@)?(?<host>[^:/?]+)(?::(?<port>\d+))?/(?<db>[^?]*)$'
    )
    if (-not $match.Success) {
        Fail 'Database URL must look like postgresql+psycopg://user:password@host:5432/dbname.'
    }
    $port = 5432
    if ($match.Groups['port'].Success -and $match.Groups['port'].Value -ne '') {
        $port = [int]$match.Groups['port'].Value
    }
    $database = $match.Groups['db'].Value
    if ([string]::IsNullOrWhiteSpace($database)) {
        Fail 'Database URL must name a database after the host.'
    }
    return @{
        Host     = $match.Groups['host'].Value.ToLowerInvariant()
        Port     = $port
        Database = $database
    }
}

function Get-PgPassword([string]$Url) {
    $match = [regex]::Match(
        (Convert-ToLibpqUrl $Url),
        '^postgresql://(?<credentials>[^@/]*)@'
    )
    if (-not $match.Success) { return '' }
    $credentials = [Uri]::UnescapeDataString($match.Groups['credentials'].Value)
    $parts = $credentials -split ':', 2
    if ($parts.Count -eq 2) { return $parts[1] }
    return ''
}

function Invoke-PgTool {
    param(
        [string]$Name,
        [string[]]$Arguments,
        [string]$Step,
        [string]$LogDirectory,
        [string]$DatabaseUrl,
        [switch]$PassThrough
    )
    $log = Join-Path $LogDirectory ($Step + '.log')
    # Redirect all streams to a log: tool errors can echo the connection URL (credentials).
    if ($PostgresClientImage) {
        $previousPassword = $env:PGPASSWORD
        $env:PGPASSWORD = Get-PgPassword $DatabaseUrl
        try {
            $output = & docker run --rm --network host -e PGPASSWORD `
                --mount "type=bind,source=$TempRoot,target=/backup" `
                $PostgresClientImage $Name @Arguments 2>&1
        }
        finally {
            $env:PGPASSWORD = $previousPassword
        }
    }
    else {
        $output = & $Name @Arguments 2>&1
    }
    $code = $LASTEXITCODE
    $output | Set-Content -LiteralPath $log
    if ($code -ne 0) {
        Fail "$Step failed (exit $code). Diagnostics: $log"
    }
    if ($PassThrough) { return $output }
}

try {
    $parsedDate = [datetime]::MinValue
    $validDate = $DrillDate -match '^\d{4}-\d{2}-\d{2}$' -and [datetime]::TryParseExact(
        $DrillDate,
        'yyyy-MM-dd',
        [System.Globalization.CultureInfo]::InvariantCulture,
        [System.Globalization.DateTimeStyles]::None,
        [ref]$parsedDate
    )
    if (-not $validDate) {
        Fail 'DrillDate must be a real date in YYYY-MM-DD form.'
    }

    # Load .env into this process only; never write it back to disk.
    $envFile = Join-Path $RepoRoot '.env'
    if (-not (Test-Path -LiteralPath $envFile -PathType Leaf)) {
        Fail "Missing $envFile; copy .env.example to .env and set the production DATABASE_URL."
    }
    foreach ($line in [System.IO.File]::ReadAllLines($envFile)) {
        if ($line -match '^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$') {
            $name = $matches[1]
            $value = $matches[2]
            if ($value.Length -ge 2) {
                $first = $value[0]
                $last = $value[$value.Length - 1]
                if (($first -eq '"' -and $last -eq '"') -or ($first -eq "'" -and $last -eq "'")) {
                    $value = $value.Substring(1, $value.Length - 2)
                }
            }
            [Environment]::SetEnvironmentVariable($name, $value, 'Process')
        }
    }

    $ProdUrl = [Environment]::GetEnvironmentVariable('DATABASE_URL', 'Process')
    if ([string]::IsNullOrWhiteSpace($ProdUrl)) {
        Fail 'Production DATABASE_URL is missing from .env; refusing to guess a backup source.'
    }
    if ([string]::IsNullOrWhiteSpace($ScratchDatabaseUrl)) {
        Fail 'ScratchDatabaseUrl is required.'
    }
    $ProdUrl = $ProdUrl.Trim()
    $ScratchUrl = $ScratchDatabaseUrl.Trim()
    $prod = Get-DbUrlParts $ProdUrl
    $scratch = Get-DbUrlParts $ScratchUrl
    if (
        $prod.Host -ieq $scratch.Host -and
        $prod.Port -eq $scratch.Port -and
        $prod.Database -ieq $scratch.Database
    ) {
        Fail 'Scratch URL points at the production host/port/database; refusing to continue.'
    }
    if ($prod.Database -ieq $scratch.Database) {
        Fail 'Scratch database name matches production; choose a distinct scratch database.'
    }

    if ($PostgresClientImage) {
        if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
            Fail "Missing 'docker' on PATH; required for client image $PostgresClientImage."
        }
    }
    else {
        foreach ($tool in @('pg_dump', 'pg_restore', 'psql')) {
            if (-not (Get-Command $tool -ErrorAction SilentlyContinue)) {
                Fail "Missing '$tool' on PATH; install PostgreSQL client tools before rehearsing."
            }
        }
    }

    $TempRoot = Join-Path ([System.IO.Path]::GetTempPath()) (
        'mq-restore-drill-' + [guid]::NewGuid().ToString('N')
    )
    New-Item -ItemType Directory -Path $TempRoot -Force | Out-Null
    $LogDirectory = Join-Path $TempRoot 'logs'
    New-Item -ItemType Directory -Path $LogDirectory -Force | Out-Null
    $DumpPath = Join-Path $TempRoot 'scratch.dump'

    # Scratch must be empty: pg_restore should never have to overwrite live rows.
    $countSql = "SELECT count(*) FROM information_schema.tables WHERE table_schema = 'public';"
    $countOut = Invoke-PgTool -Name 'psql' -Step 'scratch_check' -LogDirectory $LogDirectory `
        -DatabaseUrl $ScratchUrl -PassThrough -Arguments @(
        '-w', '-v', 'ON_ERROR_STOP=1', '-t', '-A', '-d', (Convert-ToLibpqUrl $ScratchUrl), '-c', $countSql
    )
    $firstCountLine = [string]($countOut | Select-Object -First 1)
    $tableCount = -1
    [void][int]::TryParse($firstCountLine.Trim(), [ref]$tableCount)
    if ($tableCount -ne 0) {
        Fail "Scratch database '$($scratch.Database)' is not empty ($tableCount public tables); refusing to restore."
    }

    # Snapshot the canonical live_feed export before anything can be regenerated.
    $configuredOutput = [Environment]::GetEnvironmentVariable('OUTPUT_DIR', 'Process')
    if ([string]::IsNullOrWhiteSpace($configuredOutput)) {
        $outputRoot = Join-Path $RepoRoot 'var\output'
    }
    elseif ([System.IO.Path]::IsPathRooted($configuredOutput)) {
        $outputRoot = $configuredOutput
    }
    else {
        $outputRoot = Join-Path $RepoRoot $configuredOutput
    }
    $snapshotSource = Join-Path $outputRoot "quotes\quotes-$DrillDate.jsonl"
    if (-not (Test-Path -LiteralPath $snapshotSource -PathType Leaf)) {
        Fail "Missing canonical live_feed export quotes/quotes-$DrillDate.jsonl under $outputRoot; run the live feed first."
    }
    $scratchOut = Join-Path $TempRoot 'output'
    $referenceDir = Join-Path $scratchOut 'reference'
    foreach ($sub in @('quotes', 'digests', 'audit', 'logs', 'raw', 'reference')) {
        New-Item -ItemType Directory -Path (Join-Path $scratchOut $sub) -Force | Out-Null
    }
    $referencePath = Join-Path $referenceDir "quotes-$DrillDate.jsonl"
    Copy-Item -LiteralPath $snapshotSource -Destination $referencePath

    # Real backup/restore: dump production, restore into the empty scratch database.
    $toolDumpPath = if ($PostgresClientImage) { '/backup/scratch.dump' } else { $DumpPath }
    Invoke-PgTool -Name 'pg_dump' -Step 'pg_dump' -LogDirectory $LogDirectory `
        -DatabaseUrl $ProdUrl -Arguments @(
        '--format=custom', '--file', $toolDumpPath, (Convert-ToLibpqUrl $ProdUrl)
    )
    Invoke-PgTool -Name 'pg_restore' -Step 'pg_restore' -LogDirectory $LogDirectory `
        -DatabaseUrl $ScratchUrl -Arguments @(
        '--exit-on-error', '--no-owner', '--no-privileges',
        '--dbname', (Convert-ToLibpqUrl $ScratchUrl), $toolDumpPath
    )

    # Every child mq command is pinned to scratch DB/artifacts; production is never written.
    $env:DATABASE_URL = $ScratchUrl
    $env:OUTPUT_DIR = $scratchOut
    $env:EXPORT_DIR = Join-Path $scratchOut 'quotes'
    $env:DIGEST_DIR = Join-Path $scratchOut 'digests'
    $env:AUDIT_DIR = Join-Path $scratchOut 'audit'
    $env:LOGS_DIR = Join-Path $scratchOut 'logs'
    $env:BLOB_DIR = Join-Path $scratchOut 'raw'
    $env:REPORT_DATE = $DrillDate
    $env:PERSIST_TO_POSTGRES = 'true'
    $env:SYNC_TO_NEO4J = 'false'
    $env:NEO4J_PASSWORD = ''
    $env:NEO4J_URI = ''
    $env:NEO4J_DATABASE = ''
    $env:OTEL_ENABLED = 'false'

    $pythonExe = Join-Path $RepoRoot '.venv\Scripts\python.exe'
    $Python = if (Test-Path -LiteralPath $pythonExe) { $pythonExe } else { 'python' }
    function Invoke-Mq([string[]]$MqArguments, [string]$Step, [switch]$AllowQuarantine) {
        $output = & $Python -m media_quotes @MqArguments 2>&1 | Out-String
        $code = $LASTEXITCODE
        Write-Host $output
        if ($code -ne 0) {
            if ($AllowQuarantine) {
                try {
                    $summary = $output | ConvertFrom-Json
                    if ($summary.status -eq 'executed' -and $summary.postgres -eq 'ok') {
                        return
                    }
                }
                catch {
                    # Fall through to the normal failure with the original output retained.
                }
            }
            Fail "$Step failed (exit $code); scratch artifacts kept at $TempRoot."
        }
    }

    $bootstrapArgs = @('bootstrap')
    if ($AllowLegacyRetag) {
        $bootstrapArgs += '--allow-legacy-retag'
    }
    Invoke-Mq $bootstrapArgs 'mq bootstrap'
    Invoke-Mq @('doctor') 'mq doctor'
    # Verify the restored database itself; never compare the reference with a copy of itself.
    Invoke-Mq @(
        'maintenance', 'restore-drill', '--from-db', '--provenance', 'live_feed',
        '--date', $DrillDate, '--reference', $referencePath
    ) 'mq maintenance restore-drill --from-db'
    # Reverify may now consume the proven snapshot; the reference stays untouched.
    $currentPath = Join-Path (Join-Path $scratchOut 'quotes') "quotes-$DrillDate.jsonl"
    Copy-Item -LiteralPath $referencePath -Destination $currentPath
    Invoke-Mq @('maintenance', 'reverify', '--execute') 'mq maintenance reverify --execute' -AllowQuarantine

    $Success = $true
    Write-Host "Restore drill PASS against scratch database '$($scratch.Database)' on $($scratch.Host):$($scratch.Port)."
    if ($CleanupArtifacts) {
        Write-Host 'Scratch artifacts will be removed after success.'
    }
    else {
        Write-Host "Scratch artifacts kept at $TempRoot."
    }
}
catch {
    $message = $_.Exception.Message
    # Defensive redaction: tool errors can echo URLs that contain credentials.
    foreach ($url in @($ProdUrl, $ScratchUrl, $ScratchDatabaseUrl)) {
        if (-not [string]::IsNullOrWhiteSpace($url)) {
            $message = $message.Replace($url, '<redacted>')
        }
    }
    [Console]::Error.WriteLine("restore rehearsal FAILED: $message")
    if ($DumpPath -and (Test-Path -LiteralPath $DumpPath)) {
        Write-Host "Kept dump for diagnosis: $DumpPath"
    }
    if ($TempRoot) {
        Write-Host "Scratch artifacts: $TempRoot"
    }
    exit 1
}
finally {
    if ($Success) {
        if ($DumpPath -and (Test-Path -LiteralPath $DumpPath)) {
            Remove-Item -LiteralPath $DumpPath -Force
        }
        if ($CleanupArtifacts -and $TempRoot -and (Test-Path -LiteralPath $TempRoot)) {
            Remove-Item -LiteralPath $TempRoot -Recurse -Force
        }
    }
}
