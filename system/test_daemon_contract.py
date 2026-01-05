#!/usr/bin/env python3
import os, json
from aniond_client import call

def must(ok: bool, msg: str):
    if not ok:
        raise SystemExit("FAIL: " + msg)

# ping
r = call("ping", {}, timeout=3)
must(r.get("ok"), f"ping failed: {r}")
must(r.get("data", {}).get("pong") is True, "pong missing")

# intent_v1 deterministic
r = call("intent_v1", {"text":"list files", "client":"contract"}, timeout=3)
must(r.get("ok"), f"intent_v1 failed: {r}")
d = r.get("data") or {}
must(d.get("route") in ("DETERMINISTIC","LOCAL_PLANNER"), "route missing/invalid")
must(isinstance(d.get("action"), dict), "action missing")
must(d["action"].get("type") in ("SHELL","TOOL","CHAT"), "action.type invalid")

# preflight allow/deny
r = call("preflight", {"nl":"contract", "cmd":"ls -la", "cwd":os.getcwd(), "client":"contract"}, timeout=3)
must(r.get("ok"), f"preflight ls failed: {r}")
must((r.get("data") or {}).get("allow") is True, "preflight should allow ls")

r = call("preflight", {"nl":"contract", "cmd":"rm -rf /", "cwd":os.getcwd(), "client":"contract"}, timeout=3)
must(r.get("ok"), f"preflight rm failed: {r}")
must((r.get("data") or {}).get("allow") is False, "preflight should deny rm -rf /")

# events_tail
r = call("events_tail", {"n":5}, timeout=3)
must(r.get("ok"), f"events_tail failed: {r}")
must(isinstance((r.get("data") or {}).get("rows"), list), "events_tail rows missing")

print("OK: daemon contract sanity passed")
