#!/usr/bin/env python3
from __future__ import annotations

import json
import os
import socket
import sys

AGENT_SOCK = os.path.expanduser(os.environ.get("ANION_AGENT_SOCK", "~/.anion/anion_agentd.sock"))

def call_agent(op: str, payload: dict | None = None, timeout: float = 3.0) -> dict:
    payload = payload or {}
    req = {"op": op, "payload": payload}

    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.settimeout(timeout)
        s.connect(AGENT_SOCK)
        s.sendall(json.dumps(req).encode("utf-8"))
        data = s.recv(1024 * 1024)
        return json.loads(data.decode("utf-8"))

def main() -> None:
    cmd = (sys.argv[1] if len(sys.argv) > 1 else "ping").strip().lower()
    if cmd == "ping":
        print(json.dumps(call_agent("ping"), indent=2))
        return
    if cmd in ("tick", "run"):
        print(json.dumps(call_agent("tick", {"reason": "manual"}), indent=2))
        return
    print("Usage: anion_agentctl.py [ping|tick]")
    raise SystemExit(2)

if __name__ == "__main__":
    main()
