#!/usr/bin/env python3
from __future__ import annotations

import json
import os
import re
import socket
import sys
import threading
import time
from typing import Any

import anion_fs as fs

# Import your context engine
from anion_ct import EventLogger

# Import planner layer (Phase 3)
from anion_planner import decompose_goal, intent_v1_plan, plan_to_dict

try:
    # file feed (watchdog-based)
    from anion_ct import start_file_watcher
except Exception:
    start_file_watcher = None

# Phase 8A: Workspace and Graph engines for UI integration
try:
    from anion_graph import GraphEngine
    from anion_workspace import WorkspaceEngine
    HAS_WORKSPACE = True
except ImportError:
    HAS_WORKSPACE = False
    GraphEngine = None
    WorkspaceEngine = None

# Phase B: Awareness engine for live system monitoring
try:
    from anion_awareness import AwarenessEngine
    HAS_AWARENESS = True
except ImportError:
    HAS_AWARENESS = False
    AwarenessEngine = None

# Phase C: Continuity engine for cross-session memory
try:
    from anion_continuity import ContinuityEngine
    from assistant.retrieval import MemoryRetrieval
    HAS_CONTINUITY = True
except ImportError:
    HAS_CONTINUITY = False
    ContinuityEngine = None
    MemoryRetrieval = None

# Phase M: In-process message bus for reactive inter-agent coordination
try:
    from anion_message_bus import get_bus as get_message_bus
    HAS_MESSAGE_BUS = True
except ImportError:
    HAS_MESSAGE_BUS = False
    get_message_bus = None

# Phase R: Recovery engine for control-plane state checkpointing
try:
    from anion_recovery import RecoveryEngine
    HAS_RECOVERY = True
except ImportError:
    HAS_RECOVERY = False
    RecoveryEngine = None

# Phase P: Canonical path resolution
try:
    from anion_paths import AnionPaths
    HAS_PATHS = True
except ImportError:
    HAS_PATHS = False
    AnionPaths = None


DEFAULT_SOCKET = os.path.expanduser("~/.anion/aniond.sock")
DEFAULT_DB = os.path.expanduser("~/.anion/context/events.db")

# Safety limits
MAX_REQ_BYTES = 1_000_000  # 1 MB
CONN_TIMEOUT_SEC = 5.0

# Phase 8A: module-level workspace engine (initialized in main())
_workspace_engine = None
_triage_engine = None
_dedup_engine = None
_trash_mgr = None
_resource_monitor = None
_time_travel_engine = None

# Phase B: module-level awareness engine (initialized in main())
_awareness_engine = None

# Phase C: module-level continuity engine (initialized in main())
_continuity_engine = None

# Phase M: module-level message bus (initialized in main())
_message_bus = None

# Phase R: module-level recovery engine (initialized in main())
_recovery_engine = None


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

# intent_v1_plan is now defined in anion_planner.py and imported above.
# The function is intentionally not redefined here to keep aniond.py thin.
# aniond.py still owns intent_v0_plan (legacy single-string output).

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
        "context": {
            "enabled": True,
            "sampling_strategy": "event",
            "poll_interval_ms": 2000,
            "snippet_max_chars": 1024,
            "min_interval_ms": 2000,
            "keep_minutes": 10080,
            "excluded_apps": ["1password", "keepassxc", "seahorse", "kwalletmanager"],
            "excluded_window_titles": ["SSH", "Password", "Keyring", "Incognito", "Private Browsing"],
            "allow_screenshots": False,
            "sanitize_private": True
        }
    }

    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if not os.path.exists(path):
            return defaults
        with open(path, encoding="utf-8") as f:
            cfg = json.load(f)
        if not isinstance(cfg, dict):
            return defaults
        # shallow merge
        out = defaults.copy()
        out.update(cfg)
        return out
    except Exception:
        return defaults

def policy_check_cmd(cmd: str) -> dict[str, Any]:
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

    def set_danger(reason: str, deny: str | None = None, force_deny: bool = False):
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

