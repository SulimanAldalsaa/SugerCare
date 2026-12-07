<#
.SYNOPSIS
Start the local SugarCare development stack (compose.json) with optional Cloudflare Tunnel and Swagger launch.
#>
param(
    [switch]$NoBuild,
    [switch]$Tunnel,
    [switch]$OpenSwagger,
    [switch]$FollowLogs
)

$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "_common.ps1")

Enter-BackendRoot -RequireEnv | Out-Null
try {
    $profiles = if ($Tunnel) { @("tunnel") } else { @() }
    $argsList = @("up", "-d", "--remove-orphans")
    if (-not $NoBuild) {
        $argsList += "--build"
    }

    Invoke-Compose -ComposeFile "compose.json" -Profiles $profiles -Arguments $argsList

    $baseUrl = "http://127.0.0.1:8000"
    if ($Tunnel) {
        $tunnelUrl = Wait-QuickTunnelUrl -ComposeFile "compose.json" -Profiles @("tunnel")
        if ($tunnelUrl) {
            $baseUrl = $tunnelUrl
        }
        else {
            Write-Host "Tunnel URL not logged yet; falling back to local URL." -ForegroundColor Yellow
        }
    }

    Write-Host ""
    Write-Host "Development stack is running:" -ForegroundColor Green
    Write-Host "  Base URL:       $baseUrl" -ForegroundColor Yellow
    Write-Host "  Swagger UI:     $baseUrl/swagger/" -ForegroundColor Yellow
    Write-Host "  OpenAPI Schema: $baseUrl/api/schema/"

    if ($OpenSwagger) {
        Open-SwaggerUrl -BaseUrl $baseUrl
    }

    if ($FollowLogs) {
        Invoke-Compose -ComposeFile "compose.json" -Profiles $profiles -Arguments @("logs", "-f", "web")
    }
}
finally {
    Pop-Location
}
