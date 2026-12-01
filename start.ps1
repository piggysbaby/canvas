$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

$pythonExe = $null
if (Get-Command python -ErrorAction SilentlyContinue) {
    $pythonExe = "python"
} elseif (Test-Path "$env:LOCALAPPDATA\Python\pythoncore-3.15-64\python.exe") {
    $pythonExe = "$env:LOCALAPPDATA\Python\pythoncore-3.15-64\python.exe"
} else {
    Write-Error "Python was not found. Please install Python 3.10+."
    exit 1
}

Write-Host "Starting Canvas Tracker using $pythonExe..."
& $pythonExe server.py
