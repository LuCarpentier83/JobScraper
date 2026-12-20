# Supprime la tâche planifiée Windows de démarrage automatique de VIE Watch.
$ErrorActionPreference = "Stop"
$TaskName = "VIE-Watch-Autostart"

if (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue) {
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
    Write-Host "Tâche Windows supprimée : $TaskName" -ForegroundColor Green
} else {
    Write-Host "Aucune tâche '$TaskName' trouvée."
}
