<#
.SYNOPSIS
Display the current Cloudflare Quick Tunnel HTTPS URL and optionally open Swagger UI.
#>
param(
    [switch]$OpenSwagger,
    [switch]$FollowLogs
)

$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "_common.ps1")

Enter-BackendRoot | Out-Null
try {
    $url = Get-QuickTunnelUrl -ComposeFile "compose.json" -Profiles @("tunnel")
    if (-not $url) {
        $url = Get-QuickTunnelUrl -ComposeFile "compose.prod.json"
    }

    if ($url) {
        Write-Host "Active Cloudflare Quick Tunnel URL:" -ForegroundColor Green
        Write-Host "  $url" -ForegroundColor Yellow
        if ($OpenSwagger) {
            Open-SwaggerUrl -BaseUrl $url
        }
    }
    else {
        Write-Host "No Quick Tunnel URL found yet in cloudflared logs." -ForegroundColor Yellow
        Write-Host "Start the tunnel with .\scripts\live.ps1 (dev + Swagger) or .\scripts\start-prod.ps1 (prod)."
    }

    if ($FollowLogs) {
        Invoke-Compose -ComposeFile "compose.json" -Profiles @("tunnel") -Arguments @("logs", "-f", "cloudflared")
    }
}
finally {
    Pop-Location
}
