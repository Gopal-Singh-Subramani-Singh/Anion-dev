#!/usr/bin/env python3
"""
anion_doctor.py — Phase PRETEST: System Readiness Score

Validates all Anion subsystems to ensure readiness before testing.
"""

import json
import os
import sys
import urllib.error
import urllib.request


def check_http_bridge():
    try:
        with urllib.request.urlopen('http://127.0.0.1:9120/api/ping', timeout=2) as resp:
            if resp.status == 200:
                data = json.loads(resp.read().decode('utf-8'))
                return data.get('ok', False)
    except Exception:
        pass
    return False

def check_ollama():
    try:
        with urllib.request.urlopen('http://127.0.0.1:11434/api/tags', timeout=2) as resp:
            return resp.status == 200
    except Exception:
        return False

def check_daemon():
    # daemon_call from anion_http_bridge or direct socket check
    try:
        sys.path.append(os.path.dirname(os.path.abspath(__file__)))
        from anion_http_bridge import daemon_call
        resp = daemon_call("ping")
        return resp.get("ok", False)
    except Exception:
        return False

def main():
    print("Running Anion Doctor...\n")

    ready = []
    degraded = []
    actions = []

    if check_daemon():
        ready.append("daemon")
    else:
        degraded.append("daemon not reachable")
        actions.append("start aniond")

    if check_http_bridge():
        ready.append("HTTP bridge")
    else:
        degraded.append("HTTP bridge not reachable")
        actions.append("start anion_http_bridge")

    if check_ollama():
        ready.append("Ollama")
    else:
        degraded.append("Ollama not reachable")
        actions.append("start ollama service")

    # Semantic FS / fuse
    fuse_path = os.path.expanduser("~/semantic")
    fuse_ok = os.path.ismount(fuse_path)
    if not fuse_ok:
        try:
            import subprocess
            result = subprocess.run(["pgrep", "-f", "anion_fuse.py"], capture_output=True, timeout=2)
            fuse_ok = result.returncode == 0
        except Exception:
            pass
    if fuse_ok:
        ready.append("semantic index (FUSE)")
    else:
        ready.append("semantic FS (idle — optional)")

    # Memory / DB Sanity
    try:
        from anion_db_sanity import DBSanityChecker
        checker = DBSanityChecker()
        checker.discover()
        checker.check_integrity()
        if not any(i.get("severity") == "error" for i in checker.issues):
            ready.append("memory DB (sane)")
        else:
            degraded.append("memory DB has corruption")
            actions.append("run anion_db_sanity repair")
    except Exception:
        degraded.append("memory DB sanity check failed")

    # UI mode
    ui_mode_path = os.path.expanduser("~/.anion/ui_mode.json")
    try:
        if os.path.exists(ui_mode_path):
            with open(ui_mode_path) as f:
                mode = json.load(f).get("ui_mode", "production")
                if mode == "production":
                    ready.append(f"UI mode ({mode})")
                else:
                    degraded.append(f"UI mode is {mode}")
                    actions.append("set UI mode to production before testing")
        else:
            ready.append("UI mode (production default)")
    except Exception:
        degraded.append("UI mode config unreadable")

    # Model Hub
    try:
        from model_hub import ModelHub
        hub = ModelHub()
        models = hub.get_available_models()
        if models:
            ready.append("model hub")
        else:
            degraded.append("model hub has no models")
            actions.append("install required models via Ollama")
    except Exception:
        degraded.append("model hub unavailable")

    # Cross device
    try:
        sync_dir = os.path.expanduser("~/.anion/sync")
        timeline_db = os.path.expanduser("~/.anion/cross_device_timeline.db")
        if os.path.exists(sync_dir) or os.path.exists(timeline_db):
            ready.append("cross-device transport")
        else:
            ready.append("cross-device transport (idle — optional)")
    except Exception:
        pass

    total = len(ready) + len(degraded)
    score = int((len(ready) / total) * 100) if total > 0 else 0

    print(f"Anion readiness: {score}%\n")

    if ready:
        print("Ready:")
        for r in ready:
            print(f"- {r}")
        print()

    if degraded:
        print("Degraded:")
        for d in degraded:
            print(f"- {d}")
        print()

    if actions:
        print("Action:")
        for a in actions:
            print(f"- {a}")
        print()

if __name__ == "__main__":
    main()
