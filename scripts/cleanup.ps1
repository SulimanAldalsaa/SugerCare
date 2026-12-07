<#
.SYNOPSIS
Run SugarCare maintenance cleanup commands (cleanup_exports and cleanup_accounts).
#>
param(
    [ValidateSet("prod", "dev")]
    [string]$Mode = "prod"
)

$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "_common.ps1")

Enter-BackendRoot -RequireEnv | Out-Null
try {
    $composeFile = if ($Mode -eq "prod") { "compose.prod.json" } else { "compose.json" }

    Invoke-Compose -ComposeFile $composeFile -Arguments @("run", "--rm", "web", "python", "manage.py", "cleanup_exports")
    Invoke-Compose -ComposeFile $composeFile -Arguments @("run", "--rm", "web", "python", "manage.py", "cleanup_accounts")
}
finally {
    Pop-Location
}
