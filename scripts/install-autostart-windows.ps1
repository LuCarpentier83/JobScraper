# Installe une tâche planifiée Windows pour lancer Docker Desktop + VIE Watch
# automatiquement à l'ouverture de session (sans droits administrateur requis).
# Usage :
#   powershell -ExecutionPolicy Bypass -File .\scripts\install-autostart-windows.ps1
#   powershell -ExecutionPolicy Bypass -File .\scripts\install-autostart-windows.ps1 -Https
param(
    [switch]$Https
)

$ErrorActionPreference = "Stop"
$ProjectDir = Split-Path -Parent $PSScriptRoot
$Script = Join-Path $ProjectDir "scripts\autostart-windows.ps1"
$TaskName = "VIE-Watch-Autostart"

$argList = "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$Script`""
if ($Https) {
    $argList += " -Https"
}

$action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument $argList -WorkingDirectory $ProjectDir
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable

Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings -Description "Démarre Docker Desktop et VIE Watch (docker compose up -d) à l'ouverture de session" -Force | Out-Null

Write-Host "Tâche Windows installée : $TaskName" -ForegroundColor Green
Write-Host "VIE Watch démarrera automatiquement à chaque ouverture de session Windows."
Write-Host "Journaux : $(Join-Path $ProjectDir 'data\autostart.log')"
