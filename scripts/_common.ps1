# Shared helper utilities for SugarCare backend operational scripts.

function Enter-BackendRoot {
    <#
    .SYNOPSIS
    Push the backend project root onto the location stack and verify .env when required.
    #>
    param(
        [switch]$RequireEnv
    )

    $backendRoot = Split-Path -Parent $PSScriptRoot
    Push-Location $backendRoot
    if ($RequireEnv -and -not (Test-Path (Join-Path $backendRoot ".env"))) {
        Pop-Location
        throw "Missing '.env' in '$backendRoot'. Copy '.env.example' to '.env' and configure it first."
    }
    return $backendRoot
}

function Invoke-Compose {
    <#
    .SYNOPSIS
    Run a Docker Compose command against the given compose file and fail on non-zero exit.
    #>
    param(
        [Parameter(Mandatory = $true)]
        [string]$ComposeFile,

        [Parameter(Mandatory = $true)]
        [string[]]$Arguments,

        [string[]]$Profiles = @()
    )

    $prefix = @("-f", $ComposeFile)
    foreach ($profile in $Profiles) {
        $prefix += @("--profile", $profile)
    }

    & docker compose @prefix @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "docker compose $($prefix -join ' ') $($Arguments -join ' ') failed with exit code $LASTEXITCODE."
    }
}

function Get-ProjectPython {
    <#
    .SYNOPSIS
    Return the local virtualenv Python executable if present, otherwise 'python'.
    #>
    $venvPython = Join-Path (Split-Path -Parent $PSScriptRoot) ".venv\Scripts\python.exe"
    if (Test-Path $venvPython) {
        return $venvPython
    }
    return "python"
}

function Get-QuickTunnelUrl {
    <#
    .SYNOPSIS
    Extract the latest Cloudflare Quick Tunnel HTTPS URL from cloudflared container logs.
    #>
    param(
        [string]$ComposeFile = "compose.prod.json",
        [string[]]$Profiles = @()
    )

    $prefix = @("-f", $ComposeFile)
    foreach ($profile in $Profiles) {
        $prefix += @("--profile", $profile)
    }

    $prevEap = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        $logs = (& docker compose @prefix logs --no-color cloudflared 2>&1) | Out-String
        $exitCode = $LASTEXITCODE
    }
    finally {
        $ErrorActionPreference = $prevEap
    }

    if ($exitCode -ne 0 -or -not $logs) {
        return $null
    }

    $matches = [regex]::Matches($logs, "https://[a-z0-9-]+\.trycloudflare\.com")
    if ($matches.Count -eq 0) {
        return $null
    }
    return $matches[$matches.Count - 1].Value
}

function Wait-QuickTunnelUrl {
    <#
    .SYNOPSIS
    Poll cloudflared logs up to WaitSeconds until a Quick Tunnel URL appears.
    #>
    param(
        [string]$ComposeFile = "compose.prod.json",
        [string[]]$Profiles = @(),
        [int]$WaitSeconds = 25
    )

    $url = Get-QuickTunnelUrl -ComposeFile $ComposeFile -Profiles $Profiles
    if ($url) {
        return $url
    }

    Write-Host "Waiting for Cloudflare Quick Tunnel URL..." -ForegroundColor Cyan
    $deadline = (Get-Date).AddSeconds($WaitSeconds)
    while ((Get-Date) -lt $deadline) {
        Start-Sleep -Seconds 2
        $url = Get-QuickTunnelUrl -ComposeFile $ComposeFile -Profiles $Profiles
        if ($url) {
            return $url
        }
    }
    return $null
}

function Open-SwaggerUrl {
    <#
    .SYNOPSIS
    Open the Swagger UI URL in the default browser.
    #>
    param(
        [Parameter(Mandatory = $true)]
        [string]$BaseUrl
    )

    $swaggerUrl = "$($BaseUrl.TrimEnd('/'))/swagger/"
    Write-Host "Opening Swagger UI: $swaggerUrl" -ForegroundColor Cyan
    Start-Process $swaggerUrl
}
