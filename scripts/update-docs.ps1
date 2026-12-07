<#
.SYNOPSIS
Regenerate and validate docs/schema.yaml and docs/schema.json from drf-spectacular.
#>
param(
    [switch]$DeployCheck
)

$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "_common.ps1")

Enter-BackendRoot -RequireEnv | Out-Null
try {
    $python = Get-ProjectPython

    & $python manage.py spectacular --fail-on-warn --validate --format openapi --file "docs\schema.yaml"
    if ($LASTEXITCODE -ne 0) {
        throw "Failed to generate/validate docs/schema.yaml (exit code $LASTEXITCODE)."
    }

    & $python manage.py spectacular --fail-on-warn --validate --format openapi-json --file "docs\schema.json"
    if ($LASTEXITCODE -ne 0) {
        throw "Failed to generate/validate docs/schema.json (exit code $LASTEXITCODE)."
    }

    & $python manage.py check
    if ($LASTEXITCODE -ne 0) {
        throw "Django system check failed (exit code $LASTEXITCODE)."
    }

    if ($DeployCheck) {
        $prevSettings = $env:DJANGO_SETTINGS_MODULE
        $env:DJANGO_SETTINGS_MODULE = "config.production"
        try {
            & $python manage.py check --deploy --fail-level WARNING
            if ($LASTEXITCODE -ne 0) {
                throw "Django deploy check failed (exit code $LASTEXITCODE)."
            }
        }
        finally {
            if ($null -eq $prevSettings) {
                Remove-Item Env:DJANGO_SETTINGS_MODULE -ErrorAction SilentlyContinue
            }
            else {
                $env:DJANGO_SETTINGS_MODULE = $prevSettings
            }
        }
    }

    Write-Host "Updated and validated docs/schema.yaml and docs/schema.json." -ForegroundColor Green
}
finally {
    Pop-Location
}
