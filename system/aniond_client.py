# aniond_client.py
from __future__ import annotations

import json
import os
import socket
from typing import Any, Dict, Optional, List


DEFAULT_SOCK = os.path.expanduser(os.environ.get("ANIOND_SOCK", "~/.anion/aniond.sock"))


class AnionDError(RuntimeError):
    pass


def call(
    op: str,
    payload: Optional[Dict[str, Any]] = None,
    sock_path: Optional[str] = None,
    timeout: float = 2.0,
) -> Dict[str, Any]:
    """
    Simple UNIX-socket RPC call.

    Designed to match your aniond.py server:
      request: {"op": "<op>", "payload": {...}}
      response: {"ok": true, "data": {...}} OR {"ok": false, "error": "..."}
    For forward/backward compatibility, we also include "args" = payload.
    """
    sock = sock_path or os.environ.get("ANIOND_SOCK") or DEFAULT_SOCK
    req = {"op": op, "payload": payload or {}, "args": payload or {}}

    raw = json.dumps(req, ensure_ascii=False).encode("utf-8")

    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect(sock)
        s.sendall(raw)

        resp_bytes = b""
        while True:
            chunk = s.recv(65536)
            if not chunk:
                break
            resp_bytes += chunk

        if not resp_bytes:
            return {"ok": False, "error": "empty response from daemon"}

        return json.loads(resp_bytes.decode("utf-8", errors="replace"))
    except socket.timeout:
        return {"ok": False, "error": "timeout calling daemon"}
    except FileNotFoundError:
        return {"ok": False, "error": f"socket not found: {sock}"}
    except ConnectionRefusedError:
        return {"ok": False, "error": "connection refused"}
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}
    finally:
        try:
            s.close()
        except Exception:
            pass


class AnionDClient:
    """
    Convenience wrapper around call(). Uses the daemon's {"ok":...,"data":...} contract.
    """

    def __init__(self, sock_path: str = DEFAULT_SOCK, timeout: float = 2.0):
        self.sock_path = sock_path
        self.timeout = timeout

    def ping(self) -> bool:
        resp = call("ping", payload={}, sock_path=self.sock_path, timeout=self.timeout)
        return bool(resp.get("ok"))

    def rpc(self, op: str, payload: Optional[Dict[str, Any]] = None) -> Any:
        resp = call(op, payload=payload or {}, sock_path=self.sock_path, timeout=self.timeout)
        if resp.get("ok") is True:
            return resp.get("data")
        raise AnionDError(resp.get("error") or "daemon error")

    # Common ops matching your current aniond.py
    def log_event(self, source: str, event: str, meta: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        return call(
            "log_event",
            payload={"source": source, "event": event, "meta": meta or {}},
            sock_path=self.sock_path,
            timeout=self.timeout,
        )

    def search(self, query: str, k: int = 8, mode: str = "hybrid") -> List[Dict[str, Any]]:
        resp = call(
            "search",
            payload={"query": query, "k": int(k), "mode": mode},
            sock_path=self.sock_path,
            timeout=self.timeout,
        )
        if resp.get("ok"):
            return (resp.get("data", {}) or {}).get("rows", []) or []
        return []

    def summarize_recent(self, minutes: int = 60) -> str:
        resp = call(
            "summarize_recent",
            payload={"minutes": int(minutes)},
            sock_path=self.sock_path,
            timeout=self.timeout,
        )
        if resp.get("ok"):
            return (resp.get("data", {}) or {}).get("summary", "") or ""
        return ""


class AnionDLoggerAdapter:
    """
    Drop-in adapter so existing code that expects an EventLogger-like interface can
    talk to AnionD with minimal changes.

    Methods implemented here mirror what anion_terminal1.py uses:
      - get_context_for_ai(max_events=...)
      - search_hybrid(query,k)
      - log_ai_query(query, tool=None, context=None)
      - log_terminal(command, cwd=None, exit_code=None)

    Under the hood this maps to the ops your daemon actually supports:
      - summarize_recent
      - search
      - log_event
    """

    def __init__(self, sock_path: str = DEFAULT_SOCK):
        self.sock_path = sock_path
        self.client = AnionDClient(sock_path=sock_path)

    def get_context_for_ai(self, max_events: int = 10) -> str:
        # Daemon currently supports summarize_recent(minutes=...).
        # Keep this lightweight: pull a recent summary window.
        # (You can later add an explicit context_for_ai op in daemon.)
        try:
            # Heuristic: more events => bigger window
            minutes = 60 if max_events <= 10 else 180
            return self.client.summarize_recent(minutes=minutes) or ""
        except Exception:
            return ""

    def search_hybrid(self, query: str, k: int = 5):
        try:
            return self.client.search(query=query, k=k, mode="hybrid")
        except Exception:
            return []

    def log_ai_query(self, query: str, tool: Optional[str] = None, context: Optional[Dict[str, Any]] = None):
        meta = {"query": query, "tool": tool, "context": context or {}}
        return self.client.log_event(source="ai", event="ai_query", meta=meta)

    def log_terminal(self, command: str, cwd: Optional[str] = None, exit_code: Optional[int] = None):
        meta = {"command": command, "cwd": cwd, "exit_code": exit_code}
        return self.client.log_event(source="terminal", event="run", meta=meta)
