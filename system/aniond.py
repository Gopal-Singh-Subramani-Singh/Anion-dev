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
import anion_fs as fs
# Import your context engine
from anion_ct import EventLogger
try:
    # file feed (watchdog-based)
    from anion_ct import start_file_watcher
except Exception:
    start_file_watcher = None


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
    m = re.match(
        r'^\s*(memory_search|files_find|files_search|files_open_snippet|open_snippet|logs_summarize)\s*\((.*)\)\s*$',
        t,
        flags=re.IGNORECASE
    )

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
    # folder summary: "what is this folder X" / "summarize this project X"
    m = re.search(r'^\s*(what\s+is\s+this\s+folder|summarize\s+(this\s+)?(folder|project))\s+(.+)$', tl)
    if m:
        p = (m.group(4) or "").strip().strip('"\'')

        if p:
            return out("summarize folder", ["Use files_search directory summary mode"], "TOOL",
                       f'files_search("{p}", 1, "keyword")')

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
    # show lines A-B of FILE
    m = re.search(
        r'^\s*show\s+lines?\s+(\d+)\s*[-–]\s*(\d+)\s+of\s+(.+)$',
        tl
    )
    if m:
        a = int(m.group(1))
        b = int(m.group(2))
        path = (m.group(3) or "").strip().strip('"').strip("'")

        if a < 1:
            a = 1
        if b < a:
            a, b = b, a

        n_lines = min(400, b - a + 1)

        return {
            "goal": f"show lines {a}-{b} of {path}",
            "plan": ["Open a safe, bounded snippet of the file"],
            "action": {
                "type": "TOOL",
                "content": f'files_open_snippet("{path}", {a}, {n_lines})'
            },
            "risk": "SAFE",
            "confidence": 0.95,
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
    m = re.match(r"^\s*find\s+file\s+(.+)$", text, re.IGNORECASE)
    if m:
        q = m.group(1).strip().strip('"')
        return {
            "goal": f"find file {q}",
            "plan": ["Search indexed files by name"],
            "action": {"type": "TOOL", "content": f'files_search("{q}", 12, "keyword")'},
            "risk": "SAFE",
            "confidence": 0.9,
            "route": "DETERMINISTIC",
        }
    m = re.match(r"^\s*search\s+files\s+for\s+(.+)$", text, re.IGNORECASE)
    if m:
        q = m.group(1).strip().strip('"')
        return {
            "goal": f"search files for {q}",
            "plan": ["Search file contents"],
            "action": {"type": "TOOL", "content": f'files_search("{q}", 12, "keyword")'},
            "risk": "SAFE",
            "confidence": 0.9,
            "route": "DETERMINISTIC",
        }
        # ----------------------------
    # FS v1: Folder summaries (read-only)
    # ----------------------------
    # "summarize this project <path>" / "summarize project <path>"
    m = re.search(r'^\s*(summarize)\s+(this\s+)?(project|repo|repository|folder|directory)\s+(.+)$', t, flags=re.IGNORECASE)
    if m:
        path = (m.group(4) or "").strip().strip('"\'')
        # call files_search with the directory path; anion_fs.py will detect dir and return data.summary
        return {
            "goal": f"summarize {path}",
            "plan": ["Summarize folder structure using filesystem intelligence"],
            "action": {"type": "TOOL", "content": f'files_search("{path}", 1, "keyword")'},
            "risk": "SAFE",
            "confidence": 0.92,
            "route": "DETERMINISTIC",
        }

    # "what is this folder <path>" / "what is this directory <path>"
    m = re.search(r'^\s*what\s+is\s+this\s+(folder|dir|directory)\s+(.+)$', t, flags=re.IGNORECASE)
    if m:
        path = (m.group(2) or "").strip().strip('"\'')
        return {
            "goal": f"describe folder {path}",
            "plan": ["Summarize folder structure using filesystem intelligence"],
            "action": {"type": "TOOL", "content": f'files_search("{path}", 1, "keyword")'},
            "risk": "SAFE",
            "confidence": 0.92,
            "route": "DETERMINISTIC",
        }

    m = re.match(r"^\s*open\s+file\s+(.+)$", text, re.IGNORECASE)
    if m:
        path = m.group(1).strip().strip('"')
        return {
            "goal": f"open file {path}",
            "plan": ["Open a snippet of the file"],
            "action": {"type": "TOOL", "content": f'files_open_snippet("{path}", 1, 120)'},
            "risk": "SAFE",
            "confidence": 0.9,
            "route": "DETERMINISTIC",
        }
    m = re.match(r"^\s*open\s+file\s+(.+)$", text, re.IGNORECASE)
    if m:
        path = m.group(1).strip().strip('"')
        return {
            "goal": f"open file {path}",
            "plan": ["Open a snippet of the file"],
            "action": {"type": "TOOL", "content": f'files_open_snippet("{path}", 1, 120)'},
            "risk": "SAFE",
            "confidence": 0.9,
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
DEFAULT_POLICY_PATH = os.path.expanduser("~/.anion/policy.json")

def load_policy_config(path: str = DEFAULT_POLICY_PATH) -> dict:
    """
    Load ~/.anion/policy.json. If missing or invalid, return sane defaults.
    """
    defaults = {
        "always_confirm": {
            "sudo": True,
            "package_managers": True,
            "git_rewrite": True,
        },
        "deny_regex": [
            # hard deny patterns (can add more later)
            r"(^|\s)rm(\s|$).*-(?:[^\\n]*r[^\\n]*f|[^\\n]*f[^\\n]*r).*([\\s]|^)/(\\s|$)",
            r"(^|\s)(dd|mkfs(\.|$)|wipefs|fdisk|parted)(\s|$)",
        ],
        "deny_reason": "Blocked by policy config",
    }

    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if not os.path.exists(path):
            return defaults
        with open(path, "r", encoding="utf-8") as f:
            cfg = json.load(f)
        if not isinstance(cfg, dict):
            return defaults
        # shallow merge
        out = defaults.copy()
        out.update(cfg)
        return out
    except Exception:
        return defaults

def policy_check_cmd(cmd: str) -> Dict[str, Any]:
    """
    Central policy function. Always returns:
      {allow, deny_reason, risk, confirm_required, reasons}
    """
    s = (cmd or "").strip()

    # --- defaults (MUST always exist) ---
    allow = True
    deny_reason = None
    risk = "SAFE"
    confirm_required = False
    reasons: list[str] = []

    if not s:
        return {
            "allow": False,
            "deny_reason": "Empty command",
            "risk": "DANGEROUS",
            "confirm_required": False,
            "reasons": ["empty command"],
        }

    sl = s.lower()
    cfg = load_policy_config(os.environ.get("ANION_POLICY", DEFAULT_POLICY_PATH))

    # ---- helpers ----
    def set_moderate(reason: str):
        nonlocal risk, confirm_required
        if risk != "DANGEROUS":
            risk = "MODERATE"
        confirm_required = True
        reasons.append(reason)

    def set_danger(reason: str, deny: Optional[str] = None, force_deny: bool = False):
        nonlocal allow, deny_reason, risk, confirm_required
        risk = "DANGEROUS"
        confirm_required = True
        reasons.append(reason)
        if force_deny:
            allow = False
            deny_reason = deny or reason

    # -------------------------
    # HARD DENY (non-negotiable)
    # -------------------------
    # Block recursive delete targeting critical paths
    # Covers: rm -rf /, rm -r /, rm -rf /*, rm -rf ~, rm -rf /home, etc.
    if re.search(r'(^|\s)rm(\s|$)', sl) and re.search(r'(^|\s)-[^\n]*r[^\n]*f|(^|\s)-[^\n]*f[^\n]*r', sl):
        # target checks (very defensive)
        if re.search(r'(\s|^)/(?:\s|$)', sl) or "rm -rf /" in sl:
            set_danger("recursive delete (rm -r/-rf)", force_deny=True, deny="Blocked: recursive delete targeting critical path")
        if re.search(r'(\s|^)/\*', sl):
            set_danger("recursive delete with glob target", force_deny=True, deny="Blocked: recursive delete targeting high-risk glob")
        if re.search(r'(\s|^)\~/?(\s|$)', sl) or "rm -rf ~" in sl:
            set_danger("recursive delete targeting home (~)", force_deny=True, deny="Blocked: recursive delete targeting home directory")

    # Block destructive disk ops
    if re.search(r'\b(dd|mkfs(\.|$)|wipefs|fdisk|parted)\b', sl):
        set_danger("destructive disk operation", force_deny=True, deny="Blocked: destructive disk operation")

    # -------------------------
    # CONFIRM REQUIRED (allowed)
    # -------------------------
    # sudo always confirm (even for SAFE-ish commands)
    if re.search(r'(^|\s)sudo(\s|$)', sl):
        set_moderate("uses sudo")

    # package managers often modify system
    if re.search(r'\b(apt|apt-get|dnf|yum|pacman|zypper)\b', sl):
        set_moderate("package manager command")

    # git operations that rewrite history
    if re.search(r'\bgit\s+(reset\s+--hard|rebase|clean\s+-fd)\b', sl):
        set_moderate("git history/working-tree rewrite")
# Config-driven denies
    try:
        for rx in (cfg.get("deny_regex") or []):
            if re.search(rx, s, flags=re.IGNORECASE):
                set_danger("config deny pattern matched", force_deny=True,
                           deny=(cfg.get("deny_reason") or "Blocked by policy config"))
                break
    except Exception:
        pass

    # If we already hard-denied, keep allow False
    return {
        "allow": allow,
        "deny_reason": deny_reason,
        "risk": risk,
        "confirm_required": confirm_required,
        "reasons": reasons if reasons else ["no risky patterns detected"],
    }
def _db_events_tail(
    logger: EventLogger,
    n: int = 20,
    source: str | None = None,
    contains: str | None = None,
    exclude_telemetry: bool = True,
) -> list[dict]:
    """
    Read last N rows from events table.
    exclude_telemetry=True hides system aniond_rpc telemetry rows by default.
    """
    n = max(1, min(int(n or 20), 500))

    where = []
    args = []

    if source:
        where.append("source = ?")
        args.append(source)

    if contains:
        where.append("(event LIKE ? OR metadata LIKE ?)")
        like = f"%{contains}%"
        args.extend([like, like])

    if exclude_telemetry:
        # hide daemon internal telemetry
        where.append("NOT (source='system' AND event='aniond_rpc' AND json_extract(metadata,'$.subsystem')='telemetry')")

    where_sql = ("WHERE " + " AND ".join(where)) if where else ""
    sql = f"""
        SELECT id, timestamp, source, event, metadata
        FROM events
        {where_sql}
        ORDER BY id DESC
        LIMIT ?
    """

    args.append(n)

    # EventLogger already has _conn + _lock in your CT
    with getattr(logger, "_lock", None) or _DummyLock():
        cur = logger._conn.cursor()
        rows = cur.execute(sql, args).fetchall()

    # normalize to dict
    out = []
    for r in rows:
        try:
            out.append(dict(r))
        except Exception:
            # fallback: row is tuple
            out.append({
                "id": r[0],
                "timestamp": r[1],
                "source": r[2],
                "event": r[3],
                "metadata": r[4],
            })
    return out


class _DummyLock:
    def __enter__(self): return self
    def __exit__(self, *a): return False


def _context_pack_text(blocks: dict) -> str:
    """
    Convert structured blocks into a single prompt-friendly string.
    """
    parts = []

    # terminal recent
    if blocks.get("terminal_recent"):
        parts.append("## Recent terminal actions")
        for r in blocks["terminal_recent"]:
            parts.append(f"- [{r.get('timestamp','')}] {r.get('event','')}")
        parts.append("")

    # terminal errors
    if blocks.get("terminal_errors"):
        parts.append("## Recent terminal errors")
        for r in blocks["terminal_errors"]:
            parts.append(f"- [{r.get('timestamp','')}] {r.get('event','')}")
            md = (r.get("metadata") or "")
            if md:
                parts.append(f"  meta: {md[:400]}")
        parts.append("")

    # undo hints
    if blocks.get("undo_hints"):
        parts.append("## Recent undo hints")
        for u in blocks["undo_hints"]:
            parts.append(f"- {u}")
        parts.append("")

    # summaries
    if blocks.get("summaries"):
        parts.append("## Recent summaries")
        for s in blocks["summaries"]:
            created = s.get("created_at") or s.get("timestamp") or ""
            summary = s.get("summary") or ""
            parts.append(f"- [{created}] {summary}")
        parts.append("")

    return "\n".join(parts).strip()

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
        if op == "events_tail":
            # payload: {n, source(optional), contains(optional), exclude_telemetry(optional)}
            n = int(payload.get("n", 20) or 20)
            source = payload.get("source") or None
            contains = payload.get("contains") or None
            exclude_telemetry = bool(payload.get("exclude_telemetry", True))

            rows = _db_events_tail(
                logger,
                n=n,
                source=source,
                contains=contains,
                exclude_telemetry=exclude_telemetry,
            )
            return {"ok": True, "data": {"rows": rows}}

        if op == "files_search":
            q = str(payload.get("query", "") or "").strip()
            k = int(payload.get("k", 12) or 12)
            mode = str(payload.get("mode", "hybrid") or "hybrid").strip()
            # v1: delegate to filesystem module (no RPC recursion)
            return fs.files_search(logger, q, k=k, mode=mode)

        if op == "files_open_snippet":
            path = str(payload.get("path", "") or "").strip()
            start_line = int(payload.get("start_line", 1) or 1)
            n_lines = int(payload.get("n_lines", 120) or 120)
            res = fs.open_snippet(path, start_line=start_line, n_lines=n_lines)
            if not res.get("ok"):
                return {"ok": False, "error": res.get("error") or "open failed"}
            return {"ok": True, "data": res.get("data") or {}}


        if op == "summaries_latest":
            # payload: {limit}
            limit = int(payload.get("limit", 10) or 10)
            limit = max(1, min(limit, 50))

            # EventLogger already has fetch_summaries(limit=...)
            items = []
            try:
                items = logger.fetch_summaries(limit=limit) or []
            except Exception:
                items = []

            return {"ok": True, "data": {"items": items}}

        if op == "context_pack":
            # payload: {max_terminal, max_errors, max_undo, max_summaries, exclude_telemetry}
            max_terminal = int(payload.get("max_terminal", 12) or 12)
            max_errors = int(payload.get("max_errors", 6) or 6)
            max_undo = int(payload.get("max_undo", 6) or 6)
            max_summaries = int(payload.get("max_summaries", 5) or 5)
            exclude_telemetry = bool(payload.get("exclude_telemetry", True))

            terminal_recent = _db_events_tail(
                logger,
                n=max_terminal,
                source="terminal",
                exclude_telemetry=exclude_telemetry,
            )

            # crude but effective: stderr / blocked / error-ish signals live in metadata string
            terminal_errors = _db_events_tail(
                logger,
                n=max_errors * 4,
                source="terminal",
                contains="stderr",
                exclude_telemetry=exclude_telemetry,
            )[:max_errors]

            # Undo hints come from terminal receipts metadata: {"undo": "..."}
            undo_rows = _db_events_tail(
                logger,
                n=80,
                source="terminal",
                contains='"undo"',
                exclude_telemetry=exclude_telemetry,
            )

            undo_hints = []
            for r in undo_rows:
                md = r.get("metadata") or ""
                try:
                    j = json.loads(md)
                    if isinstance(j, dict) and j.get("undo"):
                        undo_hints.append(str(j["undo"]).strip())
                except Exception:
                    continue
                if len(undo_hints) >= max_undo:
                    break

            summaries = []
            try:
                summaries = (logger.fetch_summaries(limit=max_summaries) or [])
            except Exception:
                summaries = []

            blocks = {
                "terminal_recent": terminal_recent,
                "terminal_errors": terminal_errors,
                "undo_hints": undo_hints,
                "summaries": summaries,
            }
            text = _context_pack_text(blocks)

            return {"ok": True, "data": {"text": text, "blocks": blocks}}

        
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

        elif op == "preflight":
            # payload: {nl, cmd, cwd(optional), client(optional)}
            nl = (payload.get("nl", "") or "").strip()
            cmd = (payload.get("cmd", "") or "").strip()
            cwd = payload.get("cwd", None)
            client = (payload.get("client", "terminal") or "terminal").strip()

            if not cmd:
                return {"ok": False, "error": "preflight: missing cmd"}

            # You already have this helper (used by policy_check)
            out = policy_check_cmd(cmd)

            # audit log
            logger.log_event("system", "preflight", {
                "subsystem": "policy",
                "client": client,
                "nl": nl,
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

    # Optional: enable file feed (watchdog) so CT indexes files continuously
    if os.environ.get("ANION_FILE_FEED", "0") == "1":
        if start_file_watcher is None:
            logger.log_event("system", "file_feed_disabled", {"reason": "start_file_watcher import failed"})
        else:
            try:
                start_file_watcher(logger)
                logger.log_event("system", "file_feed_enabled", {"subsystem": "files"})
            except Exception as e:
                logger.log_event("system", "file_feed_failed", {"error": f"{type(e).__name__}: {e}"})

    server = UnixSocketServer(sock_path, logger)
    server.serve_forever()



if __name__ == "__main__":
    main()
