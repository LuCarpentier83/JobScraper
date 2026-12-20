#!/usr/bin/env bash
# Installe un LaunchAgent macOS pour lancer automatiquement Docker + VIE Watch au démarrage de la session.
# Usage :
#   ./scripts/install-autostart-mac.sh          # mode normal (localhost / Tailscale)
#   ./scripts/install-autostart-mac.sh --https  # avec le profil Caddy HTTPS
set -euo pipefail

if [ "$(uname -s)" != "Darwin" ]; then
  echo "Ce script est prévu pour macOS (LaunchAgent). Sur Linux, utilise scripts/install-autostart-linux.sh." >&2
  exit 1
fi

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SCRIPT="$PROJECT_DIR/scripts/autostart-mac.sh"
LABEL="fr.viewatch.autostart"
PLIST="$HOME/Library/LaunchAgents/${LABEL}.plist"
LOG_FILE="$PROJECT_DIR/data/autostart.log"
UID_NUM="$(id -u)"

chmod +x "$SCRIPT"
mkdir -p "$HOME/Library/LaunchAgents" "$PROJECT_DIR/data"

EXTRA_ARG=""
if [ "${1:-}" = "--https" ]; then
  EXTRA_ARG=$'\n    <string>--https</string>'
fi

cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>${LABEL}</string>
  <key>ProgramArguments</key>
  <array>
    <string>/bin/bash</string>
    <string>${SCRIPT}</string>${EXTRA_ARG}
  </array>
  <key>WorkingDirectory</key>
  <string>${PROJECT_DIR}</string>
  <key>RunAtLoad</key>
  <true/>
  <key>StandardOutPath</key>
  <string>${LOG_FILE}</string>
  <key>StandardErrorPath</key>
  <string>${LOG_FILE}</string>
</dict>
</plist>
EOF

# Recharge proprement le service (remplace une éventuelle installation précédente)
launchctl bootout "gui/${UID_NUM}" "$PLIST" 2>/dev/null || true
launchctl bootstrap "gui/${UID_NUM}" "$PLIST"

echo "Service macOS installé : $PLIST"
echo "VIE Watch se lancera automatiquement à chaque démarrage."
echo "Journaux : $LOG_FILE"
