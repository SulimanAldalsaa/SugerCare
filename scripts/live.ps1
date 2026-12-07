<#
.SYNOPSIS
Sync local code changes to the SugarCare dev stack, keep the Cloudflare Quick Tunnel live, print the URL, and open Swagger UI.
#>
param(
    [switch]$Rebuild,
    [switch]$Restart,
    [switch]$SkipMigrate,
    [switch]$NoBrowser,
    [int]$WaitSeconds = 30
)

$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "_common.ps1")

function Get-ComposeContainerId {
    param(
        [string]$Service,
        [string[]]$Profiles = @("tunnel")
    )
    $prefix = @("-f", "compose.json")
    foreach ($p in $Profiles) { $prefix += @("--profile", $p) }
    $prevEap = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        $id = (& docker compose @prefix ps -q $Service 2>&1) | Out-String
        if ($LASTEXITCODE -ne 0) { return $null }
        return $id.Trim()
    }
    finally {
        $ErrorActionPreference = $prevEap
    }
}

function Test-ContainerRunning {
    param([string]$ContainerId)
    if (-not $ContainerId) { return $false }
    $prevEap = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        $state = (& docker inspect --format "{{.State.Running}}" $ContainerId 2>&1) | Out-String
        return ($LASTEXITCODE -eq 0 -and $state.Trim() -eq "true")
    }
    finally {
        $ErrorActionPreference = $prevEap
    }
}

function Test-DevWebActive {
    param([string]$ContainerId)
    if (-not (Test-ContainerRunning -ContainerId $ContainerId)) { return $false }
    $prevEap = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        $mounts = (& docker inspect --format "{{range .Mounts}}{{println .Destination}}{{end}}" $ContainerId 2>&1) | Out-String
        return ($LASTEXITCODE -eq 0 -and $mounts -match "/app/accounts")
    }
    finally {
        $ErrorActionPreference = $prevEap
    }
}

function Wait-LocalSwaggerReady {
    param([int]$TimeoutSeconds = 30)
    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    while ((Get-Date) -lt $deadline) {
        try {
            $resp = Invoke-WebRequest -Uri "http://127.0.0.1:8000/swagger/" -UseBasicParsing -TimeoutSec 2
            if ($resp.StatusCode -eq 200) {
                return $true
            }
        }
        catch {
        }
        Start-Sleep -Seconds 1
    }
    return $false
}

Enter-BackendRoot -RequireEnv | Out-Null
try {
    $webId = Get-ComposeContainerId -Service "web"
    $isDevWeb = Test-DevWebActive -ContainerId $webId
    $tunnelId = Get-ComposeContainerId -Service "cloudflared"
    $isTunnelUp = Test-ContainerRunning -ContainerId $tunnelId

    if ($Rebuild) {
        Invoke-Compose -ComposeFile "compose.json" -Arguments @("build", "web")
        Invoke-Compose -ComposeFile "compose.json" -Profiles @("tunnel") -Arguments @("up", "-d", "--no-deps", "--remove-orphans", "web")
        if (-not $isTunnelUp) {
            Invoke-Compose -ComposeFile "compose.json" -Profiles @("tunnel") -Arguments @("up", "-d", "--no-deps", "cloudflared")
        }
    }
    elseif (-not $isDevWeb) {
        Invoke-Compose -ComposeFile "compose.json" -Profiles @("tunnel") -Arguments @("up", "-d", "--remove-orphans")
    }
    else {
        if (-not $isTunnelUp) {
            Invoke-Compose -ComposeFile "compose.json" -Profiles @("tunnel") -Arguments @("up", "-d", "--no-deps", "cloudflared")
        }
        if ($Restart) {
            Invoke-Compose -ComposeFile "compose.json" -Arguments @("restart", "web")
        }
    }

    if (-not $SkipMigrate -and $isDevWeb -and -not $Rebuild -and -not $Restart) {
        Invoke-Compose -ComposeFile "compose.json" -Arguments @("exec", "-T", "web", "python", "manage.py", "migrate", "--noinput")
    }

    if (-not (Wait-LocalSwaggerReady -TimeoutSeconds $WaitSeconds)) {
        Write-Host "Warning: local /swagger/ did not respond with HTTP 200 within ${WaitSeconds}s yet." -ForegroundColor Yellow
    }

    $url = Wait-QuickTunnelUrl -ComposeFile "compose.json" -Profiles @("tunnel") -WaitSeconds $WaitSeconds
    if (-not $url) {
        $url = "http://127.0.0.1:8000"
        Write-Host "Quick Tunnel URL not ready yet; using local URL." -ForegroundColor Yellow
    }

    Write-Host ""
    Write-Host "Live dev stack with Swagger is ready:" -ForegroundColor Green
    Write-Host "  Tunnel Base URL: $url" -ForegroundColor Yellow
    Write-Host "  Swagger UI:      $url/swagger/" -ForegroundColor Yellow
    Write-Host "  Local Swagger:   http://127.0.0.1:8000/swagger/"

    if (-not $NoBrowser) {
        Open-SwaggerUrl -BaseUrl $url
    }
}
finally {
    Pop-Location
}
