#!/bin/bash
# ═══════════════════════════════════════════════════════
# run_anion_tauri.sh — Phase T: Launch Script
#
# Starts the full Anion Tauri stack:
#   1. aniond (Python daemon) — if not already running
#   2. anion_http_bridge (HTTP bridge) — for Tauri frontend
#   3. Tauri dev server (or just the Vite frontend for dev)
#
# Usage:
#   ./run_anion_tauri.sh          # Start everything
#   ./run_anion_tauri.sh bridge   # Start bridge only
#   ./run_anion_tauri.sh dev      # Start Vite dev server only
#   ./run_anion_tauri.sh stop     # Stop bridge + daemon
# ═══════════════════════════════════════════════════════

set -e

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
SYSTEM_DIR="$SCRIPT_DIR"
UI_DIR="$SCRIPT_DIR/../ui/anion-shell"
SOCK="$HOME/.anion/aniond.sock"
BRIDGE_PID_FILE="$HOME/.anion/bridge.pid"
DAEMON_PID_FILE="$HOME/.anion/aniond.pid"

# NVM setup
export NVM_DIR="$HOME/.nvm"
[ -s "$NVM_DIR/nvm.sh" ] && . "$NVM_DIR/nvm.sh"

# Cargo/Rust setup
[ -f "$HOME/.cargo/env" ] && . "$HOME/.cargo/env"

# Colors
GREEN="\033[92m"
BLUE="\033[94m"
YELLOW="\033[93m"
RED="\033[91m"
BOLD="\033[1m"
RESET="\033[0m"

log() { echo -e "  ${BLUE}▸${RESET} $1"; }
ok()  { echo -e "  ${GREEN}✓${RESET} $1"; }
warn(){ echo -e "  ${YELLOW}⚠${RESET} $1"; }
err() { echo -e "  ${RED}✗${RESET} $1"; }

check_daemon() {
    if [ -S "$SOCK" ]; then
        # Test if socket is actually accepting connections
        python3 -c "
import socket, sys
s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
s.settimeout(1)
try:
    s.connect('$SOCK')
    s.close()
    sys.exit(0)
except:
    sys.exit(1)
" 2>/dev/null
        return $?
    fi
    return 1
}

start_daemon() {
    if check_daemon; then
        ok "Daemon already running (socket: $SOCK)"
        return
    fi

    log "Starting aniond daemon..."
    mkdir -p "$HOME/.anion/context"
    cd "$SYSTEM_DIR"
    python3 aniond.py &
    DAEMON_PID=$!
    echo $DAEMON_PID > "$DAEMON_PID_FILE"

    # Wait for socket
    for i in $(seq 1 30); do
        if check_daemon; then
            ok "Daemon started (PID: $DAEMON_PID)"
            return
        fi
        sleep 0.5
    done
    err "Daemon failed to start in time"
}

start_bridge() {
    # Check if bridge is already running
    if [ -f "$BRIDGE_PID_FILE" ]; then
        OLD_PID=$(cat "$BRIDGE_PID_FILE")
        if kill -0 "$OLD_PID" 2>/dev/null; then
            ok "HTTP bridge already running (PID: $OLD_PID)"
            return
        fi
    fi

    log "Starting HTTP bridge on port 9120..."
    cd "$SYSTEM_DIR"
    python3 anion_http_bridge.py &
    BRIDGE_PID=$!
    echo $BRIDGE_PID > "$BRIDGE_PID_FILE"

    # Wait for bridge
    for i in $(seq 1 10); do
        if curl -s http://127.0.0.1:9120/api/ping > /dev/null 2>&1; then
            ok "HTTP bridge started (PID: $BRIDGE_PID, port: 9120)"
            return
        fi
        sleep 0.5
    done
    warn "Bridge may not be ready yet (PID: $BRIDGE_PID)"
}

start_dev() {
    log "Starting Vite dev server..."
    cd "$UI_DIR"
    if [ ! -d "node_modules" ]; then
        log "Installing npm dependencies..."
        npm install
    fi
    npm run dev &
    DEV_PID=$!
    ok "Vite dev server started (PID: $DEV_PID, port: 1420)"
    echo ""
    echo -e "  ${BOLD}Open http://localhost:1420 in your browser${RESET}"
    echo -e "  ${BOLD}Or run: npm run tauri dev${RESET} (in $UI_DIR)"
    echo ""
}

stop_all() {
    log "Stopping Anion services..."

    if [ -f "$BRIDGE_PID_FILE" ]; then
        PID=$(cat "$BRIDGE_PID_FILE")
        if kill -0 "$PID" 2>/dev/null; then
            kill "$PID" 2>/dev/null
            ok "Bridge stopped (PID: $PID)"
        fi
        rm -f "$BRIDGE_PID_FILE"
    fi

    if [ -f "$DAEMON_PID_FILE" ]; then
        PID=$(cat "$DAEMON_PID_FILE")
        if kill -0 "$PID" 2>/dev/null; then
            kill "$PID" 2>/dev/null
            ok "Daemon stopped (PID: $PID)"
        fi
        rm -f "$DAEMON_PID_FILE"
    fi
}

# ── Main ──

echo ""
echo -e "${BOLD}═══════════════════════════════════════${RESET}"
echo -e "${BOLD}  Anion Shell — Phase T Launcher${RESET}"
echo -e "${BOLD}═══════════════════════════════════════${RESET}"
echo ""

case "${1:-all}" in
    bridge)
        start_daemon
        start_bridge
        ;;
    dev)
        start_daemon
        start_bridge
        start_dev
        ;;
    stop)
        stop_all
        ;;
    tauri)
        start_daemon
        start_bridge
        log "Starting Tauri dev mode..."
        cd "$UI_DIR"
        npm run tauri dev
        ;;
    all|*)
        start_daemon
        start_bridge
        start_dev
        echo -e "  ${GREEN}All services running.${RESET}"
        echo -e "  Daemon:  $SOCK"
        echo -e "  Bridge:  http://127.0.0.1:9120"
        echo -e "  UI:      http://localhost:1420"
        echo ""
        echo -e "  Stop: ${BOLD}$0 stop${RESET}"
        echo ""
        wait
        ;;
esac
