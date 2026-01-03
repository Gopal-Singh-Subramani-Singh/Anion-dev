#!/usr/bin/env python3
from __future__ import annotations

import json
import os
import re
import socket
import sys
import threading
import time
from typing import Any, Dict, Optional

# Import your context engine
from anion_ct import EventLogger

DEFAULT_SOCKET = os.path.expanduser("~/.anion/aniond.sock")
DEFAULT_DB = os.path.expanduser("~/.anion/context/events.db")

# Safety limits
MAX_REQ_BYTES = 1_000_000  # 1 MB
CONN_TIMEOUT_SEC = 5.0


def _ensure_parent_dir(path: str) -> None:
    parent = os.path.dirname(os.path.expanduser(path))
    if parent:
        os.makedirs(parent, exist_ok=True)


def _safe_unlink(path: str) -> None:
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass


def intent_v0_plan(text: str) -> str:
    """
    Deterministic intent router v0.
    Returns a terminal-compatible THOUGHT/ACTION string.
    """
    t = (text or "").strip()
    tl = t.lower()

    def out(goal: str, plan: list[str], action_type: str, content: str) -> str:
        plan_lines = "\n".join([f"PLAN: {p}" for p in plan[:3]])
        return (
            f"THOUGHT: GOAL: {goal}\n"
            f"{plan_lines}\n"
            f"ACTION: {action_type}: {content}"
        )

    # 0) Explicit tool invocation passthrough: memory_search("x"), files_find(...), logs_summarize(...)
    m = re.match(r'^\s*(memory_search|files_find|logs_summarize)\s*\((.*)\)\s*$',
                 t, flags=re.IGNORECASE)
    if m:
        tool = m.group(1)
        args = m.group(2).strip()
        return out("run tool", ["Pass through explicit tool call unchanged"], "TOOL", f"{tool}({args})")

    # 1) Natural language memory search
    # Examples:
    #   "search memory for aniond"
    #   "find in memory aniond"
    m = re.search(r'\b(search|find)\s+(in\s+)?memory\s+(for\s+)?(.+)$', tl)
    if m:
        q = (m.group(4) or "").strip().strip('"\'')

        if q:
            return out("search memory", ["Use memory_search tool"], "TOOL", f'memory_search("{q}")')

    # "memory search aniond"
    m = re.search(r'^\s*memory\s+search\s+(.+)$', tl)
    if m:
        q = (m.group(1) or "").strip().strip('"\'')

        if q:
            return out("search memory", ["Use memory_search tool"], "TOOL", f'memory_search("{q}")')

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
        return out(f"create {name}", ["Create the file with touch"], "SHELL", f"touch ~/{name}")

    # rename A to B
    m = re.search(r"\brename\s+([^\s]+)\s+to\s+([^\s]+)\b", tl)
    if m:
        a = m.group(1).strip().strip("'\"")
        b = m.group(2).strip().strip("'\"")
        return out(f"rename {a} to {b}", ["Use mv to rename"], "SHELL", f"mv ~/{a} ~/{b}")

    # fallback: let local model handle it
    return out("route to AI model", ["No deterministic intent matched"], "CHAT",
               "I’m not sure deterministically. Falling back to AI planner.")

