#!/usr/bin/env python3
"""
Anion Phase T — Super Terminal Engine

Context-aware, intent-driven, predictive execution surface.
Integrates: semantic threads, deep context, cross-device, resource control,
time travel, triage.

This module provides the intelligence layer that transforms the existing
terminal into a Super Terminal without breaking shell capability.
"""

import os
import re
import sys
import json
import time
import threading
from typing import Any, Dict, List, Optional, Tuple
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

# ── Lazy imports for subsystems ──

def _try_import(fn):
    try:
        return fn()
    except Exception:
        return None

def _iso_now():
    return datetime.now().strftime("%Y-%m-%dT%H:%M:%SZ")


# ── Shell Command Detection ──

# Known shell commands / prefixes that should bypass intent routing
SHELL_COMMANDS = {
    "ls", "cd", "pwd", "cat", "head", "tail", "grep", "rg", "find", "fd",
    "cp", "mv", "rm", "mkdir", "rmdir", "touch", "chmod", "chown", "chgrp",
    "ln", "df", "du", "mount", "umount", "ps", "top", "htop", "btop",
    "kill", "killall", "pkill", "nice", "renice", "nohup",
    "echo", "printf", "tee", "wc", "sort", "uniq", "cut", "tr", "sed",
    "awk", "xargs", "env", "export", "unset", "source", "which", "whereis",
    "whoami", "id", "uname", "hostname", "date", "uptime", "free",
    "ip", "ss", "ping", "curl", "wget", "ssh", "scp", "rsync",
    "tar", "zip", "unzip", "gzip", "gunzip", "bzip2",
    "git", "svn", "hg", "make", "cmake", "gcc", "g++", "rustc", "cargo",
    "python", "python3", "pip", "pip3", "node", "npm", "npx",
    "docker", "podman", "systemctl", "journalctl",
    "apt", "apt-get", "dpkg", "snap", "flatpak", "dnf", "pacman", "yay",
    "nano", "vim", "vi", "emacs", "less", "more", "man", "info",
    "sudo", "su", "dmesg", "lsof", "strace", "ltrace",
    "pytest", "go", "java", "javac", "ruby", "perl",
}

SHELL_PREFIXES = [
    "./", "/", "~/",
]

PIPE_REDIRECT_CHARS = {"|", ">", "<", "&", ";", "&&", "||"}


def looks_like_shell_command(text: str) -> bool:
    """Fast (<1ms) heuristic to detect shell commands vs natural language."""
    t = text.strip()
    if not t:
        return False

    # Starts with known path prefix
    for pfx in SHELL_PREFIXES:
        if t.startswith(pfx):
            return True

    # Contains pipe/redirect operators
    for ch in PIPE_REDIRECT_CHARS:
        if ch in t:
            return True

    # First token is a known command
    tokens = t.split()
    first = tokens[0].lower()
    # Strip sudo prefix
    if first == "sudo" and len(tokens) > 1:
        first = tokens[1].lower()

    # 'find' is ambiguous — shell usage has flags (-name, -type) or paths
    # NL usage is like 'find the auth module'
    if first == "find":
        rest = t[len(tokens[0]):].strip()
        if rest.startswith("-") or rest.startswith("/") or rest.startswith("."):
            return True
        # No flags/paths = likely NL intent
        return False

    if first in SHELL_COMMANDS:
        return True

    # Flags pattern: starts with -
    if t.startswith("-"):
        return True

    # Variable assignment: FOO=bar
    if re.match(r'^[A-Z_][A-Z_0-9]*=', t):
        return True

    return False


# ── Intent Classification ──

class IntentType:
    SHELL = "shell"
    CONTINUE = "continue"
    FIX_ERROR = "fix_error"
    OPEN_TASK = "open_task"
    FIND = "find"
    SNAPSHOT = "snapshot"
    UNDO = "undo"
    RESTORE = "restore"
    RESOURCE = "resource"
    CLEAN = "clean"
    ORGANIZE = "organize"
    RUN_TESTS = "run_tests"
    DEPLOY = "deploy"
    STATUS = "status"
    EXPLAIN = "explain"
    WHAT_CHANGED = "what_changed"
    SHOW_RELATED = "show_related"
    GENERAL_NL = "general_nl"