def handle_request(req: dict[str, Any], logger: EventLogger) -> dict[str, Any]:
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
            # If front-end intent plan approval passes a plan_id
            plan_id = payload.get("plan_id")
            if plan_id:
                approve = bool(payload.get("approve", False))
                logger.log_event("ai", "plan_approved" if approve else "plan_rejected", {"plan_id": plan_id, "approved": approve})
                return {"ok": True, "data": {"plan_id": plan_id, "approved": approve}}

            # Otherwise default to single-command preflight evaluation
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

        # --- Memory Layer: Goals ---

        elif op == "goal_add":
            title = (payload.get("title") or "").strip()
            if not title:
                return {"ok": False, "error": "goal_add: title is required"}
            description = (payload.get("description") or "").strip()
            priority = int(payload.get("priority") or 5)
            goal = logger.goal_add(title=title, description=description, priority=priority)
            return {"ok": True, "data": {"goal": goal}}

        elif op == "goal_update":
            goal_id = payload.get("goal_id")
            if goal_id is None:
                return {"ok": False, "error": "goal_update: goal_id is required"}
            status = payload.get("status") or None
            notes = payload.get("notes")
            updated = logger.goal_update(goal_id=int(goal_id), status=status, notes=notes)
            return {"ok": True, "data": {"updated": updated}}

        elif op == "goals_list":
            status_filter = payload.get("status") or None
            limit = int(payload.get("limit") or 50)
            goals = logger.goals_list(status=status_filter, limit=limit)
            return {"ok": True, "data": {"goals": goals}}

        # --- Memory Layer: Key-Value Memory ---

        elif op == "memory_write":
            key = (payload.get("key") or "").strip()
            if not key:
                return {"ok": False, "error": "memory_write: key is required"}
            value = str(payload.get("value") or "")
            category = (payload.get("category") or "general").strip()
            mem = logger.memory_write(key=key, value=value, category=category)
            return {"ok": True, "data": {"memory": mem}}

        elif op == "memory_recall":
            key = (payload.get("key") or "").strip() or None
            category = (payload.get("category") or "").strip() or None
            limit = int(payload.get("limit") or 50)
            rows = logger.memory_recall(key=key, category=category, limit=limit)
            return {"ok": True, "data": {"rows": rows}}

        elif op == "memory_delete":
            key = (payload.get("key") or "").strip()
            if not key:
                return {"ok": False, "error": "memory_delete: key is required"}
            deleted = logger.memory_delete(key=key)
            return {"ok": True, "data": {"deleted": deleted}}

        # --- Planner Layer ---

        elif op == "plan_goal":
            # Decompose a goal string into steps and store them under a goal_id.
            # payload: {goal_id, goal_text, context?, model?}
            goal_id = payload.get("goal_id")
            goal_text = (payload.get("goal_text") or "").strip()
            if not goal_text:
                return {"ok": False, "error": "plan_goal: goal_text is required"}
            context = (payload.get("context") or "").strip()
            model = (payload.get("model") or "llama3.2:3b").strip()

            steps = decompose_goal(goal_text, context=context, model=model)
            step_dicts = plan_to_dict(steps)

            stored: list = []
            if goal_id is not None:
                try:
                    stored = logger.goal_steps_add(int(goal_id), step_dicts)
                except Exception as e:
                    return {"ok": False, "error": f"plan_goal: storing steps failed: {e}"}

            return {"ok": True, "data": {"steps": stored or step_dicts}}

        elif op == "plan_next_step":
            # Return the next pending step for a goal (lowest step_index with status=pending).
            # payload: {goal_id}
            goal_id = payload.get("goal_id")
            if goal_id is None:
                return {"ok": False, "error": "plan_next_step: goal_id is required"}
            all_steps = logger.goal_steps_list(int(goal_id))
            next_step = next(
                (s for s in all_steps if s.get("status") == "pending"),
                None,
            )
            return {"ok": True, "data": {"step": next_step}}

        elif op == "goal_steps_list":
            # payload: {goal_id}
            goal_id = payload.get("goal_id")
            if goal_id is None:
                return {"ok": False, "error": "goal_steps_list: goal_id is required"}
            steps = logger.goal_steps_list(int(goal_id))
            return {"ok": True, "data": {"steps": steps}}

        elif op == "plan_step_update":
            # Mark a step done/failed and record the result.
            # payload: {step_id, status, result?}
            step_id = payload.get("step_id")
            if step_id is None:
                return {"ok": False, "error": "plan_step_update: step_id is required"}
            status = (payload.get("status") or "").strip()
            if status not in {"pending", "running", "done", "failed", "skipped"}:
                return {"ok": False, "error": f"plan_step_update: invalid status {status!r}"}
            result = str(payload.get("result") or "")
            updated = logger.goal_step_update(int(step_id), status=status, result=result)
            return {"ok": True, "data": {"updated": updated}}

        elif op == "files_snapshot":
            # Phase 4 semantic FS: create a backup of a file
            # payload: {"path": "/absolute/path/to/file"}
            from anion_fs import create_snapshot
            path = payload.get("path")
            if not path:
                return {"ok": False, "error": "files_snapshot requests require 'path'"}

            try:
                res = create_snapshot(path)
                return res
            except Exception as e:
                return {"ok": False, "error": f"Snapshot failed: {e}"}

        elif op == "files_diff":
            # Phase 4 semantic FS: generate a diff and Ollama summary
            # payload: {"old_path": "...", "new_path": "...", "model": "..."}
            from anion_fs import semantic_diff
            op_path = payload.get("old_path")
            np_path = payload.get("new_path")
            model = payload.get("model") or "llama3.2:3b"

            if not op_path or not np_path:
                return {"ok": False, "error": "files_diff requests require 'old_path' and 'new_path'"}

            try:
                res = semantic_diff(old_path=op_path, new_path=np_path, model=model)
                return res
            except Exception as e:
                return {"ok": False, "error": f"Diff failed: {e}"}

        elif op == "fs_backfill_summaries":
            # Phase 4 semantic FS: trigger a background backfill
            # payload: {"model": "...", "max_files": N}
            model = payload.get("model") or "llama3.2:3b"
            max_files = int(payload.get("max_files") or 50)

            try:
                updated = logger.backfill_file_summaries(model=model, max_files=max_files)
                return {"ok": True, "data": {"updated": updated}}
            except Exception as e:
                return {"ok": False, "error": f"Backfill failed: {e}"}

        # --- Phase C: Continuity Engine API ---
        elif op == "continuity_summary":
            if not _continuity_engine:
                return {"ok": False, "error": "ContinuityEngine not available"}
            return {"ok": True, "data": _continuity_engine.get_memory_summary()}

        elif op == "continuity_list":
            if not _continuity_engine:
                return {"ok": False, "error": "ContinuityEngine not available"}
            limit = int(payload.get("limit", 50))
            return {"ok": True, "data": {"items": _continuity_engine.list_memory_items(limit)}}

        elif op == "continuity_delete":
            if not _continuity_engine:
                return {"ok": False, "error": "ContinuityEngine not available"}
            item_id = payload.get("item_id")
            if not item_id:
                return {"ok": False, "error": "Missing item_id"}
            deleted = _continuity_engine.delete_memory_item(item_id)
            return {"ok": True, "data": {"deleted": deleted}}

        elif op == "continuity_reset":
            if not _continuity_engine:
                return {"ok": False, "error": "ContinuityEngine not available"}
            count = _continuity_engine.reset_memory()
            return {"ok": True, "data": {"deleted_count": count}}

        elif op == "run_summarizer":
            # Generate a summary of recent events
            # payload: {"last_n": int, "model": str}
            last_n = payload.get("last_n", 50)
            model = payload.get("model", "qwen2.5-coder:3b")

            try:
                summary = logger.run_summarizer(last_n=last_n, model=model)
                return {"ok": True, "data": {"summary": summary}}
            except Exception as e:
                return {"ok": False, "error": f"Backfill failed: {e}"}

        # ── Phase K: Triage Operations ──

        elif op == "triage_scan":
            if _triage_engine is None:
                return {"ok": False, "error": "Triage engine not available"}
            paths = payload.get("paths", [])
            if not paths:
                return {"ok": False, "error": "triage_scan: paths required"}
            res = _triage_engine.scan_path(paths[0])
            return {"ok": res.get("ok", False), "data": res}

        elif op == "triage_duplicates":
            if _dedup_engine is None:
                return {"ok": False, "error": "Dedup engine not available"}
            groups = _dedup_engine.get_exact_duplicate_groups()
            return {"ok": True, "data": {"groups": list(groups.values()) if isinstance(groups, dict) else groups}}

        elif op == "triage_old_files":
            if _triage_engine is None:
                return {"ok": False, "error": "Triage engine not available"}
            paths = payload.get("paths", [])
            days = payload.get("days")
            res = _triage_engine.find_old_files(paths, days=days)
            return {"ok": True, "data": res}

        # ── Phase K: Resource Operations ──

        elif op == "resource_snapshot":
            if _resource_monitor is None:
                return {"ok": False, "error": "Resource monitor not available"}
            snap = _resource_monitor.snapshot()
            top = _resource_monitor.top_processes(limit=5)
            snap["top_processes"] = top
            return {"ok": True, "data": snap}

        elif op == "resource_pressure":
            if _resource_monitor is None:
                return {"ok": False, "error": "Resource monitor not available"}
            pressure = _resource_monitor.detect_pressure()
            return {"ok": True, "data": pressure or {}}

        # ── Phase K: Time Travel Operations ──

        elif op == "time_travel_snapshot":
            if _time_travel_engine is None:
                return {"ok": False, "error": "Time travel engine not available"}

            # Extract scope fields from payload
            scope_type = payload.get("scope_type", "workspace")
            paths = payload.get("paths", [])
            trigger = payload.get("trigger", "user_request")
            label = payload.get("label", "Manual Snapshot")

            scope = {
                "scope_type": scope_type,
                "scope_id": scope_type,
                "paths": paths,
                "trigger": trigger,
            }
            res = _time_travel_engine.create_snapshot(scope=scope, label=label)
            return {"ok": res.get("ok", False), "data": res}

        elif op == "time_travel_list":
            if _time_travel_engine is None:
                return {"ok": False, "error": "Time travel engine not available"}

            # The UI asks for limits and filters but list_snapshots takes a scope dict
            snaps = _time_travel_engine.list_snapshots(scope=None)
            limit = int(payload.get("limit") or 0)
            if limit > 0:
                snaps = snaps[:limit]
            return {"ok": True, "data": {"snapshots": snaps}}

        elif op == "time_travel_restore":
            if _time_travel_engine is None:
                return {"ok": False, "error": "Time travel engine not available"}

            snap_id = payload.get("snapshot_id")
            if not snap_id:
                return {"ok": False, "error": "snapshot_id required"}

            res = _time_travel_engine.restore_snapshot(snap_id)
            return {"ok": res.get("ok", False), "data": res}

        # ── Phase 8A: Workspace Operations ──

        elif op == "workspace_list":
            if _workspace_engine is None:
                return {"ok": False, "error": "Workspace engine not available"}
            rows = _workspace_engine.list_workspaces()
            return {"ok": True, "data": {"workspaces": rows}}

        elif op == "workspace_get":
            if _workspace_engine is None:
                return {"ok": False, "error": "Workspace engine not available"}
            ws_id = int(payload.get("workspace_id") or 0)
            if not ws_id:
                return {"ok": False, "error": "workspace_get: workspace_id required"}
            ws = _workspace_engine.get_workspace(ws_id)
            return {"ok": True, "data": ws}

        elif op == "workspace_switch":
            if _workspace_engine is None:
                return {"ok": False, "error": "Workspace engine not available"}
            ws_id = int(payload.get("workspace_id") or 0)
            if not ws_id:
                return {"ok": False, "error": "workspace_switch: workspace_id required"}
            ok = _workspace_engine.activate_workspace(ws_id, force=True)
            return {"ok": ok, "data": {"switched": ok}}

        elif op == "workspace_resume":
            if _workspace_engine is None:
                return {"ok": False, "error": "Workspace engine not available"}
            ws_id = int(payload.get("workspace_id") or 0)
            if not ws_id:
                return {"ok": False, "error": "workspace_resume: workspace_id required"}
            result = _workspace_engine.resume_workspace(ws_id)
            return {"ok": True, "data": result}

        elif op == "workspace_pin":
            if _workspace_engine is None:
                return {"ok": False, "error": "Workspace engine not available"}
            ws_id = int(payload.get("workspace_id") or 0)
            ok = _workspace_engine.pin_workspace(ws_id)
            return {"ok": ok, "data": {"pinned": ok}}

        elif op == "workspace_unpin":
            if _workspace_engine is None:
                return {"ok": False, "error": "Workspace engine not available"}
            ok = _workspace_engine.unpin_workspace()
            return {"ok": ok, "data": {"unpinned": ok}}

        # ── Phase 8B+8C: Coordinator Suggestions (Scored) ──

        elif op == "coordinator_suggestions":
            limit = int(payload.get("limit") or 20)
            import sqlite3
            dbp = str(getattr(logger, "db_path", DEFAULT_DB))
            con = sqlite3.connect(os.path.expanduser(dbp))
            con.row_factory = sqlite3.Row
            cur = con.cursor()
            try:
                cur.execute(
                    """SELECT id, timestamp, event, metadata FROM events
                       WHERE (source='system' AND event='system.suggestion_generated')
                          OR (source='ai' AND event='nudge')
                       ORDER BY id DESC LIMIT ?""",
                    (limit,)
                )
                rows = []
                for r in cur.fetchall():
                    meta = {}
                    try:
                        meta = json.loads(r["metadata"]) if r["metadata"] else {}
                    except Exception:
                        pass

                    type_str = meta.get("type") or meta.get("kind") or r["event"]
                    msg_str = meta.get("message") or meta.get("title") or r["event"]

                    rows.append({
                        "type": type_str,
                        "message": msg_str,
                        "ts": (r["timestamp"] or "").replace("T", " ").split("+")[0],
                        "workspace_id": int(meta.get("workspace_id") or 0),
                        "device_id": str(meta.get("device_id") or ""),
                        "confidence_score": float(meta.get("confidence") or 0.8),
                        "source_rule": str(meta.get("source_rule") or meta.get("suggested_cmd") or ""),
                        "suggestion_id": str(meta.get("suggestion_id") or meta.get("nudge_id") or str(r["id"])),
                        "explanation": str(meta.get("detail") or meta.get("evidence") or ""),
                    })
            except Exception:
                rows = []
            finally:
                con.close()
            return {"ok": True, "data": {"suggestions": rows}}

        elif op == "coordinator_scored_suggestions":
            # Phase 8B: Fresh scored suggestions from coordinator engine
            limit = int(payload.get("limit") or 10)
            try:
                from anion_coordinator import CoordinatorEngine
                _coord_engine = CoordinatorEngine(logger, None)
                # Use bus=None — coordinator will use local DB queries only
                scored = _coord_engine.get_scored_suggestions(limit)
                return {"ok": True, "data": {"suggestions": scored}}
            except Exception as e:
                return {"ok": True, "data": {"suggestions": [], "error": str(e)}}

        elif op == "suggestion_feedback":
            # Phase 8B: Record user feedback on a suggestion
            suggestion_id = str(payload.get("suggestion_id") or "")
            suggestion_type = str(payload.get("suggestion_type") or "")
            action = str(payload.get("action") or "dismissed")
            source_rule = str(payload.get("source_rule") or "")
            confidence_score = float(payload.get("confidence_score") or 0.0)

            if action not in ("accepted", "dismissed", "snoozed"):
                return {"ok": False, "error": "Invalid action. Must be: accepted, dismissed, snoozed"}

            now = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if hasattr(dt, 'datetime') else ""
            try:
                import datetime as dt
                now = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            except Exception:
                import time as _t
                now = _t.strftime("%Y-%m-%dT%H:%M:%SZ", _t.gmtime())

            import sqlite3
            dbp = str(getattr(logger, "db_path", DEFAULT_DB))
            con = sqlite3.connect(os.path.expanduser(dbp))
            cur = con.cursor()
            try:
                cur.execute(
                    """INSERT INTO suggestion_feedback
                       (suggestion_type, suggestion_id, action, source_rule, confidence_score, ts)
                       VALUES (?,?,?,?,?,?)""",
                    (suggestion_type, suggestion_id, action, source_rule, confidence_score, now)
                )
                con.commit()
            except Exception:
                pass
            finally:
                con.close()

            # Also log as event for observability
            logger.log_event("system", f"suggestion.{action}", {
                "suggestion_id": suggestion_id,
                "suggestion_type": suggestion_type,
                "action": action,
            })
            return {"ok": True, "data": {"recorded": True}}

        # ── Phase 1 Hardening: Event Feedback ──

        elif op == "event_feedback":
            event_id = payload.get("event_id")
            user_action = str(payload.get("user_action") or "").strip()
            correction_text = str(payload.get("correction_text") or "").strip()

            if event_id is None:
                return {"ok": False, "error": "event_feedback: event_id is required"}

            try:
                result = logger.record_feedback(
                    event_id=int(event_id),
                    user_action=user_action,
                    correction_text=correction_text,
                )
                return {"ok": True, "data": result}
            except ValueError as e:
                return {"ok": False, "error": str(e)}
            except Exception as e:
                return {"ok": False, "error": f"event_feedback failed: {e}"}

        # ── Phase 8C: Memory Operations ──

        elif op == "memory_facts_list":
            fact_type = str(payload.get("fact_type") or "")
            limit = int(payload.get("limit") or 20)
            import sqlite3
            dbp = str(getattr(logger, "db_path", DEFAULT_DB))
            con = sqlite3.connect(os.path.expanduser(dbp))
            con.row_factory = sqlite3.Row
            cur = con.cursor()
            try:
                if fact_type:
                    cur.execute(
                        "SELECT * FROM memory_facts WHERE fact_type=? ORDER BY updated_at DESC LIMIT ?",
                        (fact_type, limit)
                    )
                else:
                    cur.execute(
                        "SELECT * FROM memory_facts ORDER BY updated_at DESC LIMIT ?",
                        (limit,)
                    )
                rows = [dict(r) for r in cur.fetchall()]
            except Exception:
                rows = []
            finally:
                con.close()
            return {"ok": True, "data": {"facts": rows}}

        elif op == "memory_derive":
            try:
                from anion_memory import MemoryEngine
                mem_engine = MemoryEngine(logger)
                derived = mem_engine.derive_facts()
                return {"ok": True, "data": {"derived": derived}}
            except Exception as e:
                return {"ok": False, "error": f"Derivation failed: {e}"}

        elif op == "memory_touch":
            fact_id = int(payload.get("fact_id") or 0)
            if not fact_id:
                return {"ok": False, "error": "memory_touch: fact_id required"}
            try:
                import datetime as dt
                now = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            except Exception:
                import time as _t
                now = _t.strftime("%Y-%m-%dT%H:%M:%SZ", _t.gmtime())

            import sqlite3
            dbp = str(getattr(logger, "db_path", DEFAULT_DB))
            con = sqlite3.connect(os.path.expanduser(dbp))
            cur = con.cursor()
            try:
                cur.execute(
                    """UPDATE memory_facts
                       SET usage_count = COALESCE(usage_count, 0) + 1,
                           last_used = ?,
                           updated_at = ?
                       WHERE id = ?""",
                    (now, now, fact_id)
                )
                ok = cur.rowcount > 0
                con.commit()
            except Exception:
                ok = False
            finally:
                con.close()
            return {"ok": ok, "data": {"touched": ok}}

        elif op == "memory_decay":
            max_age_days = int(payload.get("max_age_days") or 30)
            try:
                from anion_memory import MemoryEngine
                mem_engine = MemoryEngine(logger)
                affected = mem_engine.apply_decay(max_age_days)
                return {"ok": True, "data": {"affected": affected}}
            except Exception as e:
                return {"ok": False, "error": f"Decay failed: {e}"}


        # ── Phase 8A: Context Snapshots ──

        elif op == "context_snapshots":
            limit = int(payload.get("limit") or 30)
            import sqlite3
            dbp = str(getattr(logger, "db_path", DEFAULT_DB))
            con = sqlite3.connect(os.path.expanduser(dbp))
            con.row_factory = sqlite3.Row
            cur = con.cursor()
            try:
                cur.execute(
                    """SELECT id, ts, active_app, active_window_title,
                              focused_text_snippet, full_text_path, metadata
                       FROM context_snapshots
                       ORDER BY id DESC LIMIT ?""",
                    (limit,)
                )
                rows = []
                for r in cur.fetchall():
                    rows.append(dict(r))
            except Exception:
                rows = []
            finally:
                con.close()
            return {"ok": True, "data": {"snapshots": rows}}

        elif op == "context_get":
            snapshot_id = int(payload.get("snapshot_id") or 0)
            if not snapshot_id:
                return {"ok": False, "error": "context_get: snapshot_id required"}
            import sqlite3
            dbp = str(getattr(logger, "db_path", DEFAULT_DB))
            con = sqlite3.connect(os.path.expanduser(dbp))
            con.row_factory = sqlite3.Row
            cur = con.cursor()
            try:
                cur.execute("SELECT * FROM context_snapshots WHERE id=?", (snapshot_id,))
                row = cur.fetchone()
                data = dict(row) if row else {}
            except Exception:
                data = {}
            finally:
                con.close()
            return {"ok": True, "data": data}

        # ── Phase 8A: Plans List ──

        elif op == "plans_list":
            limit = int(payload.get("limit") or 10)
            # Pull recent intent plans from the events log
            import sqlite3
            dbp = str(getattr(logger, "db_path", DEFAULT_DB))
            con = sqlite3.connect(os.path.expanduser(dbp))
            con.row_factory = sqlite3.Row
            cur = con.cursor()
            try:
                cur.execute(
                    """SELECT id, timestamp, event, metadata FROM events
                       WHERE source='ai' AND event IN ('intent_v1', 'intent_v0')
                       ORDER BY id DESC LIMIT ?""",
                    (limit,)
                )
                rows = []
                for r in cur.fetchall():
                    meta = {}
                    try:
                        meta = json.loads(r["metadata"]) if r["metadata"] else {}
                    except Exception:
                        pass
                    intent_data = meta.get("intent") or {}

                    steps = intent_data.get("steps") or []
                    # If an intent has no steps, it's usually just a conversational fallback, not a pending OS plan
                    if not steps:
                        continue

                    plan_event_id = str(r["id"])

                    # Check if this plan was already approved/rejected
                    cur.execute(
                        "SELECT event FROM events WHERE source='ai' AND event IN ('plan_approved', 'plan_rejected') AND metadata LIKE ?",
                        (f'%"{plan_event_id}"%',)
                    )
                    action_row = cur.fetchone()

                    if action_row:
                        status = "APPROVED" if action_row["event"] == "plan_approved" else "REJECTED"
                        approved = (action_row["event"] == "plan_approved")
                    else:
                        status = str(intent_data.get("status") or "CREATED")
                        approved = bool(intent_data.get("approved"))

                    rows.append({
                        "id": plan_event_id,
                        "plan_id": plan_event_id,
                        "query": str(meta.get("text") or ""),
                        "intent": str(intent_data.get("intent") or intent_data.get("intent_class") or r["event"]),
                        "intent_class": str(intent_data.get("intent_class") or ""),
                        "status": status,
                        "approved": approved,
                        "steps": intent_data.get("steps") or [],
                    })
            except Exception:
                rows = []
            finally:
                con.close()
            return {"ok": True, "data": {"plans": rows}}

        # ── Phase B: Awareness Operations ──

        elif op == "awareness_snapshot":
            if _awareness_engine is None:
                return {"ok": False, "error": "Awareness engine not available"}
            snap = _awareness_engine.get_snapshot()
            return {"ok": True, "data": {
                "active_window": snap.active_window,
                "active_window_title": snap.active_window_title,
                "session_minutes": snap.session_minutes,
                "idle_seconds": snap.idle_seconds,
                "idle_state": snap.idle_state,
                "cpu_percent": snap.cpu_percent,
                "ram_percent": snap.ram_percent,
                "time_of_day": snap.time_of_day,
                "hour": snap.hour,
                "recent_files": snap.recent_files,
                "window_switch_count": snap.window_switch_count,
                "timestamp": snap.timestamp,
            }}

        elif op == "awareness_context":
            if _awareness_engine is None:
                return {"ok": False, "error": "Awareness engine not available"}
            ctx = _awareness_engine.get_context_dict()
            return {"ok": True, "data": ctx}

        elif op == "awareness_reset_session":
            if _awareness_engine is None:
                return {"ok": False, "error": "Awareness engine not available"}
            _awareness_engine.reset_session()
            return {"ok": True, "data": {"reset": True}}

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
                except TimeoutError:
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
                try:
                    conn.sendall(json.dumps(resp).encode("utf-8"))
                except (BrokenPipeError, ConnectionResetError):
                    pass
                return

            resp = handle_request(req, self.logger)
            try:
                conn.sendall(json.dumps(resp).encode("utf-8"))
            except (BrokenPipeError, ConnectionResetError):
                pass


