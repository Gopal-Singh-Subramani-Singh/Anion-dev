#!/bin/bash
set -e

SERVICE_DIR="$HOME/.config/systemd/user"
mkdir -p "$SERVICE_DIR"

VENV_PYTHON="$HOME/anion/system/.venv/bin/python3"
WORKING_DIR="$HOME/anion/system"

# List of all Anion python services
SERVICES=(
    "aniond:Anion Daemon"
    "anion_ct:Anion Context Tracker"
    "anion_agentd:Anion Background Agent"
    "anion_search_dbus:Anion DBus Search Service"
    "anion_intent:Anion Intent Engine"
    "anion_assistant:Anion Assistant Layer"
    "anion_memory:Anion Memory Service"
    "anion_devices:Anion Devices Service"
    "anion_clipboard_sync:Anion Clipboard Sync"
    "anion_coordinator:Anion Execution Coordinator"
    "anion_ctx:Anion Context Snapshot Service"
    "anion_workspace:Anion Workspace Engine"
    "anion_sync:Anion Device Sync Service"
    "anion_qos:Anion QoS Orchestrator"
    "anion_snapshots:Anion Snapshot Manager"
    "anion_fs:Anion Semantic Filesystem"
    "anion_fs_watch:Anion FS Watchdog"
    "anion_semantic:Anion Semantic Indexer"
    "anion_awareness:Anion Awareness Engine"
)

# 1. Create the master target
cat << 'EOF' > "$SERVICE_DIR/anion.target"
[Unit]
Description=Anion OS Core Services
Requires=default.target
After=default.target

[Install]
WantedBy=default.target
EOF

# 2. Generate aniond with special restart=always + boot startup
cat << EOF > "$SERVICE_DIR/aniond.service"
[Unit]
Description=Anion AI OS Daemon
After=network.target
Before=anion.target

[Service]
Type=simple
WorkingDirectory=${WORKING_DIR}
ExecStart=${VENV_PYTHON} ${WORKING_DIR}/aniond.py
Restart=always
RestartSec=2
Environment=PYTHONUNBUFFERED=1

# Phase B: Crash recovery hardening
WatchdogSec=60
StartLimitIntervalSec=300
StartLimitBurst=10

[Install]
WantedBy=anion.target default.target
EOF

# 3. Generate other Python services
for entry in "${SERVICES[@]}"; do
    filename="${entry%%:*}"
    desc="${entry##*:}"

    # Skip aniond (already generated above with special config)
    if [ "$filename" = "aniond" ]; then
        continue
    fi

    cat << EOF > "$SERVICE_DIR/${filename}.service"
[Unit]
Description=${desc}
PartOf=anion.target
After=aniond.service

[Service]
Type=simple
WorkingDirectory=${WORKING_DIR}
ExecStart=${VENV_PYTHON} ${WORKING_DIR}/${filename}.py
Restart=on-failure
RestartSec=3
Environment=PYTHONUNBUFFERED=1

[Install]
WantedBy=anion.target
EOF
done

# 4. Create Ollama service (if Ollama is installed locally in /usr/local/bin or similar)
OLLAMA_BIN=$(which ollama || echo "/usr/local/bin/ollama")
cat << EOF > "$SERVICE_DIR/ollama.service"
[Unit]
Description=Ollama AI Runtime
PartOf=anion.target

[Service]
Type=simple
ExecStart=${OLLAMA_BIN} serve
Restart=always
RestartSec=3
Environment=OLLAMA_HOST=127.0.0.1:11434

[Install]
WantedBy=anion.target
EOF

# 5. Phase B: Create suspend/resume recovery service
cat << EOF > "$SERVICE_DIR/anion-resume.service"
[Unit]
Description=Anion Suspend/Resume Recovery
After=suspend.target hibernate.target hybrid-sleep.target

[Service]
Type=oneshot
ExecStart=${VENV_PYTHON} -c "
import socket, json, os
sock_path = os.path.expanduser('~/.anion/aniond.sock')
try:
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.connect(sock_path)
    req = json.dumps({'op': 'log_event', 'payload': {'source': 'system', 'event': 'suspend_resume', 'meta': {'trigger': 'systemd'}}})
    s.sendall(req.encode())
    s.recv(4096)
    s.close()
except: pass
"

[Install]
WantedBy=suspend.target hibernate.target hybrid-sleep.target
EOF

# 6. Reload and enable
systemctl --user daemon-reload
systemctl --user enable anion.target ollama.service aniond.service anion-resume.service

for entry in "${SERVICES[@]}"; do
    filename="${entry%%:*}"
    systemctl --user enable "${filename}.service"
done

echo ""
echo "═══════════════════════════════════════════════════════════"
echo "  Anion OS — Phase B: System Services Configured"
echo "═══════════════════════════════════════════════════════════"
echo ""
echo "  Services generated and enabled!"
echo ""
echo "  aniond.service:        Restart=always, boot startup"
echo "  anion_awareness.service: Live system monitoring"
echo "  anion-resume.service:  Suspend/resume recovery"
echo ""
echo "  To start everything now:"
echo "    systemctl --user start anion.target"
echo ""
echo "  To check status:"
echo "    systemctl --user status anion.target"
echo "    systemctl --user status aniond.service"
echo ""
echo "═══════════════════════════════════════════════════════════"
