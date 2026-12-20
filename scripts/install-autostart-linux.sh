#!/usr/bin/env bash
# Installe un service systemd (Linux) pour démarrer VIE Watch automatiquement au boot.
# Usage :
#   sudo ./scripts/install-autostart-linux.sh          # mode normal
#   sudo ./scripts/install-autostart-linux.sh --https  # avec le profil Caddy HTTPS
set -euo pipefail

if [ "$(uname -s)" != "Linux" ]; then
  echo "Ce script est prévu pour Linux (systemd). Sur macOS, utilise scripts/install-autostart-mac.sh." >&2
  exit 1
fi

if [ "$(id -u)" -ne 0 ]; then
  echo "Lance ce script avec sudo : sudo $0 $*" >&2
  exit 1
fi

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DOCKER_BIN="$(command -v docker || true)"
if [ -z "$DOCKER_BIN" ]; then
  echo "ERREUR : commande 'docker' introuvable." >&2
  exit 1
fi

PROFILE_ARGS=""
if [ "${1:-}" = "--https" ]; then
  PROFILE_ARGS="--profile https "
fi

UNIT="/etc/systemd/system/vie-watch.service"
cat > "$UNIT" <<EOF
[Unit]
Description=VIE Watch (Docker Compose)
Requires=docker.service
After=docker.service network-online.target
Wants=network-online.target

[Service]
Type=oneshot
RemainAfterExit=yes
WorkingDirectory=${PROJECT_DIR}
ExecStart=${DOCKER_BIN} compose ${PROFILE_ARGS}up -d
ExecStop=${DOCKER_BIN} compose ${PROFILE_ARGS}stop
TimeoutStartSec=180

[Install]
WantedBy=multi-user.target
EOF

systemctl daemon-reload
systemctl enable --now vie-watch.service

echo "Service systemd installé et activé : $UNIT"
echo "Statut : sudo systemctl status vie-watch.service"
