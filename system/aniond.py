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
DEFAULT_DB = os.path.expanduser("~/.anion/anion.db")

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
            q = payload.get("query", "")
            k = int(payload.get("k", 8))
            mode = payload.get("mode", "hybrid")
            rows = logger.search(q, k=k, mode=mode)
            return {"ok": True, "data": {"rows": rows}}

        if op == "summarize_recent":
            # payload: {minutes}
            minutes = int(payload.get("minutes", 60))
            summary = logger.summarize_recent(minutes=minutes)
            return {"ok": True, "data": {"summary": summary}}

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
