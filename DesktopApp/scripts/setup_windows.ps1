$ErrorActionPreference = "Stop"
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$AppDir = Split-Path -Parent $ScriptDir
Set-Location $AppDir

Write-Host "[Virtual Mic] Setting up Python virtual environment on Windows..."
if (-not (Test-Path ".venv")) {
    python -m venv .venv
}

& ".venv\Scripts\python.exe" -m pip install --upgrade pip
& ".venv\Scripts\python.exe" -m pip install -r requirements.txt

Write-Host ""
Write-Host "Setup complete!"
Write-Host "Reminder: Install VB-CABLE (https://vb-audio.com/Cable/) and select 'CABLE Input' in Virtual Mic Settings."
Write-Host "Then run: scripts\install_autostart_windows.ps1"