# Intent patterns: (regex, intent_type, extract_groups)
INTENT_PATTERNS = [
    # Continue / resume
    (r"^(?:continue|resume)(?:\s+(?:my\s+)?work)?$", IntentType.CONTINUE, []),
    (r"^continue\s+(.+)$", IntentType.CONTINUE, ["target"]),

    # Fix error
    (r"^fix\s+(?:this\s+)?(?:error|bug|issue|problem)s?$", IntentType.FIX_ERROR, []),
    (r"^(?:what(?:'s| is)\s+(?:wrong|the error|this error))", IntentType.FIX_ERROR, []),
    (r"^debug\s+(?:this|it)$", IntentType.FIX_ERROR, []),

    # Run tests — smart resolved via thread context
    (r"^run\s+(?:the\s+)?tests?$", IntentType.RUN_TESTS, []),
    (r"^test\s+(?:this|it|everything)$", IntentType.RUN_TESTS, []),
    (r"^run\s+tests?\s+(?:for|in|on)\s+(.+)$", IntentType.RUN_TESTS, ["target"]),

    # Deploy
    (r"^deploy\s+(?:this|it)?$", IntentType.DEPLOY, []),
    (r"^deploy\s+(?:to\s+)?(.+)$", IntentType.DEPLOY, ["target"]),

    # Status / what happened
    (r"^(?:show\s+)?status$", IntentType.STATUS, []),
    (r"^what(?:'s| is)\s+(?:happening|going on|the status)$", IntentType.STATUS, []),
    (r"^show\s+me\s+what\s+happened$", IntentType.STATUS, []),

    # Explain
    (r"^explain\s+(?:this|that|it)$", IntentType.EXPLAIN, []),
    (r"^explain\s+(?:the\s+)?last\s+(?:command|error|output)$", IntentType.EXPLAIN, []),
    (r"^what\s+(?:did\s+that|does\s+this)\s+do$", IntentType.EXPLAIN, []),

    # What changed / show related
    (r"^what\s+changed$", IntentType.WHAT_CHANGED, []),
    (r"^what\s+(?:files?\s+)?(?:did\s+I\s+)?change[d]?$", IntentType.WHAT_CHANGED, []),
    (r"^show\s+(?:recent\s+)?changes$", IntentType.WHAT_CHANGED, []),
    (r"^show\s+related\s+files$", IntentType.SHOW_RELATED, []),

    # Open task / semantic navigation
    (r"^open\s+(?:the\s+)?(.+?)(?:\s+(?:work|task|thread|project))?$", IntentType.OPEN_TASK, ["target"]),

    # Time travel
    (r"^snapshot\s+(?:this|now|current)$", IntentType.SNAPSHOT, []),
    (r"^(?:save|checkpoint)\s+(?:this|now|current|state)$", IntentType.SNAPSHOT, []),
    (r"^undo\s+(?:changes|last|that)$", IntentType.UNDO, []),
    (r"^restore\s+(?:yesterday|last\s+(?:session|version))$", IntentType.RESTORE, []),
    (r"^go\s+back$", IntentType.UNDO, []),

    # Resource
    (r"^(?:why\s+is\s+(?:the\s+)?(?:system|computer|machine)\s+slow|system\s+slow)$", IntentType.RESOURCE, []),
    (r"^focus\s+compute$", IntentType.RESOURCE, []),
    (r"^(?:what(?:'s| is)\s+using\s+(?:cpu|memory|ram|disk|resources?))", IntentType.RESOURCE, []),
    (r"^(?:speed\s+up|boost|optimize)\s+(?:this|system|performance)$", IntentType.RESOURCE, []),

    # Triage / cleanup
    (r"^clean\s+(?:up\s+)?(?:downloads|files|duplicates?|temp)$", IntentType.CLEAN, []),
    (r"^find\s+duplicates?$", IntentType.CLEAN, []),
    (r"^organize\s+(?:my\s+)?files$", IntentType.ORGANIZE, []),
    (r"^(?:clear|remove)\s+(?:old|stale|temp)\s+files$", IntentType.CLEAN, []),

    # Find concept (must be last — broad catch)
    (r"^find\s+(.+)$", IntentType.FIND, ["query"]),
    (r"^search\s+(?:for\s+)?(.+)$", IntentType.FIND, ["query"]),
    (r"^where\s+is\s+(.+)$", IntentType.FIND, ["query"]),
    (r"^locate\s+(.+)$", IntentType.FIND, ["query"]),
]


def classify_intent(text: str) -> Tuple[str, Dict[str, str]]:
    """Classify user input into an intent type.
    Returns (intent_type, extracted_params).
    """
    t = text.strip().lower()
    if not t:
        return IntentType.GENERAL_NL, {}

    if looks_like_shell_command(text):
        return IntentType.SHELL, {}

    for pattern, intent, groups in INTENT_PATTERNS:
        m = re.match(pattern, t, re.IGNORECASE)
        if m:
            params = {}
            for i, name in enumerate(groups):
                try:
                    params[name] = m.group(i + 1)
                except (IndexError, AttributeError):
                    pass
            return intent, params

    return IntentType.GENERAL_NL, {}


# ── Context Builder ──

