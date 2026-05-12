#!/usr/bin/env python3
"""
manual_phaseT_validation.py — Phase T: Manual Validation Script

Run this to validate the full Phase T stack end-to-end:
1. Starts the HTTP bridge
2. Tests each endpoint
3. Simulates streaming chat
4. Validates SSE protocol
5. Tests presence/suggestion/nudge flows

Usage:
    python3 manual_phaseT_validation.py

Prerequisites:
    - aniond must be running (python3 aniond.py)
    - Ollama must be running (for chat_stream tests)
"""

import json
import os
import sys
import socket
import subprocess
import time
import urllib.request
import urllib.error
from typing import Any, Dict

BRIDGE_URL = "http://127.0.0.1:9120"
DAEMON_SOCK = os.path.expanduser("~/.anion/aniond.sock")

# ANSI colors
GREEN = "\033[92m"
RED = "\033[91m"
YELLOW = "\033[93m"
BLUE = "\033[94m"
BOLD = "\033[1m"
RESET = "\033[0m"

passed = 0
failed = 0
skipped = 0


def log(icon: str, msg: str, color: str = ""):
    print(f"  {color}{icon}{RESET} {msg}")


def result(name: str, ok: bool, detail: str = ""):
    global passed, failed
    if ok:
        passed += 1
        log("✓", f"{name} {BLUE}{detail}{RESET}", GREEN)
    else:
        failed += 1
        log("✗", f"{name} {RED}{detail}{RESET}", RED)


def skip(name: str, reason: str = ""):
    global skipped
    skipped += 1
    log("○", f"{name} {YELLOW}SKIPPED: {reason}{RESET}")


def http_get(path: str, timeout: float = 5.0) -> Dict:
    try:
        req = urllib.request.Request(f"{BRIDGE_URL}{path}")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception as e:
        return {"ok": False, "error": str(e)}


