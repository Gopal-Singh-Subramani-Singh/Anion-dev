#!/usr/bin/env bash
set -e

SERVICE_DIR="$HOME/.config/systemd/user"

systemctl --user stop anion-http-bridge.service 2>/dev/null || true
systemctl --user disable anion-http-bridge.service 2>/dev/null || true

systemctl --user stop aniond.service 2>/dev/null || true
systemctl --user disable aniond.service 2>/dev/null || true

rm -f "$SERVICE_DIR/aniond.service"
rm -f "$SERVICE_DIR/anion-http-bridge.service"

systemctl --user daemon-reload
echo "Anion services uninstalled."
