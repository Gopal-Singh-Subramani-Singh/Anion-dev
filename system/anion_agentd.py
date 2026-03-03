#!/usr/bin/env python3
from __future__ import annotations

import hashlib
import json
import os
import socket
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

from aniond_client import call

# Control socket for manual tick (separate from aniond.sock)
AGENT_SOCK = os.path.expanduser(os.environ.get("ANION_AGENT_SOCK", "~/.anion/anion_agentd.sock"))

# --- Hybrid behavior ---
POLL_SECS = float(os.environ.get("ANION_AGENT_POLL_SECS", "5.0"))           # check idleness
IDLE_SECS = float(os.environ.get("ANION_AGENT_IDLE_SECS", "25.0"))          # run only if idle >= this
MIN_TICK_INTERVAL = float(os.environ.get("ANION_AGENT_MIN_TICK", "30.0"))   # don't tick more frequently
NUDGE_COOLDOWN = float(os.environ.get("ANION_AGENT_NUDGE_COOLDOWN", "60.0"))# dedupe nudges

# --- Limits ---
MAX_RECENT_ROWS = 200
NUDGE_LOOKBACK_ROWS = 80
MAX_EVIDENCE_CHARS = 1000

_last_tick_ts: float = 0.0


def _now() -> float:
    return time.time()


def _ensure_parent_dir(path: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)


def _safe_unlink(path: str) -> None:
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass


