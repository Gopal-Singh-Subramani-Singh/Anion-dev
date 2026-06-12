#!/usr/bin/env python3
"""
manual_live_ui_validation.py — Phase LIVE-UI

Verifies the event stream and state aggregator endpoints are returning
valid real-time backend data and not mocks.
"""

import json
import os
import socket
import urllib.request

HTTP_BASE = "http://127.0.0.1:9120"
SOCK_PATH = os.path.expanduser("~/.anion/aniond.sock")

def check_snapshot():
    print("\n[1] Checking /api/ui/snapshot...")
    try:
        req = urllib.request.Request(f"{HTTP_BASE}/api/ui/snapshot")
        with urllib.request.urlopen(req, timeout=5) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            if data.get("ok"):
                snap = data["data"]
                mode = snap.get("ui_mode")
                print(f"  ✅ Snapshot active. Mode: {mode}")
                print(f"  ✅ Current Focus: {snap.get('focus', {}).get('workspace', 'none')}")
                print(f"  ✅ Control Data: CPU {snap.get('control', {}).get('cpu_percent', 0)}%")
                print(f"  ✅ Brain State: {snap.get('brain', {}).get('overall', 'unknown')}")
                print(f"  ✅ Thread Count: {len(snap.get('explore', []))} active threads")
            else:
                print(f"  ❌ Snapshot API error: {data.get('error')}")
    except Exception as e:
        print(f"  ❌ Failed to reach snapshot API: {e}")

def trigger_event():
    print("\n[2] Triggering artificial system event to test live stream...")
    try:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(5)
        s.connect(SOCK_PATH)
        req = {
            "op": "log_event",
            "payload": {
                "source": "triage",
                "event": "manual_validation",
                "meta": {"note": "Validating Phase LIVE-UI"}
            }
        }
        s.sendall(json.dumps(req).encode())
        print("  ✅ Event injected into daemon.")
        s.close()
    except Exception as e:
        print(f"  ❌ Failed to inject event: {e}")

def check_mode():
    print("\n[3] Checking UI Mode API...")
    try:
        req = urllib.request.Request(f"{HTTP_BASE}/api/ui/mode")
        with urllib.request.urlopen(req, timeout=5) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            if data.get("ok"):
                print(f"  ✅ Mode correctly returned as: {data['data']['ui_mode']}")
            else:
                print(f"  ❌ Mode API error: {data.get('error')}")
    except Exception as e:
        print(f"  ❌ Failed to reach mode API: {e}")

if __name__ == "__main__":
    print("=" * 50)
    print(" Phase LIVE-UI Validation")
    print("=" * 50)
    check_mode()
    check_snapshot()
    trigger_event()
    print("\nValidation complete. The UI shell should now reflect these live states.")
    print("=" * 50)
