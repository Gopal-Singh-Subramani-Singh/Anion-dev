#!/usr/bin/env python3
import os
import json
import time
import socket
import threading
from typing import Any, Dict, Optional

# Import your context engine
from anion_ct import EventLogger

DEFAULT_SOCKET = os.path.expanduser("~/.anion/aniond.sock")
DEFAULT_DB = os.path.expanduser("~/.anion/context/events.db")
import re
import os

def intent_v0_plan(text: str) -> str:
    """
    Deterministic intent router v0.
    Returns a terminal-compatible THOUGHT/ACTION string.
    """
    t = (text or "").strip()
    tl = t.lower()

    # --- simple helpers ---
    def out(goal: str, plan: list[str], action_type: str, content: str) -> str:
        plan_lines = "\n".join([f"PLAN: {p}" for p in plan[:3]])
        return (
            f"THOUGHT: GOAL: {goal}\n"
            f"{plan_lines}\n"
            f"ACTION: {action_type}: {content}"
        )
    # ---- Explicit tool invocation passthrough (user typed a tool call) ----
    m = re.search(r'\b(search|find)\s+(in\s+)?memory\s+(for\s+)?(.+)$', tl)
        if m:
            q = m.group(4).strip().strip('"\'')

            # guard against empty
            if q:
                return (
                    "THOUGHT: GOAL: search memory\n"
                    "PLAN: Use memory_search tool.\n"
                    f'ACTION: TOOL: memory_search("{q}")'
                )

        m = re.search(r'^\s*memory\s+search\s+(.+)$', tl)
        if m:
            q = m.group(1).strip().strip('"\'')

            if q:
                return (
                    "THOUGHT: GOAL: search memory\n"
                    "PLAN: Use memory_search tool.\n"
                    f'ACTION: TOOL: memory_search("{q}")'
                )

    # greetings
    if tl in ("hi", "hello", "hey"):
        return "THOUGHT: GOAL: greet\nACTION: CHAT: Hello! Tell me what you want to do in the terminal."

    # list files
    if re.search(r"\b(list|show)\s+(files|directory|dir)\b", tl) or tl in ("ls", "list"):
        return out("list files", ["Run ls with details"], "SHELL", "ls -la")

    # disk usage
    if "disk usage" in tl or "free space" in tl or re.search(r"\bdf\b", tl):
        return out("show disk usage", ["Run df in human readable form"], "SHELL", "df -h")

    # create file called X (home)
    m = re.search(r"\bcreate\s+(a\s+)?file\s+called\s+([^\s]+)\b", tl)
    if m:
        name = m.group(2).strip().strip("'\"")
        # if user said "in my home", default home, otherwise still home for v0
        return out(f"create {name}", ["Create the file with touch"], "SHELL", f"touch ~/{name}")

    # rename A to B
    m = re.search(r"\brename\s+([^\s]+)\s+to\s+([^\s]+)\b", tl)
    if m:
        a = m.group(1).strip().strip("'\"")
        b = m.group(2).strip().strip("'\"")
        return out(f"rename {a} to {b}", ["Use mv to rename"], "SHELL", f"mv ~/{a} ~/{b}")

    # find files modified recently (delegate to deterministic handler in terminal usually, but daemon can propose)
    if "modified" in tl and ("last" in tl or "today" in tl):
        return out("find recently modified files", ["Use find with mtime/mmin"], "CHAT",
                   "I can do that. Tell me: in which folder (default .) and what time window (e.g., last 10 minutes)?")

    # fallback: let local model handle it
    return out("route to AI model", ["No deterministic intent matched"], "CHAT",
               "I’m not sure deterministically. Falling back to AI planner.")

def _ensure_dir(path: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)

def _safe_unlink(path: str) -> None:
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass
def log_event(logger: EventLogger, source: str, event: str, meta: Optional[Dict[str, Any]] = None):
    if meta is None:
        return logger.log_event(source, event)
    return logger.log_event(source, event, meta)