def intent_v1_plan(text: str) -> dict:
    t = (text or "").strip()
    tl = t.lower()

    # Explicit tool passthrough
    m = re.match(r'^\s*(memory_search|files_find|logs_summarize)\s*\((.*)\)\s*$', t, re.I)
    if m:
        return {
            "goal": "run tool",
            "plan": ["User explicitly invoked a tool"],
            "action": {"type": "TOOL", "content": f"{m.group(1)}({m.group(2).strip()})"},
            "risk": "SAFE",
            "confidence": 1.0,
            "route": "DETERMINISTIC",
        }

    if re.search(r"\b(list|show)\s+(files|dir|directory)\b", tl):
        return {
            "goal": "list files",
            "plan": ["Run ls -la"],
            "action": {"type": "SHELL", "content": "ls -la"},
            "risk": "SAFE",
            "confidence": 0.95,
            "route": "DETERMINISTIC",
        }

    if re.search(r"\bdisk usage|free space|\bdf\b", tl):
        return {
            "goal": "check disk usage",
            "plan": ["Run df -h"],
            "action": {"type": "SHELL", "content": "df -h"},
            "risk": "SAFE",
            "confidence": 0.95,
            "route": "DETERMINISTIC",
        }

    m = re.search(r"\bcreate\s+(a\s+)?file\s+called\s+([^\s]+)\b", tl)
    if m:
        name = m.group(2).strip().strip("'\"")
        return {
            "goal": f"create file {name}",
            "plan": ["Create file using touch"],
            "action": {"type": "SHELL", "content": f"touch ~/{name}"},
            "risk": "MODERATE",
            "confidence": 0.9,
            "route": "DETERMINISTIC",
        }

    m = re.search(r"\brename\s+([^\s]+)\s+to\s+([^\s]+)\b", tl)
    if m:
        a, b = m.group(1), m.group(2)
        return {
            "goal": f"rename {a} to {b}",
            "plan": ["Rename file using mv"],
            "action": {"type": "SHELL", "content": f"mv ~/{a} ~/{b}"},
            "risk": "MODERATE",
            "confidence": 0.9,
            "route": "DETERMINISTIC",
        }

    # ----------------------------
    # Practical deterministic rules
    # ----------------------------

    # A) "find python files importing X"
    m = re.search(r'\bfind\s+python\s+files\s+(?:that\s+)?import(?:ing)?\s+([a-zA-Z0-9_\.]+)\b', tl)
    if m:
        mod = m.group(1).strip()
        pat = rf'^\s*(from\s+{re.escape(mod)}\b|import\s+{re.escape(mod)}\b)'
        cmd = f"rg -n -S --glob '*.py' \"{pat}\" ."
        return {
            "goal": f"find python files importing {mod}",
            "plan": ["Search for import statements using ripgrep in *.py files"],
            "action": {"type": "SHELL", "content": cmd},
            "risk": "SAFE",
            "confidence": 0.92,
            "route": "DETERMINISTIC",
        }

    # B) "search repo for X" / "search project for X" / "grep X"
    m = re.search(r'\b(search|grep)\s+(repo|repository|project|codebase|code)\s+(for\s+)?(.+)$', t, flags=re.IGNORECASE)
    if m:
        q = (m.group(4) or "").strip().strip('"\'')

        if q:
            cmd = f"rg -n -S --hidden --glob '!.git/*' \"{q}\" ."
            return {
                "goal": f"search repo for {q}",
                "plan": ["Search across the repo using ripgrep"],
                "action": {"type": "SHELL", "content": cmd},
                "risk": "SAFE",
                "confidence": 0.9,
                "route": "DETERMINISTIC",
            }

    # Also catch "search for X"
    m = re.search(r'^\s*search\s+for\s+(.+)$', t, flags=re.IGNORECASE)
    if m:
        q = (m.group(1) or "").strip().strip('"\'')

        if q:
            cmd = f"rg -n -S --hidden --glob '!.git/*' \"{q}\" ."
            return {
                "goal": f"search repo for {q}",
                "plan": ["Search across the repo using ripgrep"],
                "action": {"type": "SHELL", "content": cmd},
                "risk": "SAFE",
                "confidence": 0.82,
                "route": "DETERMINISTIC",
            }

    # C) "show last N lines of FILE" / "tail N FILE"
    m = re.search(r'\b(show\s+)?last\s+(\d+)\s+lines\s+of\s+(.+)$', t, flags=re.IGNORECASE)
    if m:
        n = int(m.group(2))
        path = (m.group(3) or "").strip().strip('"\'')

        n = max(1, min(n, 5000))

        if not re.search(r'[;&|`$<>]', path):
            cmd = f"tail -n {n} -- {path}"
            return {
                "goal": f"show last {n} lines of {path}",
                "plan": ["Use tail to display the last lines"],
                "action": {"type": "SHELL", "content": cmd},
                "risk": "SAFE",
                "confidence": 0.9,
                "route": "DETERMINISTIC",
            }

    m = re.search(r'^\s*tail\s+(\d+)\s+(.+)$', t, flags=re.IGNORECASE)
    if m:
        n = int(m.group(1))
        path = (m.group(2) or "").strip().strip('"\'')

        n = max(1, min(n, 5000))

        if not re.search(r'[;&|`$<>]', path):
            cmd = f"tail -n {n} -- {path}"
            return {
                "goal": f"tail {path}",
                "plan": ["Use tail to display the last lines"],
                "action": {"type": "SHELL", "content": cmd},
                "risk": "SAFE",
                "confidence": 0.9,
                "route": "DETERMINISTIC",
            }
    # D) "show recent activity / history / recent events"
    m = re.search(r'\b(show|list|what(’|\'|)s|what is)?\s*(my\s+)?(recent|latest)\s+(activity|actions|events|history)\b', tl)
    if m:
        return {
            "goal": "show recent activity",
            "plan": ["Fetch latest events from daemon history"],
            "action": {"type": "TOOL", "content": "events_tail(20)"},
            "risk": "SAFE",
            "confidence": 0.9,
            "route": "DETERMINISTIC",
        }

    # E) "last N commands" / "recent commands"
    m = re.search(r'\b(last|recent)\s+(\d+)?\s*(commands|cmds)\b', tl)
    if m:
        n = int(m.group(2) or 20)
        n = max(1, min(n, 200))
        return {
            "goal": f"show last {n} commands",
            "plan": ["Fetch latest terminal events"],
            # args: (n, source, contains)
            "action": {"type": "TOOL", "content": f"events_tail({n},\"terminal\",\"\")"},
            "risk": "SAFE",
            "confidence": 0.9,
            "route": "DETERMINISTIC",
        }

    # F) "why was that blocked" / "show blocked"
    if re.search(r'\b(why\s+was\s+that\s+blocked|show\s+blocked|blocked\s+commands)\b', tl):
        return {
            "goal": "show blocked commands",
            "plan": ["Fetch recent events mentioning BLOCKED"],
            "action": {"type": "TOOL", "content": "events_tail(30,\"\",\"BLOCKED\")"},
            "risk": "SAFE",
            "confidence": 0.85,
            "route": "DETERMINISTIC",
        }

    # G) "undo that" / "undo last"
    if re.match(r'^\s*undo(\s+that|\s+last)?\s*$', t, flags=re.IGNORECASE):
        return {
            "goal": "undo last action",
            "plan": ["Get the most recent undo hint from history"],
            "action": {"type": "TOOL", "content": "undo_apply()"},
            "risk": "SAFE",
            "confidence": 0.88,
            "route": "DETERMINISTIC",
        }

    # Fallback → AI model
    return {
        "goal": "route to AI model",
        "plan": ["No deterministic match"],
        "action": {"type": "CHAT", "content": "Fallback to AI planner"},
        "risk": "SAFE",
        "confidence": 0.3,
        "route": "LOCAL_PLANNER",
    }

