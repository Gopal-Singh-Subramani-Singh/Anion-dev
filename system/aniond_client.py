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
    def events_tail(self, n: int = 20, source: str = "", contains: str = "", include_telemetry: bool = False):
        resp = call(
            "events_tail",
            payload={
                "n": int(n),
                "source": source,
                "contains": contains,
                "include_telemetry": bool(include_telemetry),
            },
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
    Drop-in replacement for EventLogger that routes calls to AnionD.

    Adapter surface used by anion_terminal1.py:
      - get_context_for_ai(max_events)
      - search_hybrid(query,k)
      - log_ai_query(query, tool, context)
      - log_terminal(command, cwd, exit_code)
    """
    def __init__(self, sock_path: str = DEFAULT_SOCK):
        self.sock_path = sock_path

    def get_context_for_ai(self, max_events: int = 10) -> str:
        # daemon: summarize_recent(payload={"minutes":...}) -> {"summary": "...", ...}
        try:
            minutes = max(15, int(6 * max_events))  # heuristic
            resp = call("summarize_recent", payload={"minutes": minutes}, sock_path=self.sock_path, timeout=15.0)
            if resp.get("ok"):
                data = resp.get("data") or {}
                return (data.get("summary") or "").strip()
        except Exception:
            pass
        return ""

    def search_hybrid(self, query: str, k: int = 5):
        # daemon: search(payload={"query":..., "k":..., "mode":"hybrid"}) -> {"rows":[...]}
        try:
            resp = call("search", payload={"query": query, "k": int(k), "mode": "keyword"}, sock_path=self.sock_path, timeout=15.0)
            if resp.get("ok"):
                data = resp.get("data") or {}
                return data.get("rows") or []
        except Exception:
            pass
        return []

    def log_ai_query(self, query: str, tool: Optional[str] = None, context: Optional[Dict[str, Any]] = None):
        meta = {"tool": tool, "context": context or {}}
        try:
            return call("log_event", payload={"source": "ai", "event": query, "meta": meta}, sock_path=self.sock_path, timeout=4.0)
        except Exception:
            return None

    def log_terminal(self, command: str, cwd: Optional[str] = None, exit_code: Optional[int] = None):
        meta = {"cwd": cwd, "exit_code": exit_code}
        try:
            return call("log_event", payload={"source": "terminal", "event": command, "meta": meta}, sock_path=self.sock_path, timeout=4.0)
        except Exception:
            return None


# ---------------------------------------------------------------------------
# Convenience methods added in Memory Layer (Phase 5)
# ---------------------------------------------------------------------------

class MemoryClient:
    """
    Thin wrapper for the memory-layer RPC ops.
    Can be used standalone or mixed into AnionDClient.
    """

    def __init__(self, sock_path: str = DEFAULT_SOCK, timeout: float = 4.0):
        self.sock_path = sock_path
        self.timeout = timeout

    def _call(self, op: str, payload: dict) -> dict:
        return call(op, payload, sock_path=self.sock_path, timeout=self.timeout)

    # ---- Goals ----

    def goal_add(self, title: str, description: str = "", priority: int = 5) -> Optional[dict]:
        """Create a new goal. Returns the goal dict or None on failure."""
        r = self._call("goal_add", {"title": title, "description": description, "priority": priority})
        return (r.get("data") or {}).get("goal") if r.get("ok") else None

    def goal_update(self, goal_id: int, status: Optional[str] = None, notes: Optional[str] = None) -> bool:
        """Update a goal. Returns True if updated."""
        payload: dict = {"goal_id": goal_id}
        if status is not None:
            payload["status"] = status
        if notes is not None:
            payload["notes"] = notes
        r = self._call("goal_update", payload)
        return bool((r.get("data") or {}).get("updated")) if r.get("ok") else False

    def goals_list(self, status: Optional[str] = None, limit: int = 50) -> List[dict]:
        """List goals, optionally filtered by status."""
        payload: dict = {"limit": limit}
        if status:
            payload["status"] = status
        r = self._call("goals_list", payload)
        return (r.get("data") or {}).get("goals", []) if r.get("ok") else []

    # ---- Key-Value Memory ----

    def memory_write(self, key: str, value: str, category: str = "general") -> Optional[dict]:
        """Write (upsert) a memory key. Returns the stored row or None on failure."""
        r = self._call("memory_write", {"key": key, "value": value, "category": category})
        return (r.get("data") or {}).get("memory") if r.get("ok") else None

    def memory_recall(self, key: Optional[str] = None, category: Optional[str] = None, limit: int = 50) -> List[dict]:
        """Recall memory entries. Filter by exact key or category."""
        payload: dict = {"limit": limit}
        if key:
            payload["key"] = key
        if category:
            payload["category"] = category
        r = self._call("memory_recall", payload)
        return (r.get("data") or {}).get("rows", []) if r.get("ok") else []

    def memory_delete(self, key: str) -> bool:
        """Delete a memory key. Returns True if it existed."""
        r = self._call("memory_delete", {"key": key})
        return bool((r.get("data") or {}).get("deleted")) if r.get("ok") else False

