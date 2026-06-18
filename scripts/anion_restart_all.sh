#!/usr/bin/env bash
# Anion "Nuclear" Restart Script
# This forcefully kills all running Anion services and re-starts the entire suite natively.
# Works in both dev (repo checkout) and installed (.deb at /opt/Anion) contexts.

echo "🛑 Stopping all Anion systemd services (if any)..."
systemctl --user stop anion.target anion-ui.target aniond anion-http-bridge anion-fuse anion-agentd anion-semantic anion-search anion-ct 2>/dev/null || true

echo "🧹 Terminating any lingering Anion python processes..."
pkill -f "aniond.py" || true
pkill -f "anion_http_bridge.py" || true
pkill -f "anion_fuse.py" || true
pkill -f "anion_agentd.py" || true
pkill -f "anion_ct.py" || true
pkill -f "anion_semantic.py" || true
pkill -f "anion_fs_watch.py" || true
pkill -f "anion_search_dbus.py" || true
pkill -f "anion_ctx.py" || true
pkill -f "anion_workspace.py" || true
pkill -f "anion_triage.py" || true
pkill -f "anion_intent.py" || true
pkill -f "anion_coordinator.py" || true
pkill -f "anion_devices.py" || true
pkill -f "anion_clipboard_sync.py" || true
pkill -f "anion_snapshots.py" || true
pkill -f "anion_memory.py" || true
pkill -f "anion_assistant.py" || true
pkill -f "anion_graph.py" || true
pkill -f "anion_sync.py" || true
pkill -f "anion_qos.py" || true
pkill -f "anion_awareness.py" || true
pkill -f "anion_embed.py" || true
pkill -f "anion_extract.py" || true
# Also kill .pyc variants (installed system)
pkill -f "aniond.pyc" || true
pkill -f "anion_http_bridge.pyc" || true
pkill -f "anion_fuse.pyc" || true
pkill -f "anion_agentd.pyc" || true
pkill -f "anion_ct.pyc" || true
pkill -f "anion_semantic.pyc" || true
pkill -f "anion_fs_watch.pyc" || true
pkill -f "anion_search_dbus.pyc" || true
pkill -f "anion_ctx.pyc" || true
pkill -f "anion_workspace.pyc" || true
pkill -f "anion_triage.pyc" || true
pkill -f "anion_intent.pyc" || true
pkill -f "anion_coordinator.pyc" || true
pkill -f "anion_devices.pyc" || true
pkill -f "anion_clipboard_sync.pyc" || true
pkill -f "anion_snapshots.pyc" || true
pkill -f "anion_memory.pyc" || true
pkill -f "anion_assistant.pyc" || true
pkill -f "anion_graph.pyc" || true
pkill -f "anion_sync.pyc" || true
pkill -f "anion_qos.pyc" || true
pkill -f "anion_awareness.pyc" || true
pkill -f "anion_embed.pyc" || true
pkill -f "anion_extract.pyc" || true
sleep 1

# Resolve paths — auto-detect dev vs installed
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [ -d "$SCRIPT_DIR/system" ]; then
    # Dev mode: script is in repo root, system/ is a sibling
    BASE_DIR="$SCRIPT_DIR/system"
elif [ -d "/opt/Anion/system" ]; then
    # Installed mode: /opt/Anion/system
    BASE_DIR="/opt/Anion/system"
else
    echo "❌ Cannot find Anion system directory. Aborting."
    exit 1
fi

VENV_PYTHON="$BASE_DIR/.venv/bin/python3"
# Determine the python file extension (.py for dev, .pyc for installed)
if [ -f "$BASE_DIR/aniond.py" ]; then
    EXT=".py"
else
    EXT=".pyc"
fi

LOG_DIR="$HOME/.anion/logs"
mkdir -p "$LOG_DIR"

echo "🚀 Starting Anion Core Services from $BASE_DIR (ext: $EXT)..."

export PYTHONPATH="$BASE_DIR"

# Ensure required directories exist
mkdir -p "$HOME/.anion/sync" "$HOME/.anion/context" "$HOME/semantic"

# 1. Start HTTP Bridge
echo " -> Starting HTTP Bridge..."
nohup "$VENV_PYTHON" "$BASE_DIR/anion_http_bridge${EXT}" > "$LOG_DIR/bridge.log" 2>&1 &

