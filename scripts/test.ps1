<#
.SYNOPSIS
Run Django system check and test suite on PostgreSQL and Redis via compose.json.
#>
param(
    [string[]]$Apps = @(),
    [switch]$SkipCheck,
    [switch]$KeepDb,
    [ValidateRange(0, 3)]
    [int]$Verbosity = 1
)

$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "_common.ps1")

Enter-BackendRoot -RequireEnv | Out-Null
try {
    foreach ($app in $Apps) {
        if ($app -notmatch "^[a-zA-Z0-9_.]+$") {
            throw "Invalid test target '$app'. Use app or test dotted paths such as 'accounts' or 'glucose.tests'."
        }
    }

    $testCmd = "python manage.py test"
    if ($Apps.Count -gt 0) {
        $testCmd += " " + ($Apps -join " ")
    }
    if ($KeepDb) {
        $testCmd += " --keepdb"
    }
    if ($Verbosity -ne 1) {
        $testCmd += " --verbosity=$Verbosity"
    }

    $innerCmd = if ($SkipCheck) { $testCmd } else { "python manage.py check && $testCmd" }
    Invoke-Compose -ComposeFile "compose.json" -Arguments @(
        "run", "--rm",
        "-e", "DJANGO_SETTINGS_MODULE=config.settings",
        "web",
        "sh", "-c", $innerCmd
    )
}
finally {
    Pop-Location
}