class TerminalContext:
    """Aggregates context from all Anion subsystems for terminal use."""

    def __init__(self):
        self._daemon_client = None
        self._lock = threading.Lock()
        self._cache = {}
        self._cache_ts = 0.0
        self._cache_ttl = 3.0

    def _get_client(self):
        if self._daemon_client is None:
            try:
                from aniond_client import AnionDClient
                self._daemon_client = AnionDClient(timeout=3.0)
            except Exception:
                pass
        return self._daemon_client

    def get_active_thread(self) -> Optional[Dict]:
        """Get the currently active semantic thread."""
        try:
            from aniond_client import call
            resp = call("awareness_context", timeout=3.0)
            if resp.get("ok"):
                ctx = resp.get("data", {})
                ws = ctx.get("workspace", "")
                # Try to get ambient thread
                resp2 = call("thread_ambient", {"workspace": ws}, timeout=3.0)
                if resp2.get("ok") and resp2.get("data"):
                    return resp2["data"]
        except Exception:
            pass
        return None

    def get_deep_context(self) -> Optional[Dict]:
        """Get deep context (AT-SPI / OCR visible content)."""
        try:
            from anion_deep_context import DeepContextEngine
            engine = DeepContextEngine()
            card = engine.build_context_card()
            if card.get("deep_context_available"):
                return card
        except Exception:
            pass
        return None

    def get_workspace(self) -> str:
        """Get current workspace path."""
        return os.getcwd()

    def get_recent_files(self, limit: int = 5) -> List[str]:
        """Get recently modified files in workspace."""
        ws = self.get_workspace()
        files = []
        try:
            for root, dirs, fnames in os.walk(ws):
                dirs[:] = [d for d in dirs if not d.startswith('.') and d not in
                           {'node_modules', '__pycache__', '.git', 'venv', '.venv'}]
                for f in fnames:
                    fp = os.path.join(root, f)
                    try:
                        files.append((os.path.getmtime(fp), fp))
                    except OSError:
                        pass
                if len(files) > 500:
                    break
        except Exception:
            pass
        files.sort(reverse=True)
        return [f[1] for f in files[:limit]]

    def get_last_error(self) -> Optional[str]:
        """Get the last command error from history."""
        try:
            from aniond_client import call
            resp = call("events_tail", {"n": 5, "source": "terminal"}, timeout=2.0)
            if resp.get("ok"):
                rows = resp.get("data", {})
                if isinstance(rows, dict):
                    rows = rows.get("rows", [])
                for ev in rows:
                    meta = ev.get("metadata", {})
                    if isinstance(meta, str):
                        try:
                            meta = json.loads(meta)
                        except Exception:
                            meta = {}
                    if meta.get("exit_code", 0) != 0:
                        return meta.get("stderr", ev.get("event", ""))
        except Exception:
            pass
        return None

    def get_cross_device_state(self) -> Optional[Dict]:
        """Check if same thread is active on another device."""
        try:
            from aniond_client import call
            resp = call("cross_device_state", timeout=2.0)
            if resp.get("ok"):
                return resp.get("data")
        except Exception:
            pass
        return None

    def build_full_context(self) -> Dict[str, Any]:
        """Build full context snapshot for intent routing."""
        now = time.time()
        with self._lock:
            if now - self._cache_ts < self._cache_ttl and self._cache:
                return self._cache.copy()

        ctx = {
            "workspace": self.get_workspace(),
            "recent_files": self.get_recent_files(5),
            "ts": _iso_now(),
        }

        # Thread (non-blocking)
        thread = self.get_active_thread()
        if thread:
            ctx["active_thread"] = thread

        # Deep context
        deep = self.get_deep_context()
        if deep:
            ctx["deep_context"] = deep

        with self._lock:
            self._cache = ctx
            self._cache_ts = now

        return ctx

    def build_prompt_context(self) -> str:
        """Build a compact context string for LLM prompt injection."""
        ctx = self.build_full_context()
        lines = []

        thread = ctx.get("active_thread")
        if thread:
            slug = thread.get("slug") or thread.get("thread_label") or ""
            if slug:
                lines.append(f"Active thread: {slug}")

        ws = ctx.get("workspace", "")
        if ws:
            lines.append(f"Workspace: {ws}")

        recent = ctx.get("recent_files", [])
        if recent:
            basenames = [os.path.basename(f) for f in recent[:3]]
            lines.append(f"Recent files: {', '.join(basenames)}")

        deep = ctx.get("deep_context")
        if deep and deep.get("visible_task"):
            lines.append(f"Visible: {deep['visible_task']}")

        if not lines:
            return ""
        return "Terminal context:\n" + "\n".join(f"- {l}" for l in lines)


# ── Predictive Suggestions ──

