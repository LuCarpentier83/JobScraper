#!/usr/bin/env bash
# Lance Docker (OrbStack ou Docker Desktop) si besoin, attend qu'il soit prêt,
# puis démarre VIE Watch via `docker compose up -d`.
set -euo pipefail

export PATH="/opt/homebrew/bin:/usr/local/bin:/Applications/Docker.app/Contents/Resources/bin:${HOME}/.orbstack/bin:/usr/bin:/bin:/usr/sbin:/sbin:${PATH:-}"

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$PROJECT_DIR"

log() {
  printf '[%s] %s\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$*"
}

if ! command -v docker >/dev/null 2>&1; then
  log "ERREUR : commande 'docker' introuvable dans le PATH ($PATH)."
  exit 1
fi

if ! docker info >/dev/null 2>&1; then
  if [ -d "/Applications/OrbStack.app" ]; then
    log "Démarrage d'OrbStack en arrière-plan…"
    open -g -a OrbStack || true
  elif [ -d "/Applications/Docker.app" ]; then
    log "Démarrage de Docker Desktop en arrière-plan…"
    open -g -a Docker || true
  else
    log "Docker n'est pas encore prêt ; attente du démon…"
  fi

  # Attente jusqu'à 3 minutes que le moteur Docker réponde
  ready=0
  for _ in $(seq 1 60); do
    if docker info >/dev/null 2>&1; then
      ready=1
      break
    fi
    sleep 3
  done

  if [ "$ready" -ne 1 ]; then
    log "ERREUR : Docker n'a pas répondu au bout de 3 minutes."
    exit 1
  fi
fi

COMPOSE_ARGS=(up -d)
if [ "${1:-}" = "--https" ]; then
  COMPOSE_ARGS=(--profile https up -d)
fi

log "Lancement de VIE Watch : docker compose ${COMPOSE_ARGS[*]}"
docker compose "${COMPOSE_ARGS[@]}"
log "VIE Watch démarré."