def policy_check_cmd(cmd: str) -> Dict[str, Any]:
    """
    Lightweight command risk classifier (daemon-side).
    Returns: {risk: SAFE|MODERATE|DANGEROUS, confirm_required: bool, reasons: [..]}
    """
    s = (cmd or "").strip()
    sl = s.lower()

    reasons = []
    risk = "SAFE"
    allow = True
    deny_reason = None

    # empty / no-op
    if not s:
        return {"risk": "SAFE", "confirm_required": False, "reasons": ["empty command"]}

    # obvious dangerous keywords / disk operations
    dangerous_patterns = [
        "mkfs", "fdisk", "parted", "cryptsetup", "dd ", " dd", "wipefs",
        "shutdown", "reboot", "poweroff", "halt", "init 0",
        "systemctl poweroff", "systemctl reboot",
        ":(){ :|:& };:",  # fork bomb
    ]
    if any(p in sl for p in dangerous_patterns):
        risk = "DANGEROUS"
        allow = False
        deny_reason = "Blocked: high-risk system/disk/power operation"        
        reasons.append("system/disk/power operation")

    # sudo is not automatically dangerous, but it raises risk
    if sl.startswith("sudo ") or " sudo " in sl:
        if risk != "DANGEROUS":
            risk = "MODERATE"
        reasons.append("uses sudo")

    # destructive file ops
    # rm -rf, recursive delete, deleting root-ish locations
    if "rm " in sl:
        if "-rf" in sl or " -r" in sl or " --recursive" in sl:
            risk = "DANGEROUS"
            reasons.append("recursive delete (rm -r/-rf)")
            allow = False
            deny_reason = "Blocked: recursive delete"
        else:
            if risk != "DANGEROUS":
                risk = "MODERATE"
            reasons.append("file deletion (rm)")

        # common high-risk targets
        high_risk_targets = [" /", " /home", " /etc", " /usr", " /var", " ~/.ssh", " /boot"]
        if any(t in sl for t in high_risk_targets):
            risk = "DANGEROUS"
            reasons.append("high-risk delete target")
            allow = False
            deny_reason = "Blocked: recursive delete targeting critical path"            

    # overwrite / truncate via redirection
    if " >" in s or "1>" in s:
        # allow harmless "echo ... > file" still moderate
        if risk != "DANGEROUS":
            risk = "MODERATE"
        reasons.append("output redirection may overwrite files")

    # chmod/chown can be risky when recursive
    if sl.startswith("chmod ") or " chmod " in sl or sl.startswith("chown ") or " chown " in sl:
        if "-r" in sl or " -r " in sl or "--recursive" in sl:
            risk = "MODERATE" if risk != "DANGEROUS" else risk
            reasons.append("recursive permission/owner change")
        else:
            if risk == "SAFE":
                risk = "MODERATE"
            reasons.append("permission/owner change")

    # package installs / system changes
    pkg_patterns = ["apt install", "apt-get install", "dnf install", "pacman -s", "pip install", "npm install"]
    if any(p in sl for p in pkg_patterns):
        if risk == "SAFE":
            risk = "MODERATE"
        reasons.append("installs packages / modifies system state")

    # git operations: usually safe-ish, but destructive ones moderate
    if sl.startswith("git "):
        if any(x in sl for x in ["reset --hard", "clean -fd", "checkout -f"]):
            if risk != "DANGEROUS":
                risk = "MODERATE"
            reasons.append("destructive git operation")

    confirm_required = (risk != "SAFE")
    if not reasons:
        reasons = ["no risky patterns detected"]

    return {
        "allow": bool(allow),
        "deny_reason": deny_reason,
        "risk": risk,
        "confirm_required": bool(confirm_required),
        "reasons": reasons,
    }