# 2. Start Main Daemon
echo " -> Starting Core Daemon..."
nohup "$VENV_PYTHON" "$BASE_DIR/aniond${EXT}" > "$LOG_DIR/aniond.log" 2>&1 &

# 3. Start Agent/Cross-Device DBus Transport
echo " -> Starting Cross-Device Transport..."
nohup "$VENV_PYTHON" "$BASE_DIR/anion_agentd${EXT}" > /dev/null 2>&1 &
sleep 1
# Ensure cross-device transport channel is enabled
"$VENV_PYTHON" "$BASE_DIR/anion_sync_cli${EXT}" enable cross_device > /dev/null 2>&1 || true

# 4. Start Semantic FUSE
echo " -> Starting Semantic FUSE Mount..."
# Unmount stale FUSE mounts first
fusermount -u "$HOME/semantic" 2>/dev/null || true
nohup "$VENV_PYTHON" "$BASE_DIR/anion_fuse${EXT}" "$HOME/semantic" > /dev/null 2>&1 &

# 6. Start Semantic Engine (Phase 6)
echo " -> Starting Semantic Indexer, Extractor, and Embedder..."
nohup "$VENV_PYTHON" "$BASE_DIR/anion_semantic${EXT}" > /dev/null 2>&1 &
nohup "$VENV_PYTHON" "$BASE_DIR/anion_extract${EXT}" > /dev/null 2>&1 &
nohup "$VENV_PYTHON" "$BASE_DIR/anion_embed${EXT}" > /dev/null 2>&1 &

# 6b. Start File Watcher (Phase 12)
echo " -> Starting FS Watcher..."
nohup "$VENV_PYTHON" "$BASE_DIR/anion_fs_watch${EXT}" > /dev/null 2>&1 &

# 7. Start D-Bus Microservices (Phase 8A)
echo " -> Starting D-Bus Microservices (Workspace, Triage, Intent, etc.)..."
nohup "$VENV_PYTHON" "$BASE_DIR/anion_search_dbus${EXT}" > /dev/null 2>&1 &
nohup "$VENV_PYTHON" "$BASE_DIR/anion_workspace${EXT}" > /dev/null 2>&1 &
nohup "$VENV_PYTHON" "$BASE_DIR/anion_triage${EXT}" > /dev/null 2>&1 &
nohup "$VENV_PYTHON" "$BASE_DIR/anion_intent${EXT}" > /dev/null 2>&1 &
nohup "$VENV_PYTHON" "$BASE_DIR/anion_coordinator${EXT}" > /dev/null 2>&1 &
nohup "$VENV_PYTHON" "$BASE_DIR/anion_devices${EXT}" > /dev/null 2>&1 &
nohup "$VENV_PYTHON" "$BASE_DIR/anion_clipboard_sync${EXT}" > /dev/null 2>&1 &
nohup "$VENV_PYTHON" "$BASE_DIR/anion_snapshots${EXT}" > /dev/null 2>&1 &
nohup "$VENV_PYTHON" "$BASE_DIR/anion_memory${EXT}" > /dev/null 2>&1 &
nohup "$VENV_PYTHON" "$BASE_DIR/anion_assistant${EXT}" > /dev/null 2>&1 &
nohup "$VENV_PYTHON" "$BASE_DIR/anion_graph${EXT}" > /dev/null 2>&1 &
nohup "$VENV_PYTHON" "$BASE_DIR/anion_sync${EXT}" > /dev/null 2>&1 &
nohup "$VENV_PYTHON" "$BASE_DIR/anion_qos${EXT}" > /dev/null 2>&1 &
nohup "$VENV_PYTHON" "$BASE_DIR/anion_awareness${EXT}" > /dev/null 2>&1 &

# 8. Start Extended Context Engine
echo " -> Starting Extended Context Engine..."
nohup "$VENV_PYTHON" "$BASE_DIR/anion_ctx${EXT}" > "$LOG_DIR/anion_ctx.log" 2>&1 &

# 9. Fix permissions for terminal
if [ -f "$BASE_DIR/anion_terminal1${EXT}" ]; then
    chmod +x "$BASE_DIR/anion_terminal1${EXT}"
fi

echo ""
echo "✅ All Anion services have been forcefully restarted and are running in the background!"
echo "   Logs: $LOG_DIR/"
echo "   Run 'anion doctor' to verify health."
