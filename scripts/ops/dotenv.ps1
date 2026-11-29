function Import-DotEnv {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)]
        [string]$Path
    )

    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) {
        return
    }

    foreach ($line in [System.IO.File]::ReadAllLines($Path)) {
        $trimmed = $line.Trim()
        if ($trimmed -eq '' -or $trimmed.StartsWith('#')) {
            continue
        }
        if ($trimmed -match '^export\s+') {
            $trimmed = $trimmed.Substring(6).TrimStart()
        }
        if ($trimmed -notmatch '^([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$') {
            continue
        }

        $name = $matches[1]
        $value = $matches[2]
        if ($value -match '^"(.*)"\s*(?:#.*)?$') {
            $value = $matches[1]
        }
        elseif ($value -match "^'(.*)'\s*(?:#.*)?$") {
            $value = $matches[1]
        }
        else {
            $value = ($value -replace '\s+#.*$', '').Trim()
        }
        [Environment]::SetEnvironmentVariable($name, $value, 'Process')
    }
}
