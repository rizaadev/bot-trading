<#
.SYNOPSIS
Registers a 24x7 Windows Scheduled Task ("Octaviq-TradingBot") so Octaviq starts automatically
at Windows startup/logon and restarts automatically on crash without a visible terminal window.
#>

$ErrorActionPreference = "Stop"

$TaskName = "Octaviq-TradingBot"
$ProjectRoot = Split-Path -Parent $PSScriptRoot
$PythonExe = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $PythonExe)) {
    throw "Python virtualenv tidak ditemukan di: $PythonExe"
}

$Action = New-ScheduledTaskAction `
    -Execute $PythonExe `
    -Argument "-m bot.main" `
    -WorkingDirectory $ProjectRoot

$TriggerLogon = New-ScheduledTaskTrigger -AtLogOn
$Settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -StartWhenAvailable `
    -RestartCount 5 `
    -RestartInterval (New-TimeSpan -Minutes 1) `
    -ExecutionTimeLimit (New-TimeSpan -Days 3650)

$Principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive -RunLevel Limited

Register-ScheduledTask `
    -TaskName $TaskName `
    -Action $Action `
    -Trigger $TriggerLogon `
    -Settings $Settings `
    -Principal $Principal `
    -Description "Octaviq v7.1 24x7 Crypto Trading Terminal Server" `
    -Force | Out-Null

Write-Host "Scheduled Task '$TaskName' berhasil didaftarkan untuk $ProjectRoot." -ForegroundColor Green
Write-Host "Untuk menjalankan sekarang: Start-ScheduledTask -TaskName '$TaskName'" -ForegroundColor Cyan
