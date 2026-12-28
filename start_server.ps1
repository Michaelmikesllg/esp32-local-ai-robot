$ErrorActionPreference = "Continue"
$ServerDir = Join-Path $PSScriptRoot "server"
Set-Location $ServerDir
Write-Host "Starting XiaoMai Local AI Server on http://127.0.0.1:8000 ..." -ForegroundColor Cyan
python main.py