class PredictiveSuggestions:
    """Generates contextual suggestions before user types."""

    MAX_SUGGESTIONS = 2

    def __init__(self, context: TerminalContext):
        self.context = context
        self._last_suggestions = []
        self._last_ts = 0.0
        self._cooldown = 10.0  # seconds between suggestion refreshes
        self._suppressed = False

    def suppress(self):
        """Suppress suggestions (user typing fast)."""
        self._suppressed = True

    def unsuppress(self):
        self._suppressed = False

    def generate(self, last_cmd: str = "", last_rc: int = 0,
                 last_stderr: str = "") -> List[Dict[str, str]]:
        """Generate up to 2 high-confidence suggestions."""
        if self._suppressed:
            return []

        now = time.time()
        if now - self._last_ts < self._cooldown:
            return self._last_suggestions

        suggestions = []

        # After error: suggest fix
        if last_rc != 0 and last_stderr:
            suggestions.append({
                "label": "Fix this error",
                "action": "fix this error",
                "trigger": "error",
                "confidence": 0.85,
            })

        # Thread resume
        ctx = self.context.build_full_context()
        thread = ctx.get("active_thread")
        if thread:
            slug = thread.get("slug") or thread.get("thread_label") or ""
            if slug:
                suggestions.append({
                    "label": f"Continue {slug}",
                    "action": "continue",
                    "trigger": "thread",
                    "confidence": 0.7,
                })

        # After test run, suggest re-run
        if last_cmd and ("pytest" in last_cmd or "test" in last_cmd.lower()):
            if last_rc == 0:
                suggestions.append({
                    "label": "Run tests again",
                    "action": last_cmd,
                    "trigger": "test_rerun",
                    "confidence": 0.6,
                })
            else:
                # Failed test: suggest explain
                suggestions.append({
                    "label": "Explain failure",
                    "action": "explain this",
                    "trigger": "test_explain",
                    "confidence": 0.8,
                })

        # After git commit, suggest push
        if last_cmd and last_rc == 0 and "git commit" in last_cmd:
            suggestions.append({
                "label": "Push changes",
                "action": "git push",
                "trigger": "git_push",
                "confidence": 0.7,
            })

        # After file edit (detected via recent mtime), suggest run tests
        recent = ctx.get("recent_files", [])
        if recent and not last_cmd:
            # Check if any file was modified in last 30 seconds
            try:
                newest_mtime = os.path.getmtime(recent[0])
                if time.time() - newest_mtime < 30:
                    basename = os.path.basename(recent[0])
                    if basename.endswith(('.py', '.js', '.ts', '.rs', '.go')):
                        suggestions.append({
                            "label": f"Run tests (edited {basename})",
                            "action": "run tests",
                            "trigger": "file_edit",
                            "confidence": 0.65,
                        })
            except Exception:
                pass

        # Cross-device continuity
        xdev = ctx.get("cross_device")
        if xdev and xdev.get("active_elsewhere"):
            dev = xdev.get("device_name", "another device")
            suggestions.append({
                "label": f"Continue from {dev}",
                "action": "continue",
                "trigger": "cross_device",
                "confidence": 0.75,
            })

        # Cap and sort by confidence
        suggestions.sort(key=lambda s: s.get("confidence", 0), reverse=True)
        suggestions = suggestions[:self.MAX_SUGGESTIONS]

        self._last_suggestions = suggestions
        self._last_ts = now
        return suggestions


# ── Intent Handlers ──