def handle_request(req: Dict[str, Any], logger: EventLogger) -> Dict[str, Any]:
    """
    Minimal RPC router.
    """
    t0 = time.time()
    op = req.get("op", "")
    payload = req.get("payload", {}) or {}

    try:
        if op == "ping":
            return {"ok": True, "data": {"pong": True, "ts": time.time()}}

        elif op == "log_event":
            # Option A:
            # - source must stay in {'app','terminal','ai','system'}
            # - anything else goes into meta (subsystem/op_name/etc)
            source = payload.get("source", "app")
            event = payload.get("event", "")
            meta = payload.get("meta", {}) or {}

            subsystem = payload.get("subsystem")          # e.g. "test", "git", "fs", "ui"
            op_name = payload.get("op_name")              # avoid clashing with RPC field "op"

            if subsystem:
                meta.setdefault("subsystem", subsystem)
            if op_name:
                meta.setdefault("op", op_name)

            logger.log_event(source, event, meta)
            return {"ok": True, "data": {"logged": True}}


        elif op == "search":
            q = (payload.get("query", "") or "").strip()
            k = int(payload.get("k", 8) or 8)
            mode = (payload.get("mode", "keyword") or "keyword").strip()

            if mode in ("hybrid", "files_hybrid"):
                rows = logger.search_files_hybrid(q, k=k)
            elif mode in ("files", "files_keyword", "keyword_files"):
                rows = logger.search_files_keyword(q, k=k)
            else:
                rows = logger.search_keyword(q, k=k)

            return {"ok": True, "data": {"rows": rows}}

        elif op == "summarize_recent":
            limit = int(payload.get("limit", 20) or 20)
            items = logger.fetch_summaries(limit=limit)
            stitched = "\n".join(
                (r.get("summary", "") or "").strip()
                for r in items
                if (r.get("summary") or "").strip()
            )
            return {"ok": True, "data": {"items": items, "summary": stitched}}
            
        elif op == "events_tail":
            # payload: {n, source?, contains?, include_telemetry?}
            n = int(payload.get("n", 20) or 20)
            source = (payload.get("source") or "").strip()
            contains = (payload.get("contains") or "").strip()
            include_telemetry = bool(payload.get("include_telemetry", False))

            import sqlite3

            dbp = str(getattr(logger, "db_path", DEFAULT_DB))
            con = sqlite3.connect(os.path.expanduser(dbp))
            con.row_factory = sqlite3.Row
            cur = con.cursor()

            where = []
            args = []

            if source:
                where.append("source = ?")
                args.append(source)

            if contains:
                where.append("(event LIKE ? OR metadata LIKE ?)")
                args.extend([f"%{contains}%", f"%{contains}%"])

            # 🔴 DEFAULT: exclude telemetry
            if not include_telemetry:
                where.append(
                    "NOT (source='system' AND json_extract(metadata,'$.subsystem')='telemetry')"
                )

            wh = ("WHERE " + " AND ".join(where)) if where else ""
            cur.execute(
                f"""
                SELECT id, timestamp, source, event, metadata
                FROM events
                {wh}
                ORDER BY id DESC
                LIMIT ?
                """,
                (*args, n),
            )
            rows = [dict(r) for r in cur.fetchall()]
            con.close()

            return {"ok": True, "data": {"rows": rows}}


        elif op == "intent_v0":
            text = payload.get("text", "") or ""
            client = payload.get("client", "unknown")
            intent_string = intent_v0_plan(text)
            logger.log_event("ai", "intent_v0", {"text": text, "client": client})
            return {"ok": True, "data": {"intent_string": intent_string}}

        elif op == "intent_v1":
            text = payload.get("text", "") or ""
            client = payload.get("client", "unknown")
            intent = intent_v1_plan(text)
            logger.log_event("ai", "intent_v1", {"text": text, "client": client, "intent": intent})
            return {"ok": True, "data": intent}

        elif op == "policy_check":
            # payload: {cmd, cwd(optional)}
            cmd = payload.get("cmd", "") or ""
            cwd = payload.get("cwd", None)

            out = policy_check_cmd(cmd)
            # log as system/app event (Option A: keep source strict, use subsystem)
            logger.log_event("system", "policy_check", {
                "subsystem": "policy",
                "cmd": cmd,
                "cwd": cwd,
                "risk": out.get("risk"),
                "confirm_required": out.get("confirm_required"),
                "reasons": out.get("reasons", []),
                "allow": out.get("allow"),
                "deny_reason": out.get("deny_reason"),

            })
            return {"ok": True, "data": out}

        elif op == "receipt_log":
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
                "undo" : payload.get("undo")
            }
            meta.setdefault("subsystem", "receipt")
            meta.setdefault("op", "exec")
            logger.log_event("terminal", nl, meta)
            return {"ok": True, "data": {"logged": True}}

        else:
            return {"ok": False, "error": f"Unknown op: {op}"}

    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}

    finally:
        try:
            logger.log_event("system", "aniond_rpc", {"subsystem": "telemetry", "op": op, "duration": time.time() - t0})
        except Exception:
            pass


