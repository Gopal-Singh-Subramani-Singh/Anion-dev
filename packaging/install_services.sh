#!/usr/bin/env bash
set -e

SERVICE_DIR="$HOME/.config/systemd/user"
BIN_DIR="$HOME/.local/bin"
mkdir -p "$SERVICE_DIR" "$BIN_DIR"

# Provide lightweight wrappers to simulate the installed CLI
cat << 'EOF' > "$BIN_DIR/aniond"
#!/usr/bin/env bash
export PYTHONPATH="$HOME/anion/system"
exec "$HOME/anion/system/.venv/bin/python3" "$HOME/anion/system/aniond.py" "$@"
EOF

cat << 'EOF' > "$BIN_DIR/anion-http-bridge"
#!/usr/bin/env bash
export PYTHONPATH="$HOME/anion/system"
exec "$HOME/anion/system/.venv/bin/python3" "$HOME/anion/system/anion_http_bridge.py" "$@"
EOF

chmod +x "$BIN_DIR/aniond" "$BIN_DIR/anion-http-bridge"

cat << 'EOF' > "$SERVICE_DIR/aniond.service"
[Unit]
Description=Anion Core Daemon
After=network.target

[Service]
ExecStart=%h/.local/bin/aniond
Restart=always
Environment="ANION_HOME=%h/.local/share/anion"

[Install]
WantedBy=default.target
EOF

cat << 'EOF' > "$SERVICE_DIR/anion-http-bridge.service"
[Unit]
Description=Anion HTTP Bridge
After=aniond.service

[Service]
ExecStart=%h/.local/bin/anion-http-bridge
Restart=always
Environment="ANION_HOME=%h/.local/share/anion"

[Install]
WantedBy=default.target
EOF

# Other optional services could go here.

systemctl --user daemon-reload
systemctl --user enable --now aniond.service 2>/dev/null || true
systemctl --user enable --now anion-http-bridge.service 2>/dev/null || true

echo "Anion services installed."
