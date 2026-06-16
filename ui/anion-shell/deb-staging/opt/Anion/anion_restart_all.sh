#!/usr/bin/env bash
# Anion "Nuclear" Restart Script
# This forcefully kills all running Anion services and re-starts the entire suite natively.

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
pkill -f "anion_search.py" || true
sleep 1

# Resolve paths
if [ -d "/opt/Anion/system" ]; then
    BASE_DIR="/opt/Anion/system"
else
    BASE_DIR="$(pwd)/system"
fi
VENV_PYTHON="$BASE_DIR/.venv/bin/python3"

echo "🚀 Starting Anion Core Services from $BASE_DIR..."

export PYTHONPATH="$BASE_DIR"

# 1. Start HTTP Bridge
echo " -> Starting HTTP Bridge..."
nohup "$VENV_PYTHON" "$BASE_DIR/anion_http_bridge.py" > /home/aniondev/anion/bridge.log 2>&1 &

# 2. Start Main Daemon
echo " -> Starting Core Daemon..."
nohup "$VENV_PYTHON" "$BASE_DIR/aniond.py" > /dev/null 2>&1 &

# 3. Start Agent/Cross-Device DBus Transport
echo " -> Starting Cross-Device Transport..."
nohup "$VENV_PYTHON" "$BASE_DIR/anion_agentd.py" > /dev/null 2>&1 &
sleep 1
# Ensure cross-device transport channel is enabled
"$VENV_PYTHON" "$BASE_DIR/anion_sync_cli.py" enable cross_device > /dev/null 2>&1 || true

# 4. Start Semantic FUSE
echo " -> Starting Semantic FUSE Mount..."
nohup "$VENV_PYTHON" "$BASE_DIR/anion_fuse.py" > /dev/null 2>&1 &

# 5. Start Semantic Indexer (Thread Engine)
echo " -> Starting Semantic Indexer..."
nohup "$VENV_PYTHON" "$BASE_DIR/anion_semantic.py" > /dev/null 2>&1 &

# 6. Start FS Watcher
echo " -> Starting FS Watcher..."
nohup "$VENV_PYTHON" "$BASE_DIR/anion_fs_watch.py" > /dev/null 2>&1 &

# 7. Fix permissions for terminal
if [ -f "$BASE_DIR/anion_terminal1.py" ]; then
    chmod +x "$BASE_DIR/anion_terminal1.py"
fi

echo ""
echo "✅ All Anion services have been forcefully restarted and are running in the background!"
echo "You can safely close this terminal. Run 'anion doctor' to verify health."
