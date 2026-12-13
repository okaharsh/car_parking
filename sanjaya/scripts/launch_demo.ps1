# SANJAYA Foreground Competition Demo Launcher
$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent $PSScriptRoot
$PyExe = Join-Path $Root ".venv\Scripts\python.exe"

if (-not (Test-Path $PyExe)) {
    throw "Virtual environment Python not found at $PyExe"
}

& $PyExe (Join-Path $PSScriptRoot "check_demo_env.py")
if ($LASTEXITCODE -ne 0) {
    exit $LASTEXITCODE
}

if (-not $env:SANJAYA_HOST) { $env:SANJAYA_HOST = "127.0.0.1" }
if (-not $env:SANJAYA_PORT) { $env:SANJAYA_PORT = "8765" }

Write-Host "Starting SANJAYA Mission Control on http://$($env:SANJAYA_HOST):$($env:SANJAYA_PORT)/frontend/"
& $PyExe -m backend.main
exit $LASTEXITCODE