class SuperTerminalHandlers:
    """Handles Phase T intent actions using Anion subsystems."""

    def __init__(self, context: TerminalContext):
        self.context = context

    def handle_continue(self, params: Dict) -> Dict[str, Any]:
        """Handle 'continue' / 'resume' intent."""
        target = params.get("target", "")
        ctx = self.context.build_full_context()
        thread = ctx.get("active_thread")

        result = {"intent": "continue", "ok": True}

        if thread:
            slug = thread.get("slug") or thread.get("thread_label") or "work"
            result["message"] = f"Continuing {slug} thread"
            # Get thread files
            try:
                from aniond_client import call
                resp = call("thread_files", {"slug": slug}, timeout=3.0)
                if resp.get("ok"):
                    files = resp.get("data", {}).get("files", [])
                    result["files"] = [f.get("canonical_path", "") for f in files[:5]]
                    result["message"] += f"\nRelevant files: {len(files)}"
            except Exception:
                pass
        else:
            result["message"] = "No active thread found. Starting fresh."

        # Check cross-device
        xdev = self.context.get_cross_device_state()
        if xdev and xdev.get("active_elsewhere"):
            dev = xdev.get("device_name", "another device")
            mins = xdev.get("minutes_ago", 0)
            result["cross_device"] = f"You were working on this on {dev} {mins} minutes ago"

        return result

    def handle_fix_error(self, params: Dict) -> Dict[str, Any]:
        """Handle 'fix this error' intent using deep context."""
        result = {"intent": "fix_error", "ok": True}

        # Get deep context for visible error
        deep = self.context.get_deep_context()
        if deep and deep.get("visible_task"):
            result["visible_error"] = deep["visible_task"]

        # Get last terminal error (prioritize fast-path memory, fallback to db)
        last_err = params.get("_last_stderr") or self.context.get_last_error()
        if last_err:
            result["last_error"] = last_err[:500]

        error_text = result.get("visible_error") or result.get("last_error") or ""

        if error_text:
            # Build a plan
            result["message"] = f"I see an error:\n{error_text[:200]}"
            result["plan"] = [
                "Identify the failing file and line",
                "Analyze the error cause",
                "Suggest a fix",
            ]
            result["needs_approval"] = True
        else:
            result["message"] = "No visible error found. Can you describe the issue?"
            result["ok"] = False

        return result

    def handle_snapshot(self, params: Dict) -> Dict[str, Any]:
        """Handle 'snapshot this' intent."""
        result = {"intent": "snapshot", "ok": False}
        try:
            from aniond_client import call
            ws = self.context.get_workspace()
            resp = call("time_travel_snapshot", {
                "scope_type": "workspace",
                "paths": [ws],
                "trigger": "user_request",
            }, timeout=60.0)
            if resp.get("ok"):
                data = resp.get("data", {})
                result["ok"] = True
                result["message"] = f"Snapshot created: {data.get('label', 'saved')}"
                result["snapshot_id"] = data.get("snapshot_id")
            else:
                result["message"] = resp.get("error", "Snapshot failed")
        except Exception as e:
            result["message"] = f"Snapshot unavailable: {e}"
        return result

    def handle_restore(self, params: Dict) -> Dict[str, Any]:
        """Handle 'restore' / 'undo changes' intent."""
        result = {"intent": "restore", "ok": False}
        try:
            from aniond_client import call
            resp = call("time_travel_list", {"limit": 5}, timeout=5.0)
            if resp.get("ok"):
                snaps = resp.get("data", {}).get("snapshots", [])
                if snaps:
                    latest = snaps[0]
                    result["ok"] = True
                    result["message"] = (
                        f"Found snapshot: {latest.get('label', '')}\n"
                        f"Created: {latest.get('created_at', '')}\n\n"
                        "Restore this snapshot?"
                    )
                    result["snapshot_id"] = latest.get("id")
                    result["needs_approval"] = True
                    result["plan"] = [
                        "Create safety backup of current state",
                        f"Restore from: {latest.get('label', '')}",
                    ]
                else:
                    result["message"] = "No snapshots found."
            else:
                result["message"] = "Time travel unavailable."
        except Exception as e:
            result["message"] = f"Restore unavailable: {e}"
        return result

    def handle_resource(self, params: Dict) -> Dict[str, Any]:
        """Handle resource control intents."""
        result = {"intent": "resource", "ok": False}
        try:
            from aniond_client import call
            resp = call("resource_snapshot", timeout=3.0)
            if resp.get("ok"):
                data = resp.get("data", {})
                cpu = data.get("cpu_percent", 0)
                mem = data.get("memory_percent", 0)
                top = data.get("top_processes", [])

                lines = [f"CPU: {cpu:.0f}%  Memory: {mem:.0f}%"]
                if top:
                    lines.append("\nTop consumers:")
                    for p in top[:5]:
                        lines.append(
                            f"  {p.get('name','?')}: "
                            f"CPU {p.get('cpu_percent',0):.0f}% "
                            f"MEM {p.get('memory_percent',0):.0f}%"
                        )

                # Check for pressure
                resp2 = call("resource_pressure", timeout=3.0)
                if resp2.get("ok") and resp2.get("data"):
                    pressure = resp2["data"]
                    if pressure.get("pressures"):
                        lines.append("\n⚠ System under pressure:")
                        for p in pressure["pressures"]:
                            lines.append(f"  {p.get('message', '')}")
                        result["plan"] = [
                            "Reduce background app CPU priority",
                            "Prioritize current process",
                        ]
                        result["needs_approval"] = True

                result["ok"] = True
                result["message"] = "\n".join(lines)
            else:
                result["message"] = "Resource monitor unavailable."
        except Exception as e:
            result["message"] = f"Resource info unavailable: {e}"
        return result

    def handle_clean(self, params: Dict) -> Dict[str, Any]:
        """Handle triage/cleanup intents."""
        result = {"intent": "clean", "ok": False}
        try:
            from aniond_client import call
            # Scan downloads
            scan_path = os.path.expanduser("~/Downloads")
            resp = call("triage_scan", {"paths": [scan_path]}, timeout=15.0)

            if resp.get("ok"):
                data = resp.get("data", {})
                scans = data if isinstance(data, list) else [data]
                total = sum(s.get("files_scanned", 0) for s in scans)

                # Check duplicates
                resp2 = call("triage_duplicates", timeout=5.0)
                dupes = []
                if resp2.get("ok"):
                    dupes = resp2.get("data", {}).get("groups", [])

                lines = [f"Scanned {total} files in {scan_path}"]
                plan = []

                if dupes:
                    lines.append(f"Found {len(dupes)} duplicate groups")
                    plan.append(f"Review {len(dupes)} duplicate file groups")

                # Old files
                resp3 = call("triage_old_files", {"paths": [scan_path]}, timeout=5.0)
                old = []
                if resp3.get("ok"):
                    old = resp3.get("data", [])
                if old:
                    lines.append(f"Found {len(old)} stale files")
                    plan.append(f"Move {len(old)} stale files to review trash")

                if plan:
                    plan.append("Keep latest versions")
                    result["plan"] = plan
                    result["needs_approval"] = True

                result["ok"] = True
                result["message"] = "\n".join(lines)
            else:
                result["message"] = "Triage scan unavailable."
        except Exception as e:
            result["message"] = f"Cleanup unavailable: {e}"
        return result

    def handle_open_task(self, params: Dict) -> Dict[str, Any]:
        """Handle 'open <task>' semantic navigation."""
        target = params.get("target", "") or params.get("query", "")
        result = {"intent": "open_task", "ok": False}
        if not target:
            result["message"] = "What would you like to open or find?"
            return result

        try:
            tl = target.lower()
            if "just made" in tl or "recently" in tl or "latest" in tl:
                recent = self.context.get_recent_files(limit=3)
                if recent:
                    result["ok"] = True
                    result["message"] = "Found recently modified files:"
                    result["files"] = recent
                    return result

            from aniond_client import call
            # Search threads
            resp = call("thread_search", {"query": target}, timeout=5.0)
            if resp.get("ok"):
                threads = resp.get("data", {}).get("threads", [])
                if threads:
                    t = threads[0]
                    slug = t.get("slug", "")
                    result["ok"] = True
                    result["message"] = f"Opening thread: {slug}"
                    result["thread"] = t
                    # Get thread files
                    resp2 = call("thread_files", {"slug": slug}, timeout=3.0)
                    if resp2.get("ok"):
                        files = resp2.get("data", {}).get("files", [])
                        result["files"] = [f.get("canonical_path", "") for f in files[:10]]
                    return result

            # Fallback: file search
            resp = call("files_search", {"query": target, "k": 5}, timeout=5.0)
            if resp.get("ok"):
                results = resp.get("data", {}).get("results", [])
                if results:
                    result["ok"] = True
                    result["message"] = f"Found files matching '{target}':"
                    result["files"] = [r.get("path", "") for r in results[:5]]
                    return result

            result["message"] = f"No threads or files found for '{target}'"
        except Exception as e:
            result["message"] = f"Search unavailable: {e}"
        return result

    def handle_run_tests(self, params: Dict) -> Dict[str, Any]:
        """Smart-resolve 'run tests' using thread context."""
        result = {"intent": "run_tests", "ok": True}
        target = params.get("target", "")
        ws = self.context.get_workspace()

        # Detect test framework from workspace
        cmd = None
        if target:
            cmd = f"pytest {target}"
        elif os.path.exists(os.path.join(ws, "pytest.ini")) or \
             os.path.exists(os.path.join(ws, "pyproject.toml")) or \
             os.path.exists(os.path.join(ws, "setup.py")):
            cmd = "pytest -v"
        elif os.path.exists(os.path.join(ws, "package.json")):
            cmd = "npm test"
        elif os.path.exists(os.path.join(ws, "Cargo.toml")):
            cmd = "cargo test"
        elif os.path.exists(os.path.join(ws, "Makefile")):
            cmd = "make test"
        elif os.path.exists(os.path.join(ws, "go.mod")):
            cmd = "go test ./..."
        else:
            cmd = "pytest -v"

        # Thread-aware: narrow scope if active thread has a path
        thread = self.context.get_active_thread()
        if thread and not target:
            slug = thread.get("slug") or ""
            if slug:
                result["thread_context"] = slug

        result["message"] = f"Running tests in {os.path.basename(ws)}"
        result["shell_command"] = cmd
        result["plan"] = [f"Execute: {cmd}", "Show results"]
        result["auto_execute"] = True  # safe read-only action
        return result

    def handle_what_changed(self, params: Dict) -> Dict[str, Any]:
        """Show recently changed files using git + daemon events."""
        result = {"intent": "what_changed", "ok": True}
        ws = self.context.get_workspace()
        lines = []

        # Git changes
        try:
            import subprocess
            git_r = subprocess.run(
                ["git", "diff", "--stat", "--name-only", "HEAD~5"],
                capture_output=True, text=True, cwd=ws, timeout=5
            )
            if git_r.returncode == 0 and git_r.stdout.strip():
                changed = git_r.stdout.strip().splitlines()[:10]
                lines.append(f"Git changes ({len(changed)} files):")
                for f in changed:
                    lines.append(f"  • {f}")
        except Exception:
            pass

        # Daemon FS events
        try:
            from aniond_client import call
            resp = call("events_tail", {"n": 10, "source": "fs"}, timeout=3.0)
            if resp.get("ok"):
                rows = resp.get("data", {})
                if isinstance(rows, dict):
                    rows = rows.get("rows", [])
                if rows:
                    lines.append(f"\nRecent filesystem events:")
                    for ev in rows[:5]:
                        meta = ev.get("metadata", {})
                        if isinstance(meta, str):
                            try: meta = json.loads(meta)
                            except: meta = {}
                        path = meta.get("path", ev.get("event", ""))
                        lines.append(f"  • {os.path.basename(path)}")
        except Exception:
            pass

        if lines:
            result["message"] = "\n".join(lines)
        else:
            result["message"] = "No recent changes detected."
        return result

    def handle_show_related(self, params: Dict) -> Dict[str, Any]:
        """Show files related to current thread."""
        result = {"intent": "show_related", "ok": False}
        thread = self.context.get_active_thread()
        if thread:
            slug = thread.get("slug") or thread.get("thread_label") or ""
            try:
                from aniond_client import call
                resp = call("thread_files", {"slug": slug}, timeout=5.0)
                if resp.get("ok"):
                    files = resp.get("data", {}).get("files", [])
                    if files:
                        result["ok"] = True
                        lines = [f"Files related to thread '{slug}':"]
                        for f in files[:10]:
                            p = f.get("canonical_path", "") if isinstance(f, dict) else str(f)
                            lines.append(f"  • {os.path.basename(p)}  ({p})")
                        result["message"] = "\n".join(lines)
                        result["files"] = [f.get("canonical_path", "") for f in files[:10]]
                        return result
            except Exception:
                pass
        # Fallback: recent files
        recent = self.context.get_recent_files(8)
        if recent:
            result["ok"] = True
            lines = ["Recently modified files:"]
            for f in recent:
                lines.append(f"  • {os.path.basename(f)}")
            result["message"] = "\n".join(lines)
            result["files"] = recent
        else:
            result["message"] = "No related files found."
        return result

    def handle_explain(self, params: Dict) -> Dict[str, Any]:
        """Explain the last command/error — delegates to LLM with context."""
        result = {"intent": "explain", "ok": True, "use_llm": True}
        # Gather what to explain (prioritize fast-path memory)
        last_err = params.get("_last_stderr") or self.context.get_last_error()
        last_out = params.get("_last_stdout") or ""
        last_cmd = params.get("_last_cmd") or ""
        deep = self.context.get_deep_context()

        if last_err:
            result["llm_prompt"] = (
                f"Explain this terminal error concisely and suggest a fix:\n\n{last_err[:500]}"
            )
            result["message"] = "Analyzing last error..."
        elif last_out and last_cmd:
            result["llm_prompt"] = (
                f"Explain why this command failed (`{last_cmd}`):\n\n{last_out[-1000:]}"
            )
            result["message"] = "Analyzing command failure..."
        elif deep and deep.get("visible_task"):
            result["llm_prompt"] = (
                f"Explain what is happening on screen:\n\n{deep['visible_task'][:500]}"
            )
            result["message"] = "Analyzing visible content..."
        else:
            result["message"] = "Nothing to explain. Run a command first."
            result["use_llm"] = False
            result["ok"] = False
        return result

    def handle_status(self, params: Dict) -> Dict[str, Any]:
        """Show current system/project status."""
        result = {"intent": "status", "ok": True}
        lines = []
        ws = self.context.get_workspace()
        lines.append(f"Workspace: {os.path.basename(ws)}")

        # Thread
        thread = self.context.get_active_thread()
        if thread:
            slug = thread.get("slug") or thread.get("thread_label") or "none"
            lines.append(f"Active thread: {slug}")

        # Git status
        try:
            import subprocess
            git_r = subprocess.run(
                ["git", "status", "--short"],
                capture_output=True, text=True, cwd=ws, timeout=3
            )
            if git_r.returncode == 0:
                changed = [l for l in git_r.stdout.splitlines() if l.strip()]
                branch_r = subprocess.run(
                    ["git", "branch", "--show-current"],
                    capture_output=True, text=True, cwd=ws, timeout=2
                )
                branch = branch_r.stdout.strip() if branch_r.returncode == 0 else "?"
                lines.append(f"Git: {branch} ({len(changed)} uncommitted)")
        except Exception:
            pass

        # Recent files
        recent = self.context.get_recent_files(3)
        if recent:
            names = [os.path.basename(f) for f in recent]
            lines.append(f"Recent: {', '.join(names)}")

        # Cross-device
        xdev = self.context.get_cross_device_state()
        if xdev and xdev.get("active_elsewhere"):
            dev = xdev.get("device_name", "another device")
            lines.append(f"Also active on: {dev}")

        result["message"] = "\n".join(lines)
        return result