def handle_request(req: Dict[str, Any], logger: EventLogger) -> Dict[str, Any]:
    """
    Minimal RPC router.
    Expand this steadily: intents, receipts, policy, tool execution, model routing.
    """
    t0 = time.time()
    op = req.get("op", "")
    payload = req.get("payload", {}) or {}

    try:
        if op == "ping":
            return {"ok": True, "data": {"pong": True, "ts": time.time()}}

        if op == "log_event":
            # payload: {source, event, meta}
            source = payload.get("source", "app")
            event = payload.get("event", "")
            meta = payload.get("meta", {}) or {}
            logger.log_event(source, event, meta)
            return {"ok": True, "data": {"logged": True}}

        if op == "search":
            # payload: {query, k, mode}
            q = (payload.get("query", "") or "").strip()
            k = int(payload.get("k", 8) or 8)
            mode = (payload.get("mode", "hybrid") or "hybrid").strip()

            # Map daemon op to the actual EventLogger API in anion_ct.py
            if mode in ("hybrid", "files_hybrid"):
                rows = logger.search_files_hybrid(q, k=k)
            elif mode in ("files", "files_keyword", "keyword_files"):
                rows = logger.search_files_keyword(q, k=k)
            else:
                # default: keyword search over events/fts
                rows = logger.search_keyword(q, k=k)

            return {"ok": True, "data": {"rows": rows}}

        if op == "summarize_recent":
            # payload: {minutes}  (EventLogger doesn't do time windows here; we return latest summaries)
            # We'll keep minutes accepted for forward compatibility.
            _minutes = int(payload.get("minutes", 60) or 60)

            # Best-effort: just fetch most recent summaries
            limit = int(payload.get("limit", 20) or 20)
            items = logger.fetch_summaries(limit=limit)

            # Return both the raw rows and a stitched string summary
            stitched = "\n".join((r.get("summary", "") or "").strip() for r in items if (r.get("summary") or "").strip())

            return {"ok": True, "data": {"items": items, "summary": stitched}}

        if op == "intent_v0":
            text = payload.get("text", "") or ""
            client = payload.get("client", "unknown")
            intent_string = intent_v0_plan(text)

            # log request + deterministic decision
            logger.log_event("ai", "intent_v0", {"text": text, "client": client})

            return {"ok": True, "data": {"intent_string": intent_string}}
        if op == "receipt_log":
            # payload: {nl, intent_string, cmd, cwd, returncode, stdout, stderr, risk}
            nl = payload.get("nl", "") or ""
            intent_string = payload.get("intent_string", "") or ""
            meta = {
                "cmd": payload.get("cmd"),
                "cwd": payload.get("cwd"),
                "returncode": payload.get("returncode"),
                "stdout": (payload.get("stdout") or "")[:8000],
                "stderr": (payload.get("stderr") or "")[:8000],
                "risk": payload.get("risk"),
                "intent": intent_string[:8000],
            }
            logger.log_event("terminal", nl, meta)
            return {"ok": True, "data": {"logged": True}}


        # Placeholder: the future "OS layer" call
        if op == "intent":
            # payload: {text, context, client}
            text = payload.get("text", "")
            # For now, just log and echo back
            logger.log_event(
                "ai",
                "intent_request",
                {"text": text, "client": payload.get("client", "unknown")}
            )

            return {"ok": True, "data": {"note": "intent routing not implemented yet", "text": text}}

        return {"ok": False, "error": f"Unknown op: {op}"}

    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}
    finally:
        dt = time.time() - t0
        # Optional internal telemetry
        try:
            logger.log_event("system", "aniond_rpc",{"op": op, "duration": dt})
        except Exception:
            pass

class UnixSocketServer:
    def __init__(self, sock_path: str, logger: EventLogger):
        self.sock_path = sock_path
        self.logger = logger
        self._stop = threading.Event()

    def serve_forever(self) -> None:
        _ensure_dir(self.sock_path)
        _safe_unlink(self.sock_path)

        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.bind(self.sock_path)
            os.chmod(self.sock_path, 0o600)
            s.listen(50)

            while not self._stop.is_set():
                try:
                    conn, _ = s.accept()
                except Exception:
                    continue
                threading.Thread(target=self._handle_conn, args=(conn,), daemon=True).start()

    def _handle_conn(self, conn: socket.socket) -> None:
        with conn:
            data = b""
            while True:
                chunk = conn.recv(65536)
                if not chunk:
                    break
                data += chunk
                # Our protocol: one JSON request per connection
                # so we can stop reading once it parses.
                try:
                    req = json.loads(data.decode("utf-8", errors="strict"))
                    break
                except Exception:
                    continue

            if not data:
                return

            try:
                req = json.loads(data.decode("utf-8"))
            except Exception:
                resp = {"ok": False, "error": "Invalid JSON"}
                conn.sendall(json.dumps(resp).encode("utf-8"))
                return

            resp = handle_request(req, self.logger)
            conn.sendall(json.dumps(resp).encode("utf-8"))

def main():
    sock_path = os.environ.get("ANIOND_SOCK", DEFAULT_SOCKET)
    db_path = os.environ.get("ANIOND_DB", DEFAULT_DB)

    _ensure_dir(db_path)
    logger = EventLogger(db_path=db_path)

    logger.log_event("system", "aniond_start", {"sock": sock_path, "db": db_path})

    server = UnixSocketServer(sock_path, logger)
    server.serve_forever()

if __name__ == "__main__":
    main()
