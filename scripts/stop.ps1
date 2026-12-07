<#
.SYNOPSIS
Stop SugarCare Docker Compose stacks (dev, prod, or all).
#>
param(
    [ValidateSet("dev", "prod", "all")]
    [string]$Mode = "all",
    [switch]$RemoveVolumes
)

$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "_common.ps1")

Enter-BackendRoot | Out-Null
try {
    $files = @()
    if ($Mode -in @("dev", "all")) { $files += "compose.json" }
    if ($Mode -in @("prod", "all")) { $files += "compose.prod.json" }

    foreach ($file in $files) {
        $argsList = @("down")
        if ($RemoveVolumes) {
            $argsList += "-v"
        }
        Invoke-Compose -ComposeFile $file -Arguments $argsList
    }
}
finally {
    Pop-Location
}