# ── Super Terminal Orchestrator ──

class SuperTerminal:
    """Main orchestrator for the Phase T Super Terminal.

    Usage in existing terminal:
        st = SuperTerminal()
        intent, params = st.classify(user_input)
        if intent == "shell":
            # execute normally
        else:
            result = st.handle(intent, params)
            # display result with plan/approval flow
    """

    def __init__(self):
        self.context = TerminalContext()
        self.suggestions = PredictiveSuggestions(self.context)
        self.handlers = SuperTerminalHandlers(self.context)
        self._last_cmd = ""
        self._last_rc = 0
        self._last_stderr = ""
        self._last_stdout = ""

    def classify(self, user_input: str) -> Tuple[str, Dict[str, str]]:
        """Classify user input into intent + params."""
        return classify_intent(user_input)

    def handle(self, intent: str, params: Dict) -> Dict[str, Any]:
        """Route intent to the appropriate handler."""
        handler_map = {
            IntentType.CONTINUE: self.handlers.handle_continue,
            IntentType.FIX_ERROR: self.handlers.handle_fix_error,
            IntentType.SNAPSHOT: self.handlers.handle_snapshot,
            IntentType.UNDO: self.handlers.handle_restore,
            IntentType.RESTORE: self.handlers.handle_restore,
            IntentType.RESOURCE: self.handlers.handle_resource,
            IntentType.CLEAN: self.handlers.handle_clean,
            IntentType.ORGANIZE: self.handlers.handle_clean,
            IntentType.OPEN_TASK: self.handlers.handle_open_task,
            IntentType.RUN_TESTS: self.handlers.handle_run_tests,
            IntentType.WHAT_CHANGED: self.handlers.handle_what_changed,
            IntentType.SHOW_RELATED: self.handlers.handle_show_related,
            IntentType.EXPLAIN: self.handlers.handle_explain,
            IntentType.STATUS: self.handlers.handle_status,
            IntentType.FIND: self.handlers.handle_open_task,  # reuse semantic search
        }

        handler = handler_map.get(intent)
        if handler:
            # Inject fast-path local memory state
            params["_last_cmd"] = self._last_cmd
            params["_last_rc"] = self._last_rc
            params["_last_stderr"] = self._last_stderr
            params["_last_stdout"] = self._last_stdout
            return handler(params)

        return {"intent": intent, "ok": False,
                "message": "Unhandled intent", "fallback": True}

    def get_suggestions(self) -> List[Dict]:
        """Get predictive suggestions for display."""
        return self.suggestions.generate(
            self._last_cmd, self._last_rc, self._last_stderr)

    def record_execution(self, cmd: str, rc: int, stderr: str = "", stdout: str = ""):
        """Record last command execution for suggestion generation."""
        self._last_cmd = cmd
        self._last_rc = rc
        self._last_stderr = stderr[:500]
        self._last_stdout = stdout[:1000]
        # Reset suggestion cooldown after execution
        self.suggestions._last_ts = 0

    def get_thread_label(self) -> str:
        """Get current thread label for prompt display."""
        thread = self.context.get_active_thread()
        if thread:
            return thread.get("slug") or thread.get("thread_label") or ""
        return ""

    def get_prompt_context(self) -> str:
        """Get context string for LLM prompt injection."""
        return self.context.build_prompt_context()

    def format_plan_output(self, result: Dict) -> str:
        """Format a plan result for terminal display."""
        lines = []

        msg = result.get("message", "")
        if msg:
            lines.append(msg)

        plan = result.get("plan")
        if plan:
            lines.append("\nPlan:")
            for step in plan:
                lines.append(f"  - {step}")

        if result.get("needs_approval"):
            lines.append("\n[Proceed] [Cancel]")

        files = result.get("files")
        if files:
            lines.append("\nRelevant files:")
            for f in files[:5]:
                lines.append(f"  {f}")

        xdev = result.get("cross_device")
        if xdev:
            lines.append(f"\n{xdev}")

        return "\n".join(lines)
