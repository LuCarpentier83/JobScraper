# Lance Docker Desktop si besoin, attend que le moteur Docker réponde,
# puis démarre VIE Watch via `docker compose up -d`.
param(
    [switch]$Https
)

$ErrorActionPreference = "Continue"
$ProjectDir = Split-Path -Parent $PSScriptRoot
$DataDir = Join-Path $ProjectDir "data"
$LogFile = Join-Path $DataDir "autostart.log"

New-Item -ItemType Directory -Force -Path $DataDir | Out-Null
Set-Location $ProjectDir

function Write-Log([string]$Message) {
    $ts = Get-Date -Format "yyyy-MM-dd HH:mm:ss"
    Add-Content -Path $LogFile -Value "[$ts] $Message" -Encoding UTF8
}

if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
    Write-Log "ERREUR : commande 'docker' introuvable dans le PATH."
    exit 1
}

docker info *> $null
if ($LASTEXITCODE -ne 0) {
    $dockerExe = Join-Path $env:ProgramFiles "Docker\Docker\Docker Desktop.exe"
    if (Test-Path $dockerExe) {
        Write-Log "Démarrage de Docker Desktop…"
        Start-Process -FilePath $dockerExe
    } else {
        Write-Log "Docker n'est pas encore prêt ; attente du démon…"
    }

    $ready = $false
    for ($i = 0; $i -lt 60; $i++) {
        Start-Sleep -Seconds 3
        docker info *> $null
        if ($LASTEXITCODE -eq 0) {
            $ready = $true
            break
        }
    }

    if (-not $ready) {
        Write-Log "ERREUR : Docker n'a pas répondu au bout de 3 minutes."
        exit 1
    }
}

if ($Https) {
    Write-Log "Lancement de VIE Watch : docker compose --profile https up -d"
    docker compose --profile https up -d 2>&1 | ForEach-Object { Write-Log "$_" }
} else {
    Write-Log "Lancement de VIE Watch : docker compose up -d"
    docker compose up -d 2>&1 | ForEach-Object { Write-Log "$_" }
}

if ($LASTEXITCODE -eq 0) {
    Write-Log "VIE Watch démarré."
} else {
    Write-Log "ERREUR : docker compose a quitté avec le code $LASTEXITCODE."
    exit $LASTEXITCODE
}
