<#
.SYNOPSIS
Start the SugarCare production stack with Cloudflare Quick Tunnel (compose.prod.json).
#>
param(
    [switch]$NoBuild,
    [int]$WaitSeconds = 25
)

$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "_common.ps1")

Enter-BackendRoot -RequireEnv | Out-Null
try {
    $argsList = @("up", "-d")
    if (-not $NoBuild) {
        $argsList += "--build"
    }

    Invoke-Compose -ComposeFile "compose.prod.json" -Arguments $argsList
    $url = Wait-QuickTunnelUrl -ComposeFile "compose.prod.json" -WaitSeconds $WaitSeconds

    Write-Host ""
    if ($url) {
        Write-Host "Production stack is live via Cloudflare Tunnel:" -ForegroundColor Green
        Write-Host "  Base URL: $url" -ForegroundColor Yellow
    }
    else {
        Write-Host "Stack started, but the Quick Tunnel URL was not logged yet." -ForegroundColor Yellow
        Write-Host "Run .\scripts\tunnel-url.ps1 or 'docker compose -f compose.prod.json logs -f cloudflared'."
    }
}
finally {
    Pop-Location
}
