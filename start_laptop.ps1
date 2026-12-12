# Dr. H3-A1TH game server + dashboard on a Windows laptop (PowerShell).
#   powershell -ExecutionPolicy Bypass -File .\start_laptop.ps1
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
if (-not (Test-Path .\.venv\Scripts\python.exe)) {
    py -3 -m venv .venv
    .\.venv\Scripts\python.exe -m pip install -q --upgrade pip
    .\.venv\Scripts\python.exe -m pip install -q -r requirements-laptop.txt
}
Write-Host ""
Write-Host "Laptop addresses the Pi and robot can use:" -ForegroundColor Cyan
Get-NetIPAddress -AddressFamily IPv4 | Where-Object { $_.IPAddress -notlike "127.*" -and $_.IPAddress -notlike "169.254.*" } |
    ForEach-Object { Write-Host ("  {0,-16} {1}" -f $_.IPAddress, $_.InterfaceAlias) }
Write-Host "Dashboard on this laptop: http://localhost:8090" -ForegroundColor Green
Write-Host ""
.\.venv\Scripts\python.exe -m game.server
