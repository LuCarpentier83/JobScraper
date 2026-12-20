#!/usr/bin/env bash
# Supprime le LaunchAgent macOS de démarrage automatique de VIE Watch.
set -euo pipefail

LABEL="fr.viewatch.autostart"
PLIST="$HOME/Library/LaunchAgents/${LABEL}.plist"
UID_NUM="$(id -u)"

launchctl bootout "gui/${UID_NUM}" "$PLIST" 2>/dev/null || true
rm -f "$PLIST"

echo "Service macOS supprimé ($PLIST)."