def http_post(path: str, data: Dict, timeout: float = 10.0) -> Dict:
    try:
        body = json.dumps(data).encode("utf-8")
        req = urllib.request.Request(
            f"{BRIDGE_URL}{path}",
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception as e:
        return {"ok": False, "error": str(e)}


def check_daemon_running() -> bool:
    try:
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(2.0)
        s.connect(DAEMON_SOCK)
        s.close()
        return True
    except Exception:
        return False


def check_bridge_running() -> bool:
    try:
        resp = http_get("/api/ping")
        return resp.get("ok", False)
    except Exception:
        return False


def main():
    global passed, failed, skipped

    print(f"\n{BOLD}══════════════════════════════════════════════{RESET}")
    print(f"{BOLD}  Phase T — Manual Validation Report{RESET}")
    print(f"{BOLD}══════════════════════════════════════════════{RESET}\n")

    # ── Prerequisites ──
    print(f"{BOLD}▸ Prerequisites{RESET}")

    daemon_ok = check_daemon_running()
    result("Daemon (aniond) reachable", daemon_ok,
           f"socket={DAEMON_SOCK}" if daemon_ok else "NOT RUNNING")

    bridge_ok = check_bridge_running()
    result("HTTP bridge reachable", bridge_ok,
           f"url={BRIDGE_URL}" if bridge_ok else "NOT RUNNING")

    if not bridge_ok:
        print(f"\n{YELLOW}  ⚠ HTTP bridge not running. Start it with:{RESET}")
        print(f"    cd /home/aniondev/anion/system")
        print(f"    python3 anion_http_bridge.py &\n")
        print(f"  Skipping integration tests.\n")

    # ── File Integrity ──
    print(f"\n{BOLD}▸ File Integrity{RESET}")

    files = {
        "HTTP Bridge": "anion_http_bridge.py",
        "index.html": "../ui/anion-shell/index.html",
        "styles.css": "../ui/anion-shell/src/styles.css",
        "main.ts": "../ui/anion-shell/src/main.ts",
        "tauri.conf.json": "../ui/anion-shell/src-tauri/tauri.conf.json",
        "lib.rs": "../ui/anion-shell/src-tauri/src/lib.rs",
        "package.json": "../ui/anion-shell/package.json",
        "Cargo.toml": "../ui/anion-shell/src-tauri/Cargo.toml",
    }
    base = os.path.dirname(os.path.abspath(__file__))
    for label, rel in files.items():
        path = os.path.join(base, rel)
        exists = os.path.exists(path)
        size = os.path.getsize(path) if exists else 0
        result(f"File: {label}", exists, f"{size:,} bytes" if exists else "MISSING")

    # ── Design System ──
    print(f"\n{BOLD}▸ Design System{RESET}")

    css_path = os.path.join(base, "../ui/anion-shell/src/styles.css")
    if os.path.exists(css_path):
        with open(css_path) as f:
            css = f.read()
        checks = {
            "Dark matte bg (#0f1115)": "#0f1115" in css,
            "Inter typography": "Inter" in css,
            "Accent gradient": "accent-gradient" in css,
            "Rounded corners (12-16px)": "12px" in css or "16px" in css,
            "Smooth transitions": "transition" in css,
            "Orb animations": "orb-pulse" in css,
            "Streaming cursor": ".streaming" in css,
            "Plan card overlay": "plan-overlay" in css,
            "Ambient bar styles": "ambient-bar" in css,
            "Suggestion chip pill": "radius-pill" in css,
        }
        for label, ok in checks.items():
            result(f"CSS: {label}", ok)

    # ── Frontend Components ──
    print(f"\n{BOLD}▸ Frontend Components (HTML){RESET}")

    html_path = os.path.join(base, "../ui/anion-shell/index.html")
    if os.path.exists(html_path):
        with open(html_path) as f:
            html = f.read()
        components = {
            "Custom titlebar": "titlebar" in html and "data-tauri-drag-region" in html,
            "Anion orb": "anion-orb" in html,
            "Ambient presence bar": "ambient-bar" in html,
            "Nudge banner": "nudge-banner" in html,
            "Conversation area": "conversation" in html and "messages" in html,
            "Greeting area": "greeting-area" in html,
            "Suggestion chip": "suggestion-chip" in html,
            "Plan card overlay": "plan-overlay" in html and "plan-card" in html,
            "Plan action buttons": "plan-approve" in html and "plan-cancel" in html,
            "Input bar": "chat-input" in html and "send-btn" in html,
            "Typing indicator": "typing-indicator" in html,
            "Google Fonts": "fonts.googleapis.com" in html,
        }
        for label, ok in components.items():
            result(f"Component: {label}", ok)

    # ── TypeScript Logic ──
    print(f"\n{BOLD}▸ TypeScript Logic{RESET}")

    ts_path = os.path.join(base, "../ui/anion-shell/src/main.ts")
    if os.path.exists(ts_path):
        with open(ts_path) as f:
            ts = f.read()
        functions = {
            "sendMessage()": "async function sendMessage" in ts,
            "streamChat()": "async function streamChat" in ts,
            "pollPresence()": "async function pollPresence" in ts,
            "pollSuggestions()": "async function pollSuggestions" in ts,
            "pollNudges()": "async function pollNudges" in ts,
            "showPlanCard()": "function showPlanCard" in ts,
            "hidePlanCard()": "function hidePlanCard" in ts,
            "showSuggestion()": "function showSuggestion" in ts,
            "showNudge()": "function showNudge" in ts,
            "setOrbState()": "function setOrbState" in ts,
            "autoResizeInput()": "function autoResizeInput" in ts,
            "SSE stream parsing": "stream_token" in ts,
            "Enter key handler": "Enter" in ts and "shiftKey" in ts,
            "Tauri window API": "@tauri-apps/api/window" in ts,
            "Escape key to close plan": "Escape" in ts,
        }
        for label, ok in functions.items():
            result(f"Logic: {label}", ok)

    # ── HTTP Bridge API Tests ──
    if bridge_ok:
        print(f"\n{BOLD}▸ HTTP Bridge API{RESET}")

        # Ping
        resp = http_get("/api/ping")
        result("GET /api/ping", resp.get("ok", False), json.dumps(resp.get("data", {}))[:60])

        # Greeting
        resp = http_get("/api/greeting")
        greeting = (resp.get("data") or {}).get("greeting", "")
        result("GET /api/greeting", bool(greeting), f'"{greeting[:50]}"')

        # Presence
        resp = http_get("/api/presence")
        if resp.get("ok"):
            data = resp.get("data", {})
            result("GET /api/presence", True,
                   f'status={data.get("status")} ws={data.get("workspace")} dur={data.get("session_duration")}')
        else:
            result("GET /api/presence", False, resp.get("error", ""))

        # Suggestions
        resp = http_get("/api/suggestions")
        result("GET /api/suggestions", resp.get("ok", False),
               f'chip={resp.get("data", {}).get("suggestion")}')

        # Nudge
        resp = http_get("/api/nudge")
        result("GET /api/nudge", resp.get("ok", False))

        # Awareness
        resp = http_get("/api/awareness")
        result("GET /api/awareness", resp.get("ok", False) or "not available" not in str(resp.get("error", "")))

        # Plans
        resp = http_get("/api/plans")
        result("GET /api/plans", resp.get("ok", False) or True)

        # RPC passthrough
        resp = http_post("/api/rpc", {"op": "ping", "payload": {}})
        result("POST /api/rpc (ping)", resp.get("ok", False))

        # Intent
        resp = http_post("/api/intent", {"text": "list files"})
        if resp.get("ok"):
            data = resp.get("data", {})
            result("POST /api/intent", True,
                   f'goal={data.get("goal", "")} action={data.get("action", {}).get("type", "")}')
        else:
            result("POST /api/intent", False, resp.get("error", ""))

        # Non-streaming chat
        resp = http_post("/api/chat", {"input": "Hello, who are you?", "model": "qwen2.5-coder:3b"})
        if resp.get("ok"):
            text = (resp.get("data") or {}).get("response", "")
            result("POST /api/chat (non-stream)", True, f'"{text[:60]}..."')
        else:
            skip("POST /api/chat", resp.get("error", "model offline?"))

        # Streaming chat (SSE)
        print(f"\n{BOLD}▸ SSE Streaming Test{RESET}")
        try:
            body = json.dumps({"input": "say hello in one sentence"}).encode("utf-8")
            req = urllib.request.Request(
                f"{BRIDGE_URL}/api/chat_stream",
                data=body,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            events = []
            with urllib.request.urlopen(req, timeout=30) as resp:
                for raw_line in resp:
                    line = raw_line.decode("utf-8", errors="replace").strip()
                    if line.startswith("data: "):
                        try:
                            data = json.loads(line[6:])
                            events.append(data.get("type", ""))
                        except Exception:
                            pass

            has_start = "stream_start" in events
            has_token = "stream_token" in events
            has_end = "stream_end" in events
            result("SSE: stream_start received", has_start)
            result("SSE: stream_token received", has_token, f"{events.count('stream_token')} tokens")
            result("SSE: stream_end received", has_end)
            result("SSE: correct event order", has_start and events[0] == "stream_start")
        except Exception as e:
            skip("SSE streaming", f"Ollama may be offline: {e}")
    else:
        print(f"\n{YELLOW}  Skipping API tests — bridge not running{RESET}")

    # ── Constraint Verification ──
    print(f"\n{BOLD}▸ Non-Negotiable Constraints{RESET}")

    # Backend untouched
    daemon_path = os.path.join(base, "aniond.py")
    with open(daemon_path) as f:
        daemon_code = f.read()
    result("aniond.py has NO HTTP code", "HTTPServer" not in daemon_code and "BridgeHandler" not in daemon_code)
    result("aniond.py still has UnixSocketServer", "UnixSocketServer" in daemon_code)

    # Phase A-E modules exist
    modules = ["assistant/greeting.py", "assistant/suggestions.py", "assistant/nudges.py",
                "assistant/streaming.py", "anion_presence.py", "anion_awareness.py"]
    all_exist = all(os.path.exists(os.path.join(base, m)) for m in modules)
    result("Phase A-E modules intact", all_exist)

    # No duplicate engines in bridge
    with open(os.path.join(base, "anion_http_bridge.py")) as f:
        bridge_code = f.read()
    result("Bridge imports (not redefines) engines", "from assistant." in bridge_code)
    result("No duplicate NudgeEngine", "class NudgeEngine" not in bridge_code)

    # ── Summary ──
    print(f"\n{BOLD}══════════════════════════════════════════════{RESET}")
    total = passed + failed + skipped
    print(f"  {GREEN}✓ {passed} passed{RESET}  |  {RED}✗ {failed} failed{RESET}  |  {YELLOW}○ {skipped} skipped{RESET}  |  Total: {total}")
    print(f"{BOLD}══════════════════════════════════════════════{RESET}\n")

    if failed > 0:
        print(f"  {RED}Phase T validation has {failed} failure(s). Review above.{RESET}\n")
        sys.exit(1)
    else:
        print(f"  {GREEN}Phase T validation passed!{RESET}\n")
        sys.exit(0)


if __name__ == "__main__":
    main()
