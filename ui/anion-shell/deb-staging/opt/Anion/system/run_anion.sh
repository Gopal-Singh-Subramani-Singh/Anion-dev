#!/bin/bash
# run_anion.sh - Persistence Runner for Manual Testing

# Kill any existing services
pkill -f anion_intent.py
pkill -f anion_assistant.py
pkill -f anion_agentd.py
pkill -f anion_search_dbus.py
pkill -f anion_memory.py
pkill -f anion_devices.py
pkill -f anion_clipboard_sync.py
pkill -f anion_coordinator.py
pkill -f anion_ctx.py
pkill -f anion_workspace.py
pkill -f anion_sync.py
pkill -f anion_qos.py
pkill -f anion_snapshots.py
pkill -f anion_fs.py
pkill -f anion_fs_watch.py
pkill -f anion_semantic.py
pkill -f aniond.py

echo "Starting Anion Services..."

# Start core services in background
.venv/bin/python anion_intent.py > logs/intent.log 2>&1 &
.venv/bin/python anion_assistant.py > logs/assistant.log 2>&1 &
.venv/bin/python anion_agentd.py > logs/agent.log 2>&1 &
.venv/bin/python anion_search_dbus.py > logs/search.log 2>&1 &
.venv/bin/python anion_memory.py > logs/memory.log 2>&1 &
.venv/bin/python anion_devices.py > logs/devices.log 2>&1 &
.venv/bin/python anion_coordinator.py > logs/coordinator.log 2>&1 &
.venv/bin/python anion_ctx.py > logs/ctx.log 2>&1 &
.venv/bin/python anion_workspace.py > logs/workspace.log 2>&1 &
.venv/bin/python anion_sync.py > logs/sync.log 2>&1 &
.venv/bin/python anion_qos.py > logs/qos.log 2>&1 &
.venv/bin/python anion_snapshots.py > logs/snapshots.log 2>&1 &
.venv/bin/python anion_fs.py > logs/fs.log 2>&1 &
.venv/bin/python anion_fs_watch.py > logs/fs_watch.log 2>&1 &
.venv/bin/python anion_semantic.py > logs/semantic.log 2>&1 &
.venv/bin/python aniond.py > logs/daemon.log 2>&1 &

sleep 3

echo "All services started. Logs available in system/logs/"
echo "--------------------------------------------------"
echo "Launching Anion UI..."
.venv/bin/python anion_ui_qt/main.py