def _hash_short(obj: Any) -> str:
    s = json.dumps(obj, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(s.encode("utf-8")).hexdigest()[:16]


def _events_tail(n: int = 120, source: str = "", contains: str = "", exclude_telemetry: bool = True) -> List[Dict[str, Any]]:
    payload: Dict[str, Any] = {"n": int(n)}
    if source:
        payload["source"] = source
    if contains:
        payload["contains"] = contains
    if exclude_telemetry:
        payload["exclude_telemetry"] = True

    r = call("events_tail", payload, timeout=5.0)
    if not r.get("ok"):
        return []
    return (r.get("data") or {}).get("rows") or []


def _parse_metadata(row: Dict[str, Any]) -> Dict[str, Any]:
    md = row.get("metadata") or ""
    if not md:
        return {}
    try:
        j = json.loads(md)
        return j if isinstance(j, dict) else {}
    except Exception:
        return {}


def _last_user_activity_ts() -> float:
    """
    Estimate idleness using recent terminal events.
    Prefer metadata.ts if terminal receipts include it; else approximate as 'recent'.
    """
    rows = _events_tail(n=60, source="terminal", exclude_telemetry=True)
    if not rows:
        return 0.0

    md = _parse_metadata(rows[0])
    ts = md.get("ts")
    if isinstance(ts, (int, float)):
        return float(ts)

    # If no explicit ts exists, just assume user acted recently.
    return _now() - 1.0


def _recent_nudge_exists(nudge_id: str) -> bool:
    # Check daemon history to survive restarts (avoid spam)
    rows = _events_tail(n=NUDGE_LOOKBACK_ROWS, source="ai", contains=nudge_id, exclude_telemetry=True)
    return bool(rows)


def _emit_nudge(kind: str, title: str, detail: str, suggested_cmd: str = "", evidence: str = "") -> bool:
    """
    Store a nudge in CT via daemon log_event.
    Must use allowed sources: {'app','terminal','ai','system'}.
    We'll use source='ai', event='nudge', metadata.subsystem='agent'.
    """
    meta = {
        "subsystem": "agent",
        "kind": kind,
        "title": title,
        "detail": detail,
        "suggested_cmd": suggested_cmd,
        "evidence": (evidence or "")[:MAX_EVIDENCE_CHARS],
        "ts": _now(),
    }
    nudge_id = _hash_short({"kind": kind, "title": title, "detail": detail, "suggested_cmd": suggested_cmd})
    meta["nudge_id"] = nudge_id

    # Lookback dedupe (persisted) + cooldown (service runtime)
    if _recent_nudge_exists(nudge_id):
        return False

    # record last emission time for cooldown
    # (store it in a simple file so service restarts don't spam)
    state_path = os.path.expanduser("~/.anion/agent_state.json")
    try:
        with open(state_path, "r", encoding="utf-8") as f:
            st = json.load(f) if f.readable() else {}
    except Exception:
        st = {}

    last_emit = float(st.get(nudge_id, 0.0) or 0.0)
    if _now() - last_emit < NUDGE_COOLDOWN:
        return False

    r = call("log_event", {"source": "ai", "event": "nudge", "meta": meta}, timeout=4.0)
    if not r.get("ok"):
        return False

    st[nudge_id] = _now()
    try:
        os.makedirs(os.path.dirname(state_path), exist_ok=True)
        with open(state_path, "w", encoding="utf-8") as f:
            json.dump(st, f)
    except Exception:
        pass

    return True


def _detect_module_not_found(rows: List[Dict[str, Any]]) -> Optional[Tuple[str, str]]:
    import re
    for row in rows[:50]:
        md = _parse_metadata(row)
        stderr = (md.get("stderr") or "")
        ev = (row.get("event") or "")
        blob = f"{ev}\n{stderr}"
        if "ModuleNotFoundError" in blob:
            m = re.search(r"No module named ['\"]([^'\"]+)['\"]", blob)
            mod = (m.group(1) if m else "unknown").strip()
            return mod, blob.strip()[:MAX_EVIDENCE_CHARS]
    return None


def _detect_repeated_nonzero(rows: List[Dict[str, Any]]) -> Optional[str]:
    fails = 0
    for row in rows[:50]:
        md = _parse_metadata(row)
        rc = md.get("returncode")
        if isinstance(rc, int) and rc not in (0, 130):
            fails += 1
    return "yes" if fails >= 3 else None


def agent_tick(reason: str) -> Dict[str, Any]:
    """
    One safe agent pass: read recent activity and emit nudges (no shell execution).
    """
    did: List[str] = []
    # Starter nudge: if no nudges exist yet, create one once.
    recent_nudges = _events_tail(n=30, source="ai", contains='"subsystem": "agent"', exclude_telemetry=True)
    if not recent_nudges:
        if _emit_nudge(
            kind="hello",
            title="Agent is running",
            detail="I’ll watch for repeated errors and missing deps, and suggest safe next steps.",
            suggested_cmd="",
            evidence="(starter nudge)",
        ):
            did.append("nudge:hello")
    recent_terminal = _events_tail(n=MAX_RECENT_ROWS, source="terminal", exclude_telemetry=True)

    mnf = _detect_module_not_found(recent_terminal)
    if mnf:
        mod, evidence = mnf
        cmd = "" if mod == "unknown" else f"python3 -m pip install {mod}"
        if _emit_nudge(
            kind="python_dep",
            title=f"Missing Python module: {mod}",
            detail="A recent run failed with ModuleNotFoundError. Installing the module often fixes it.",
            suggested_cmd=cmd,
            evidence=evidence,
        ):
            did.append("nudge:python_dep")

    if _detect_repeated_nonzero(recent_terminal):
        if _emit_nudge(
            kind="repeated_fail",
            title="Repeated command failures",
            detail="Several recent commands returned non-zero exit codes. Consider inspecting stderr and verifying file paths/deps.",
            suggested_cmd="",
            evidence="Detected >= 3 recent non-zero returncodes in terminal receipts.",
        ):
            did.append("nudge:repeated_fail")

    # Lightweight heartbeat into CT so you can see it working
    # Only log when agent produced something (keeps UX invisible)
    if did:
        call(
            "log_event",
            {"source": "system", "event": "agent_tick", "meta": {"subsystem": "agent", "reason": reason, "did": did, "ts": _now()}},
            timeout=3.0,
        )
    return {"ok": True, "did": did, "reason": reason}


class AgentControlServer:
    def __init__(self, sock_path: str):
        self.sock_path = sock_path

    def serve_forever(self) -> None:
        _ensure_parent_dir(self.sock_path)
        _safe_unlink(self.sock_path)

        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.bind(self.sock_path)
            os.chmod(self.sock_path, 0o600)
            s.listen(20)

            while True:
                conn, _ = s.accept()
                threading.Thread(target=self._handle_conn, args=(conn,), daemon=True).start()

    def _handle_conn(self, conn: socket.socket) -> None:
        with conn:
            data = b""
            while True:
                chunk = conn.recv(65536)
                if not chunk:
                    break
                data += chunk
                try:
                    json.loads(data.decode("utf-8"))
                    break
                except Exception:
                    continue

            try:
                req = json.loads(data.decode("utf-8"))
            except Exception:
                conn.sendall(json.dumps({"ok": False, "error": "Invalid JSON"}).encode("utf-8"))
                return

            op = req.get("op", "")
            payload = req.get("payload", {}) or {}

            if op == "ping":
                resp = {"ok": True, "data": {"pong": True, "ts": _now()}}
            elif op == "tick":
                reason = (payload.get("reason") or "manual").strip()
                resp = {"ok": True, "data": agent_tick(reason=reason)}
            else:
                resp = {"ok": False, "error": f"Unknown op: {op}"}

            conn.sendall(json.dumps(resp).encode("utf-8"))


def main() -> None:
    global _last_tick_ts

    # control socket server (manual trigger)
    ctl = AgentControlServer(AGENT_SOCK)
    threading.Thread(target=ctl.serve_forever, daemon=True).start()

    _last_tick_ts = 0.0

    # hybrid idle loop
    while True:
        try:
            last_act = _last_user_activity_ts()
            idle_for = (_now() - last_act) if last_act else 9999.0
            can_tick = (_now() - _last_tick_ts) >= MIN_TICK_INTERVAL

            if idle_for >= IDLE_SECS and can_tick:
                agent_tick(reason="idle")
                _last_tick_ts = _now()
        except Exception:
            pass

        time.sleep(POLL_SECS)


if __name__ == "__main__":
    main()