class UnixSocketServer:
    def __init__(self, sock_path: str, logger: EventLogger):
        self.sock_path = os.path.expanduser(sock_path)
        self.logger = logger
        self._stop = threading.Event()

    def serve_forever(self) -> None:
        _ensure_parent_dir(self.sock_path)
        _safe_unlink(self.sock_path)

        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            try:
                s.bind(self.sock_path)
                os.chmod(self.sock_path, 0o600)
                s.listen(50)
            except Exception as e:
                print(f"[aniond] Failed to bind/listen on {self.sock_path}: {e}", file=sys.stderr)
                raise

            while not self._stop.is_set():
                try:
                    conn, _ = s.accept()
                    conn.settimeout(CONN_TIMEOUT_SEC)
                except Exception:
                    continue
                threading.Thread(target=self._handle_conn, args=(conn,), daemon=True).start()

    def _handle_conn(self, conn: socket.socket) -> None:
        with conn:
            data = b""
            while True:
                try:
                    chunk = conn.recv(65536)
                except socket.timeout:
                    break
                if not chunk:
                    break

                data += chunk
                if len(data) > MAX_REQ_BYTES:
                    resp = {"ok": False, "error": "Request too large"}
                    conn.sendall(json.dumps(resp).encode("utf-8"))
                    return

                # One JSON request per connection; stop when it parses
                try:
                    json.loads(data.decode("utf-8"))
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


def main() -> None:
    sock_path = os.path.expanduser(os.environ.get("ANIOND_SOCK", DEFAULT_SOCKET))
    db_path = os.path.expanduser(os.environ.get("ANIOND_DB", DEFAULT_DB))

    _ensure_parent_dir(sock_path)
    _ensure_parent_dir(db_path)

    logger = EventLogger(db_path=db_path)
    logger.log_event("system", "aniond_start", {"sock": sock_path, "db": db_path})

    server = UnixSocketServer(sock_path, logger)
    server.serve_forever()


if __name__ == "__main__":
    main()