def main() -> None:
    sock_path = os.path.expanduser(os.environ.get("ANIOND_SOCK", DEFAULT_SOCKET))
    db_path = os.path.expanduser(os.environ.get("ANIOND_DB", DEFAULT_DB))

    _ensure_parent_dir(sock_path)
    _ensure_parent_dir(db_path)

    logger = EventLogger(db_path=db_path)
    logger.log_event("system", "aniond_start", {"sock": sock_path, "db": db_path})

    # Phase 8A: Initialize workspace engine
    global _workspace_engine
    if HAS_WORKSPACE:
        try:
            graph = GraphEngine(logger)
            _workspace_engine = WorkspaceEngine(logger, graph)
            logger.log_event("system", "workspace_engine_init", {"status": "ok"})
        except Exception as e:
            logger.log_event("system", "workspace_engine_init", {"status": "failed", "error": str(e)})
            _workspace_engine = None

    # Phase C: Initialize continuity engine
    global _continuity_engine
    if HAS_CONTINUITY:
        try:
            retrieval = MemoryRetrieval()
            _continuity_engine = ContinuityEngine(
                event_logger=logger,
                retrieval=retrieval,
                awareness=None, # will be set if awareness exists
                gateway=None,
            )
            logger.log_event("system", "continuity_engine_init", {"status": "ok"})
        except Exception as e:
            logger.log_event("system", "continuity_engine_init", {"status": "failed", "error": str(e)})
            _continuity_engine = None

    # Phase B: Initialize awareness engine
    global _awareness_engine
    if HAS_AWARENESS:
        try:
            def _on_session_reset(reason: str):
                if _continuity_engine:
                    _continuity_engine.on_session_end(reason)

            _awareness_engine = AwarenessEngine(
                event_logger=logger,
                on_session_reset=_on_session_reset
            )

            if _continuity_engine:
                _continuity_engine._awareness = _awareness_engine

            _awareness_engine.start()
            logger.log_event("system", "awareness_engine_init", {"status": "ok"})
        except Exception as e:
            logger.log_event("system", "awareness_engine_init", {"status": "failed", "error": str(e)})
            _awareness_engine = None

    # Phase K: Initialize Triage engines
    global _triage_engine, _dedup_engine, _trash_mgr, _resource_monitor, _time_travel_engine
    try:
        from anion_resource_control import ResourceMonitor
        from anion_time_travel import TimeTravelEngine
        from anion_triage import DeduplicationEngine, TrashManager, TriageEngine
        _triage_engine = TriageEngine(logger)
        _trash_mgr = TrashManager(logger)
        _dedup_engine = DeduplicationEngine(logger)
        _resource_monitor = ResourceMonitor(logger)
        _time_travel_engine = TimeTravelEngine(logger)
        logger.log_event("system", "triage_engine_init", {"status": "ok"})
    except Exception as e:
        logger.log_event("system", "triage_engine_init", {"status": "failed", "error": str(e)})
        _triage_engine = None
        _dedup_engine = None
        _trash_mgr = None
        _resource_monitor = None
        _time_travel_engine = None

    # Phase: Job Runner
    try:
        from anion_job_runner import get_job_runner
        runner = get_job_runner()
        
        # Register a simple test automation
        def test_automation():
            logger.log_event("system", "job_runner", {"info": "Scheduled test automation ran successfully"})
            
        runner.register("test_automation_func", test_automation)
        # Schedule it to run every 60 seconds (only if not already created)
        if not any(j.id == "test-job-001" for j in runner.list_jobs()):
            runner.schedule("test-job-001", "test_automation_func", interval_s=60, enabled=True)
            
        runner.start(tick=1.0)
        logger.log_event("system", "job_runner_init", {"status": "ok"})
    except Exception as e:
        logger.log_event("system", "job_runner_init", {"status": "failed", "error": str(e)})

    # Phase M: Initialize global message bus
    global _message_bus
    if HAS_MESSAGE_BUS:
        try:
            _message_bus = get_message_bus()
            # Publish system lifecycle events on the bus
            _message_bus.publish("system.startup", {"pid": os.getpid(), "sock": sock_path})
            logger.log_event("system", "message_bus_init", {"status": "ok", "replay_size": 256})
        except Exception as e:
            logger.log_event("system", "message_bus_init", {"status": "failed", "error": str(e)})
            _message_bus = None

    # Phase R: Initialize recovery engine with periodic checkpointing
    global _recovery_engine
    if HAS_RECOVERY:
        try:
            _recovery_engine = RecoveryEngine(logger)
            # Capture initial state on startup
            for scope in ("workspace", "plan", "context"):
                _recovery_engine.capture_state(scope, metadata={"trigger": "startup"})
            logger.log_event("system", "recovery_engine_init", {"status": "ok"})
        except Exception as e:
            logger.log_event("system", "recovery_engine_init", {"status": "failed", "error": str(e)})
            _recovery_engine = None

    # Phase P: Log canonical paths for diagnostics
    if HAS_PATHS:
        try:
            mode = AnionPaths.get_mode()
            logger.log_event("system", "paths_init", {
                "mode": mode,
                "install_root": str(AnionPaths.install_root()),
                "data_dir": str(AnionPaths.data_dir()),
                "semantic_mount": str(AnionPaths.semantic_mount()),
            })
        except Exception as e:
            logger.log_event("system", "paths_init", {"status": "failed", "error": str(e)})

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

    # Phase B: Health loop — run server with crash recovery
    while True:
        try:
            server = UnixSocketServer(sock_path, logger)
            server.serve_forever()
        except Exception as e:
            logger.log_event("system", "aniond_crash", {"error": f"{type(e).__name__}: {e}"})
            print(f"[aniond] Crash detected: {e}. Restarting in 1s...", file=sys.stderr)
            time.sleep(1)



if __name__ == "__main__":
    main()
