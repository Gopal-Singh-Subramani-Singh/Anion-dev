#!/usr/bin/env python3
# ANION — AI Shell Wrapper (Local-Only, Smarter Install + Self-Heal)
SUPPRESS_RAW_IF_FILE_TABLE = True   # hide raw lines when table is shown
MAX_TABLE_ROWS = 200
BEGINNER_MODE_DEFAULT = True             # cap rows (for speed/clarity)
import difflib
import getpass
import glob
import importlib.util
import json
import mimetypes
import multiprocessing as mp
import os
import site
import sys

# --- START VENV & PATH AUTO-ACTIVATION ---
# Define the script's directory *first*, so we can always use it
try:
    script_dir = os.path.dirname(os.path.realpath(__file__))
except NameError:
    script_dir = os.path.abspath('.') # Fallback for interactive/other modes

# 1. Add the script's own directory to the path (fixes anion_ct import)
if script_dir not in sys.path:
    sys.path.append(script_dir)

# 2. Check if we need to activate the venv
if sys.prefix == sys.base_prefix:
    # We are NOT in a venv. We need to find and activate it.
    venv_dir = os.path.join(script_dir, '.venv')

    # Build the path to site-packages
    py_version = f"python{sys.version_info.major}.{sys.version_info.minor}"
    site_packages = os.path.join(venv_dir, 'lib', py_version, 'site-packages')

    if os.path.isdir(site_packages):
        # Add the venv's site-packages to the path
        site.addsitedir(site_packages)
# --- END VENV & PATH AUTO-ACTIVATION ---
import pathlib
import re
import shutil
import signal
import subprocess
import time
import traceback
from datetime import datetime, timezone
from datetime import datetime as _dt
from pathlib import Path
from typing import Any

import psutil
import requests
from aniond_client import AnionDLoggerAdapter, call
from rich import box
from rich.align import Align
from rich.console import Console
from rich.layout import Layout
from rich.live import Live
from rich.panel import Panel
from rich.table import Table

sys.path.append(os.path.dirname(os.path.realpath(__file__)))
try:
    from anion_ct import EventLogger
except ImportError:
    print("WARNING: anion_ct.py not found. Context Engine logging is disabled.")
    EventLogger = None
try:
    from aniond_client import AnionDLoggerAdapter
except Exception:
    AnionDLoggerAdapter = None
# (venv activation moved to top)
PLUGINS_DIR = Path(os.path.expanduser("~/.anion_plugins"))
PLUGINS_DIR.mkdir(parents=True, exist_ok=True)
PLUGINS_CONFIG = PLUGINS_DIR / "config.json"

_console = Console()

# ─── anion_term integration ─────────────────────────────────────────
# Optional package that adds AI-layered control-plane behaviour to the
# terminal: persisted file-search history, LLM-aware recovery
# suggestions, risk-aware previews, and token streaming. Each
# integration point falls back to the legacy in-file behaviour if the
# package is missing or any call raises, so the terminal keeps
# working even when something here is broken or absent.
try:
    from anion_term.continuity import (
        build_continuity_prefix as _anion_build_continuity_prefix,
    )
    from anion_term.history import PersistedFileSearchHistory as _AnionFileHistory
    from anion_term.preview import (
        preview_shell_command as _anion_preview_shell_command,
    )
    from anion_term.recovery import (
        ExecutionFailure as _AnionExecutionFailure,
    )
    from anion_term.recovery import (
        suggest_recovery as _anion_suggest_recovery,
    )
    from anion_term.streaming import stream_chat as _anion_stream_chat
    _ANION_TERM_AVAILABLE = True
except Exception as _exc:
    _AnionFileHistory = None  # type: ignore
    _anion_suggest_recovery = None  # type: ignore
    _AnionExecutionFailure = None  # type: ignore
    _anion_preview_shell_command = None  # type: ignore
    _anion_stream_chat = None  # type: ignore
    _anion_build_continuity_prefix = None  # type: ignore
    _ANION_TERM_AVAILABLE = False
    # Non-fatal — the terminal works without these features.
    try:
        print(f"[anion_term] not available: {type(_exc).__name__}: {_exc}")
    except Exception:
        pass

# Lazy singleton so importing this module is cheap and tests can
# replace the instance.
_anion_file_history = None


def _get_file_history():
    """Return the process-wide PersistedFileSearchHistory instance, or
    None if the package is unavailable / DB couldn't be opened."""
    global _anion_file_history
    if not _ANION_TERM_AVAILABLE or _AnionFileHistory is None:
        return None
    if _anion_file_history is None:
        try:
            _anion_file_history = _AnionFileHistory()
        except Exception:
            _anion_file_history = False  # mark as broken, don't retry
    return _anion_file_history if _anion_file_history else None


# Module-level overrides for the continuity prefix injection. Tests
# (and users with a non-default events.db location) can set these
# without touching the function call sites. Defaults of None / 2
# mean: read from anion_term.continuity.DEFAULT_DB_PATH and surface
# the two newest clean summaries.
_ANION_CONTINUITY_DB_PATH: str | None = None
_ANION_CONTINUITY_LIMIT: int = 2


def _anion_continuity_prefix() -> str:
    """Return the continuity prefix text, or '' on any error.

    Pulls recent session summaries from ~/.anion/context/events.db
    and formats them as a markdown block suitable for prepending to
    the system prompt of the chat path. Best-effort: silent when
    anion_term.continuity is unavailable, the DB is missing/locked,
    or anything raises. The terminal must keep working even when
    continuity injection is broken.
    """
    if _anion_build_continuity_prefix is None:
        return ""
    try:
        bundle = _anion_build_continuity_prefix(
            db_path=_ANION_CONTINUITY_DB_PATH,
            limit=_ANION_CONTINUITY_LIMIT,
        )
        return (bundle.prefix_text or "").strip()
    except Exception:
        return ""
# ─── end anion_term integration ─────────────────────────────────────

# ----------------------------
# FS v1: last search cache
# ----------------------------
LAST_FILE_RESULTS: list[dict] = []
LAST_FILE_INDEX: dict[int, dict] = {}  # 1-based index -> result row


def _cache_files_search_results(results: list[dict], k: int = 50) -> None:
    global LAST_FILE_RESULTS, LAST_FILE_INDEX
    LAST_FILE_RESULTS = list(results or [])[: max(1, min(int(k or 50), 200))]
    LAST_FILE_INDEX = {i + 1: r for i, r in enumerate(LAST_FILE_RESULTS)}
    # Mirror to the persisted history DB so `open result N` survives
    # restart. Failure here is non-fatal — in-memory cache above is
    # the source of truth for the current process.
    _hist = _get_file_history()
    if _hist is not None:
        try:
            _hist.record_search("", LAST_FILE_RESULTS)
        except Exception:
            pass


def _get_cached_result_path(idx: int) -> str:
    r = LAST_FILE_INDEX.get(int(idx))
    if isinstance(r, dict):
        path = (r.get("path") or "").strip()
        if path:
            return path
    # In-memory miss (e.g. fresh terminal that hasn't searched yet
    # this process): fall back to the persisted DB so cross-restart
    # `open result N` works against the previous session's results.
    _hist = _get_file_history()
    if _hist is not None:
        try:
            persisted = _hist.get_path_by_index(idx)
            if persisted:
                return persisted
        except Exception:
            pass
    return ""

def _fmt_mtime(ts):
    try:
        return datetime.fromtimestamp(float(ts)).strftime("%Y-%m-%d %H:%M:%S")
    except Exception:
        return str(ts)


def _rewrite_open_result(text: str) -> str | None:
    """
    Rewrite cached-result navigation into explicit tool calls.

    Supported:
      - open result N
      - show lines A-B of result N
      - show line A of result N
    Returns a TOOL-call string like:
      files_open_snippet("path", start_line, n_lines)
    """
    import re

    t = (text or "").strip()

    # open result N  -> first ~200 lines
    m = re.match(r"^\s*open\s+result\s+(\d+)\s*$", t, flags=re.IGNORECASE)
    if m:
        n = int(m.group(1))
        p = _get_cached_result_path(n)
        if not p:
            return None
        return f'files_open_snippet("{p}", 1, 200)'

    # show lines A-B of result N  (supports '-' and '–')
    m = re.match(
        r"^\s*show\s+lines?\s+(\d+)\s*[-–]\s*(\d+)\s+of\s+result\s+(\d+)\s*$",
        t,
        flags=re.IGNORECASE,
    )
    if m:
        a = int(m.group(1))
        b = int(m.group(2))
        n = int(m.group(3))

        if a < 1:
            a = 1
        if b < a:
            a, b = b, a

        p = _get_cached_result_path(n)
        if not p:
            return None

        n_lines = (b - a + 1)
        # hard cap to keep UI snappy
        n_lines = max(1, min(n_lines, 400))
        return f'files_open_snippet("{p}", {a}, {n_lines})'

    # show line A of result N
    m = re.match(
        r"^\s*show\s+line\s+(\d+)\s+of\s+result\s+(\d+)\s*$",
        t,
        flags=re.IGNORECASE,
    )
    if m:
        a = int(m.group(1))
        n = int(m.group(2))
        if a < 1:
            a = 1

        p = _get_cached_result_path(n)
        if not p:
            return None
        return f'files_open_snippet("{p}", {a}, 1)'

    return None


def _fmt_time(ts):
    """
    Returns: 'YYYY-MM-DD HH:MM:SS (X ago)'
    """
    try:
        ts = float(ts)
        dt = datetime.fromtimestamp(ts)
        abs_t = dt.strftime("%Y-%m-%d %H:%M:%S")

        now = datetime.now()
        delta = now - dt
        sec = int(delta.total_seconds())

        if sec < 60:
            rel = f"{sec} seconds ago"
        elif sec < 3600:
            rel = f"{sec // 60} minutes ago"
        elif sec < 86400:
            rel = f"{sec // 3600} hours ago"
        else:
            rel = f"{sec // 86400} days ago"

        return f"{abs_t} ({rel})"
    except Exception:
        return str(ts)

def _rewrite_open_path(text: str) -> str | None:
    """
    Rewrite:
      - open file <path>
      - open <path>
      - show lines A-B of <path>
    into files_open_snippet("path", start, n_lines)
    """
    import re

    t = (text or "").strip()

    # show lines A-B of PATH
    m = re.match(r"^\s*show\s+lines?\s+(\d+)\s*[-–]\s*(\d+)\s+of\s+(.+)\s*$", t, flags=re.IGNORECASE)
    if m:
        a = int(m.group(1)); b = int(m.group(2))
        p = (m.group(3) or "").strip().strip('"').strip("'")
        if b < a: a, b = b, a
        n_lines = max(1, min((b - a + 1), 400))
        return f'files_open_snippet("{p}", {max(1,a)}, {n_lines})'

    # open file PATH
    m = re.match(r"^\s*open\s+file\s+(.+)\s*$", t, flags=re.IGNORECASE)
    if m:
        p = (m.group(1) or "").strip().strip('"').strip("'")
        return f'files_open_snippet("{p}", 1, 200)'

    # open PATH  (only if it looks like a path)
    m = re.match(r"^\s*open\s+(.+)\s*$", t, flags=re.IGNORECASE)
    if m:
        p = (m.group(1) or "").strip().strip('"').strip("'")
        if "/" in p or p.startswith("~") or p.startswith("."):
            return f'files_open_snippet("{p}", 1, 200)'

    return None

def _human_size(bytes_: int) -> str:
    suffixes = ["B","KB","MB","GB","TB"]
    i, f = 0, float(bytes_)
    while f >= 1024 and i < len(suffixes)-1:
        f /= 1024.0; i += 1
    return f"{f:.1f} {suffixes[i]}"

def _shorten(p: str, maxlen=60) -> str:
    if len(p) <= maxlen: return p
    head = maxlen // 2 - 2
    tail = maxlen - head - 3
    return p[:head] + "..." + p[-tail:]

def parse_paths_from_output(stdout: str) -> list[str]:
    paths = []
    for line in stdout.splitlines():
        s = line.strip()
        if not s or s.startswith(("⏱","↪")): continue
        # allow leading ./ from find
        if s.startswith("./"): s = s[2:]
        if os.path.exists(s):
            # keep original relative path when possible
            paths.append(s)
    return paths

def show_files_table(paths: list[str]) -> None:
    table = Table(show_header=True, header_style="bold cyan", box=box.SIMPLE_HEAVY)
    table.add_column("#", justify="right", width=3)
    table.add_column("Name", style="bold")
    table.add_column("Path", overflow="fold")
    table.add_column("Size", justify="right")
    table.add_column("Modified", justify="right")
    table.add_column("Type", justify="right")

    for idx, p in enumerate(paths, 1):
        try:
            st = os.stat(p)
            size = _human_size(st.st_size)
            mtime = _dt.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M")
            name = os.path.basename(p) or p
            mtype = mimetypes.guess_type(p)[0] or ("dir" if os.path.isdir(p) else "file")
            table.add_row(str(idx), name, _shorten(p), size, mtime, mtype)
        except Exception:
            table.add_row(str(idx), os.path.basename(p) or p, _shorten(p), "?", "?", "?")

    _console.print(table)
def _run_tool_string_in_terminal(shell: "AnionShell", tool_call: str) -> dict[str, Any]:
    """
    Execute a TOOL call string like:
      files_open_snippet("path", 1, 120)
    using the SAME parsing logic as your ACTION: TOOL: handler.
    Returns a result dict {returncode, stdout, stderr, duration, _rendered}.
    """
    content = (tool_call or "").strip()
    if not content or "(" not in content or not content.endswith(")"):
        return {"returncode": -1, "stdout": "", "stderr": f"Bad tool syntax: {content}", "duration": 0.0, "_rendered": True}

    func_name, arg_str = content.split("(", 1)
    func_name = (func_name or "").strip()
    arg_str = (arg_str[:-1] if arg_str.endswith(")") else arg_str).strip()

    # Simple arg split like your existing tool handler
    if arg_str:
        args = [a.strip().strip("'\"") for a in arg_str.split(",") if a.strip()]
    else:
        args = []

    t0 = time.time()

    try:
        # ---- re-use your existing tool implementations ----
        if func_name == "files_search":
            query = args[0] if len(args) >= 1 else ""
            k = int(args[1]) if len(args) >= 2 and str(args[1]).strip() else 12
            mode = args[2] if len(args) >= 3 and str(args[2]).strip() else "hybrid"

            ml = (mode or "").strip().lower()
            if ml in ("files_keyword", "name", "filename", "path", "paths"):
                mode = "keyword"
            elif ml in ("files_hybrid", "hybrid", "content", "semantic", "vector"):
                mode = "hybrid"
            elif ml not in ("keyword", "hybrid"):
                mode = "hybrid"

            resp = call("files_search", {"query": str(query), "k": int(k), "mode": str(mode)}, timeout=8.0)
            if not resp.get("ok"):
                return {"returncode": -1, "stdout": "", "stderr": resp.get("error", "files_search failed"), "duration": time.time()-t0, "_rendered": True}

            data = resp.get("data") or {}
            summ = data.get("summary")

            # folder/project summary formatting
            if summ:
                lines = []
                lines.append(f"Folder: {summ.get('path','')}")
                lines.append(f"Files: {summ.get('file_count',0)}")

                # NEW: top folders
                top_dirs = summ.get("top_dirs") or []
                if top_dirs:
                    lines.append("Top folders:")
                    for it in top_dirs[:8]:
                        lines.append(f"  • {it.get('name')}: {it.get('files',0)} files")

                by_lang = summ.get("by_language") or {}
                if by_lang:
                    lines.append("Languages:")
                    for k_, v_ in list(by_lang.items())[:8]:
                        lines.append(f"  • {k_}: {v_}")

                by_role = summ.get("by_role") or {}
                if by_role:
                    lines.append("Roles:")
                    for k_, v_ in list(by_role.items())[:8]:
                        lines.append(f"  • {k_}: {v_}")

                sig = summ.get("signals") or []
                if sig:
                    lines.append("Signals:")
                    for s in sig[:10]:
                        lines.append(f"  • {s}")

                desc = (summ.get("description") or "").strip()
                if desc:
                    lines.append("\nDescription:")
                    lines.append(desc)

                # clear last result cache for summaries
                try:
                    _cache_files_search_results([], k)
                except Exception:
                    pass

                return {"returncode": 0, "stdout": "\n".join(lines), "stderr": "", "duration": time.time()-t0, "_rendered": True}

            # normal results list
            results = data.get("results") or data.get("rows") or []
            try:
                _cache_files_search_results(results, k)
            except Exception:
                pass

            if not results:
                return {"returncode": 0, "stdout": "(no matches)", "stderr": "", "duration": time.time()-t0, "_rendered": True}

            out_lines = []
            for i, r in enumerate(results[:k], 1):
                p = (r.get("path") or "").strip()
                sc = r.get("score", None)
                role = (r.get("role") or "").strip()
                lang = (r.get("language") or "").strip()
                tag = f"  [{role}{'/' if (role and lang) else ''}{lang}]" if (role or lang) else ""
                if sc is None:
                    line_out = f"{i}. {p}{tag}"
                else:
                    try:
                        line_out = f"{i}. {p}  (score={float(sc):.3f}){tag}"
                    except Exception:
                        line_out = f"{i}. {p}  (score={sc}){tag}"
                why = (r.get("why") or "").strip()
                if why:
                    line_out += f"\n   ↳ {why}"
                out_lines.append(line_out)

            return {"returncode": 0, "stdout": "\n".join(out_lines), "stderr": "", "duration": time.time()-t0, "_rendered": True}

        if func_name == "files_open_snippet":
            path = args[0] if len(args) >= 1 else ""
            start_line = int(args[1]) if len(args) >= 2 and str(args[1]).strip().isdigit() else 1
            n_lines = int(args[2]) if len(args) >= 3 and str(args[2]).strip().isdigit() else 120

            resp = call("files_open_snippet", {"path": path, "start_line": start_line, "n_lines": n_lines}, timeout=6.0)
            if not resp.get("ok"):
                return {"returncode": -1, "stdout": "", "stderr": resp.get("error", "open failed"), "duration": time.time()-t0, "_rendered": True}

            d = resp.get("data") or {}
            header = f"{d.get('path','')}  (lines {d.get('start_line','?')}-{d.get('end_line','?')})"
            text = d.get("text") or ""
            return {"returncode": 0, "stdout": header + "\n" + text, "stderr": "", "duration": time.time()-t0, "_rendered": True}

        return {"returncode": -1, "stdout": "", "stderr": f"Unknown tool: {func_name}", "duration": time.time()-t0, "_rendered": True}

    except Exception as e:
        return {"returncode": -1, "stdout": "", "stderr": f"Tool Error: {type(e).__name__}: {e}", "duration": time.time()-t0, "_rendered": True}

def build_grounded_fs_prompt(summary: dict) -> str:
    import json
    facts = {
        "path": summary.get("path"),
        "file_count": summary.get("file_count"),
        "top_dirs": summary.get("top_dirs"),
        "signals": summary.get("signals"),
        "languages": summary.get("by_language"),
        "roles": summary.get("by_role"),
        "recent_activity": summary.get("recent_activity", [])[:5],
        "heuristic_description": summary.get("description", ""),
    }

    return f"""
You are Anion OS. You write grounded descriptions.

STRICT RULES (do not violate):
- Use ONLY the facts in VERIFIED FILESYSTEM FACTS.
- Do NOT claim things like "open-source", "operating system", "main entry point", or file locations unless explicitly present in the facts.
- If a detail is not in the facts, say "unknown" or "not shown in the summary".
- Do NOT mention any specific filenames unless they appear in recent_activity.
- Output must be <= 8 bullet points.
- Do not use headings, markdown titles, or long paragraphs.

VERIFIED FILESYSTEM FACTS (JSON):
{json.dumps(facts, indent=2)}

Write 5–8 bullets:
- What this folder/repo appears to contain
- How it is structured (top_dirs)
- What is likely important (based on signals + recent_activity)
- One “next step” suggestion
"""



def file_actions_menu(paths: list[str]) -> None:
    if not paths:
        return
    while True:
        _console.print("[dim][o]pen  [r]eveal  [v]iew  [c]opy path  [s]ave list  [n]ext  [q]uit[/dim]")
        choice = input("[file-actions] > ").strip().lower()

        # Exit conditions
        if choice in ("", "n", "q", "quit", "back"):
            break

        try:
            if choice in ("o", "r", "v", "c"):
                sel = input("index (or range like 1-3, or comma list) > ").strip()
                idxs = _expand_indices(sel, len(paths))
                targets = [paths[i - 1] for i in idxs]

            if choice == "o":
                for p in targets:
                    _open_file(p)
            elif choice == "r":
                for p in targets:
                    _reveal_in_folder(p)
            elif choice == "v":
                for p in targets:
                    _view_file_inline(p)
            elif choice == "c":
                joined = "\n".join(os.path.abspath(p) for p in targets)
                _console.print(joined)
            elif choice == "s":
                out = os.path.join(os.path.expanduser("~/.anion_logs"), f"file_list_{int(time.time())}.txt")
                with open(out, "w", encoding="utf-8") as f:
                    for p in paths:
                        f.write(p + "\n")
                _console.print(f"[green]saved → {out}[/green]")
            else:
                _console.print("[yellow]unknown action[/yellow]")

        except Exception as e:
            _console.print(f"[red]{e}[/red]")

def _dedupe_repeated_blocks(text: str) -> str:
    """
    If the model accidentally repeats the entire response,
    keep only the first occurrence.
    """
    t = (text or "").strip()
    if not t or len(t) < 200:
        return t

    half = len(t) // 2
    first = t[:half].strip()
    second = t[half:].strip()

    if first and first == second:
        return first

    return t

def _expand_indices(text: str, maxn: int) -> list[int]:
    res = set()
    for part in text.split(","):
        part = part.strip()
        if "-" in part:
            a,b = part.split("-",1)
            a,b = int(a), int(b)
            for i in range(max(1,a), min(maxn,b)+1): res.add(i)
        elif part.isdigit():
            i = int(part)
            if 1 <= i <= maxn: res.add(i)
    return sorted(res)

def _open_file(path: str):
    # Use xdg-open on Linux
    if shutil.which("xdg-open"): subprocess.Popen(["xdg-open", os.path.abspath(path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    else: _console.print("[yellow]xdg-open not found[/yellow]")

def _reveal_in_folder(path: str):
    folder = path if os.path.isdir(path) else os.path.dirname(path) or "."
    if shutil.which("xdg-open"): subprocess.Popen(["xdg-open", os.path.abspath(folder)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    else: _console.print("[yellow]xdg-open not found[/yellow]")

def _view_file_inline(path: str, max_bytes: int = 200_000):
    if os.path.isdir(path):
        _console.print("[yellow]directory[/yellow]"); return
    try:
        if os.path.getsize(path) > max_bytes:
            _console.print("[yellow]file too large to view inline[/yellow]"); return
        with open(path, encoding="utf-8", errors="replace") as f:
            content = f.read()
        _console.rule(f"[dim]{path}[/dim]")
        _console.print(content)
        _console.rule()
    except Exception as e:
        _console.print(f"[red]{e}[/red]")


# ----------------------- Config -----------------------
OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434")
GENERATE_ENDPOINT = f"{OLLAMA_URL}/api/generate"
# Change the default here:
DEFAULT_MODEL = os.environ.get("ANION_MODEL", "qwen2.5-coder:3b")
HISTORY_PATH = os.path.expanduser("~/.anion_history.jsonl")
LOG_DIR = os.path.expanduser("~/.anion_logs")
os.makedirs(LOG_DIR, exist_ok=True)

DANGEROUS_PATTERNS = [
    r"\brm\s+-rf\s+/(\\s|$)", r"\brm\s+-rf\s+~(\\s|$)", r"\brm\s+-rf\s+\*\b",
    r"\bmkfs\.", r"\bdd\s+if=.+\s+of=/dev/sd\w", r"\bwipefs\b",
    r"\bnvme\s+format\b", r"\b:\(\)\{:\|:&\};:\b", r"\bchmod\s+-R\s+777\s+/\b"
]
INTERACTIVE_PROGS = {
    'nano', 'vim', 'vi', 'emacs', 'joe',
    'top', 'htop', 'btop', 'iotop',
    'less', 'more', 'info', 'man',
    'ssh', 'ftp', 'telnet',
    'python', 'python3', 'ipython',
    'bash', 'sh', 'zsh', 'fish'
}
ANSI = {"reset":"\033[0m","dim":"\033[2m","red":"\033[31m","green":"\033[32m","yellow":"\033[33m","blue":"\033[34m","magenta":"\033[35m","cyan":"\033[36m","bold":"\033[1m"}

def printc(text, color="reset", end="\n"): print(f"{ANSI.get(color,'')}{text}{ANSI['reset']}", end=end)
def now_iso(): return datetime.now().isoformat(timespec="seconds")

def append_history(entry: dict[str, Any]):
    with open(HISTORY_PATH, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")

def load_history(n: int = 15):
    if not os.path.exists(HISTORY_PATH): return []
    rows = []
    with open(HISTORY_PATH, encoding="utf-8") as f:
        for line in f:
            line=line.strip()
            if line: rows.append(json.loads(line))
    return rows[-n:]

def sanitize_ai_output(text: str) -> str:
    if not text: return ""
    text = re.sub(r"```[a-zA-Z]*", "", text).replace("```","").strip()
    first = next((ln for ln in text.splitlines() if ln.strip()), "").strip()
    first = re.sub(r"^\$\s*", "", first)
    first = re.sub(r"^bash\s+-lc\s+", "", first)
    first = re.sub(r"\s+", " ", first).strip()
    return first
def _preflight_paths(cmd: str) -> str | None:
    """
    Detect obvious file/path errors before running shell commands.
    Returns an error message string if execution should be blocked,
    otherwise returns None.
    """
    import os
    import shlex

    try:
        parts = shlex.split(cmd)
    except Exception:
        return None  # if parsing fails, let shell handle it

    if not parts:
        return None

    op = parts[0]

    # mv SOURCE DEST
    if op == "mv" and len(parts) >= 3:
        src = os.path.expanduser(parts[1])
        if not os.path.exists(src):
            return f"Source file not found: {parts[1]}"

    # cp SOURCE DEST
    if op == "cp" and len(parts) >= 3:
        src = os.path.expanduser(parts[1])
        if not os.path.exists(src):
            return f"Source file not found: {parts[1]}"

    # rm TARGET
    if op == "rm" and len(parts) >= 2:
        # skip flags like -rf
        targets = [p for p in parts[1:] if not p.startswith("-")]
        if targets:
            tgt = os.path.expanduser(targets[-1])
            if not os.path.exists(tgt):
                return f"Target not found: {targets[-1]}"

    return None
def _undo_hint_for_cmd(cmd: str) -> str:
    """
    Best-effort undo hints for common filesystem commands.
    Returns "" if unknown.
    """
    s = (cmd or "").strip()
    parts = s.split()
    if not parts:
        return ""

    # ignore sudo wrapper
    if parts[0] == "sudo" and len(parts) > 1:
        parts = parts[1:]

    prog = parts[0]
    args = parts[1:]

    try:
        if prog == "touch" and args:
            return f"rm -f -- {args[-1]}"
        if prog == "mkdir" and args:
            # handle -p
            targets = [a for a in args if not a.startswith("-")]
            if targets:
                return f"rmdir -- {targets[-1]}"
        if prog == "mv" and len(args) >= 2:
            src = args[-2]
            dst = args[-1]
            return f"mv -- {dst} {src}"
        if prog == "cp" and len(args) >= 2:
            dst = args[-1]
            # if recursive copy, safest undo is rm -rf dst
            if any(a in args for a in ["-r", "-R", "--recursive"]):
                return f"rm -rf -- {dst}"
            return f"rm -f -- {dst}"
    except Exception:
        return ""

    return ""

def _risk_level(cmd: str) -> str:
    """
    Heuristic risk tiers:
      SAFE      -> read-only inspection
      MODERATE  -> changes user files / repo state
      DANGEROUS -> system-wide changes or destructive operations
    """
    c = (cmd or "").strip()
    if not c:
        return "SAFE"

    # Hard signals
    if re.search(r"(^|\s)sudo(\s|$)", c):
        return "DANGEROUS"
    if re.search(r"\b(apt|apt-get|dnf|pacman|yay|snap|flatpak)\s+(install|remove|purge|upgrade|update)\b", c):
        return "DANGEROUS"
    if re.search(r"\b(systemctl|service)\s+(start|stop|restart|enable|disable)\b", c):
        return "DANGEROUS"
    if re.search(r"\b(mkfs|wipefs|dd|nvme\s+format)\b", c):
        return "DANGEROUS"
    if re.search(r"\b(chown|chmod)\b", c) and re.search(r"\s/(etc|usr|var|bin|sbin|lib)\b", c):
        return "DANGEROUS"

    # Destructive file ops (even without sudo)
    if re.search(r"\brm(\s|$)", c) or re.search(r"\btruncate(\s|$)", c):
        return "DANGEROUS" if re.search(r"\s(/|/home|/etc|/usr|/var)\b", c) else "MODERATE"

    # Common write operations -> moderate
    if re.search(r"\b(mv|cp|tee|sed\s+-i|perl\s+-pi|python\s+-c)\b", c):
        return "MODERATE"
    if re.search(r"\bgit\s+(commit|reset|rebase|merge|push|checkout)\b", c):
        return "MODERATE"

    # Read-only typicals -> safe
    if re.search(r"^\s*(ls|cat|less|more|head|tail|grep|rg|find|fd|du|df|ps|top|htop|btop|whoami|id|uname|date|uptime|free|ip|ss|lsof|journalctl|dmesg)\b", c):
        return "SAFE"

    # Default conservatively
    return "MODERATE"

import sys

try:
    sys.stdin.flush()
except Exception:
    pass


def _anion_print_preview(cmd: str) -> None:
    """Print a one-line risk-aware preview before destructive commands.

    Best-effort: silent when anion_term.preview is unavailable or
    raises. Callers should invoke this just before _confirm_for_risk
    on commands that have side effects, so the user sees the
    rule-classified risk + a plain-English summary in addition to the
    legacy yellow/red prompt.
    """
    if _anion_preview_shell_command is None:
        return
    try:
        # use_llm_for_high_risk=False keeps this path instant — pure
        # regex classification and rule summary. The terminal can flip
        # to True later when a model handle is wired through.
        p = _anion_preview_shell_command(
            cmd or "", use_llm_for_high_risk=False
        )
        if p.risk == "low":
            return
        marker = "🟡" if p.risk == "medium" else "🔴"
        print(f"{marker} preview ({p.risk}): {p.summary}")
    except Exception:
        # Preview is decorative; never block execution because it broke.
        pass


def _confirm_for_risk(risk: str) -> bool:
    import sys

    if risk == "SAFE":
        return True

    if risk == "MODERATE":
        prompt = "🟡 This will make changes. Proceed? (y/N) > "
        print(prompt, end="", flush=True)
        ans = sys.stdin.readline()
        if not ans:
            return False
        return ans.strip().lower() in ("y", "yes")

    # DANGEROUS
    prompt = "🔴 System-level / risky action. Type YES to proceed > "
    print(prompt, end="", flush=True)
    ans = sys.stdin.readline()
    if not ans:
        return False
    return ans.strip() == "YES"

def run_local_model(prompt: str, model: str | None = None) -> str:
    """
    Grounded narrator for FS summaries.
    Uses the same local Ollama pipeline as the rest of the terminal.
    Returns text (or an __ERR_AI__ string).
    """
    m = model or DEFAULT_MODEL
    return ollama_generate(prompt, m)

def _print_receipt(goal: str, plan: list[str], risk: str, commands: list[str], result: dict):
    badge = {"SAFE": "🟢", "MODERATE": "🟡", "DANGEROUS": "🔴"}.get(risk, "🟡")
    printc(f"\n{badge} Receipt", "dim")
    if goal:
        printc(f"Goal: {goal}", "dim")
    if plan:
        printc("Plan:", "dim")
        for p in plan[:5]:
            printc(f"  • {p}", "dim")
    printc(f"Risk: {badge} {risk}", "dim")
    if commands:
        printc("Commands run:", "dim")
        for c in commands[:8]:
            printc(f"  • {c}", "dim")

    rc = result.get("returncode", result.get("exit_code", 0))
    dur = result.get("duration", None)
    if dur is not None:
        printc(f"Result: exit={rc}  time={dur:.2f}s\n", "dim")
    else:
        printc(f"Result: exit={rc}\n", "dim")


def _extract_thought_block(intent_string: str) -> str:
    """
    Allows THOUGHT to be multi-line up until ACTION.
    """
    m = re.search(r"(?ms)^THOUGHT:\s*(.*?)(?:\nACTION:|\Z)", intent_string)
    return (m.group(1).strip() if m else "")


def _extract_goal_plan_evidence(thought_block: str):
    goal = ""
    plan = []
    evidence = []
    for ln in (thought_block or "").splitlines():
        s = ln.strip()
        if s.upper().startswith("GOAL:"):
            goal = s.split(":", 1)[1].strip()
        elif s.upper().startswith("PLAN:"):
            rest = s.split(":", 1)[1].strip()
            if rest:
                plan.append(rest)
        elif s.upper().startswith("EVIDENCE:"):
            ev = s.split(":", 1)[1].strip()
            if ev:
                evidence.append(ev)
        elif s.startswith("-") and plan:
            # allow bullet continuation after a PLAN: line
            plan.append(s.lstrip("-").strip())
    return goal, plan, evidence

def is_dangerous(cmd: str) -> bool:
    for pat in DANGEROUS_PATTERNS:
        if re.search(pat, cmd): return True
    return False

# -------------------- Shell Helpers -------------------
def monitor_live(refresh=0.5, exit_key="q"):
    """
    Live Rich dashboard. Exit by pressing 'q' (default).
    We temporarily ignore Ctrl-C (SIGINT) while in monitor so ANION isn't killed.
    """
    import select
    import sys
    import termios
    import tty

    # set terminal to cbreak so we can read single chars without Enter
    fd = sys.stdin.fileno()
    old_term = termios.tcgetattr(fd)
    tty.setcbreak(fd)

    # temporarily ignore SIGINT while in monitor
    old_sigint = signal.getsignal(signal.SIGINT)
    signal.signal(signal.SIGINT, lambda *_: None)

    try:
        layout = Layout()
        layout.split_column(
            Layout(name="top", ratio=1),
            Layout(name="procs", ratio=2),
        )

        def top_panel():
            cpu = psutil.cpu_percent(interval=None)
            mem = psutil.virtual_memory()
            disk = psutil.disk_usage("/")
            txt = (f"CPU: {cpu:.1f}%   MEM: {mem.percent:.1f}%   "
                   f"DISK: {disk.percent:.1f}% ({_human_size(disk.used)}/{_human_size(disk.total)})")
            return Panel(Align.center(txt), title=f"System  (press '{exit_key}' to exit)", border_style="cyan")

        def procs_table():
            table = Table(title="Top Processes (CPU%)", box=box.SIMPLE_HEAVY, header_style="bold cyan")
            table.add_column("PID", justify="right", width=6)
            table.add_column("Name")
            table.add_column("CPU%", justify="right", width=6)
            table.add_column("MEM%", justify="right", width=6)
            procs = []
            for p in psutil.process_iter(["pid","name","cpu_percent","memory_percent"]):
                procs.append((p.info.get("cpu_percent") or 0.0, p))
            procs.sort(key=lambda t: t[0], reverse=True)
            for _, p in procs[:20]:
                info = p.as_dict(attrs=["pid","name","cpu_percent","memory_percent"])
                table.add_row(str(info["pid"]), info.get("name") or "?",
                              f"{(info.get('cpu_percent') or 0):.1f}", f"{(info.get('memory_percent') or 0):.1f}")
            return table

        with Live(layout, refresh_per_second=max(2, int(1/max(0.05, refresh))), screen=False):
            while True:
                layout["top"].update(top_panel())
                layout["procs"].update(procs_table())

                # wait up to `refresh` seconds for a key; update screen either way
                rlist, _, _ = select.select([sys.stdin], [], [], refresh)
                if rlist:
                    ch = sys.stdin.read(1)
                    if ch.lower() == exit_key:
                        break

    finally:
        # restore terminal + SIGINT handler
        termios.tcsetattr(fd, termios.TCSADRAIN, old_term)
        signal.signal(signal.SIGINT, old_sigint)


def history_recall(query: str, limit: int = 10):
    rows = load_history(1000)  # look back over last N commands
    q = query.lower()
    scored = []
    for e in rows:
        blob = (e.get("nl","") + " " + e.get("command","")).lower()
        # simple score: keyword hits + fuzzy ratio
        kw = sum(1 for w in q.split() if w in blob)
        ratio = difflib.SequenceMatcher(None, q, blob).ratio()
        score = kw*2 + ratio
        scored.append((score, e))
    scored.sort(key=lambda t: t[0], reverse=True)
    return [e for _, e in scored[:limit]]

def _human_size(n: int) -> str:
    units = ["B","KB","MB","GB","TB"]
    f, i = float(max(n,0)), 0
    while f >= 1024 and i < len(units)-1:
        f /= 1024.0; i += 1
    return f"{f:.1f} {units[i]}"

def list_files_table(paths: list[str], title="Files") -> None:
    table = Table(title=title, box=box.SIMPLE_HEAVY, header_style="bold cyan")
    table.add_column("#", justify="right", width=3)
    table.add_column("Name", style="bold")
    table.add_column("Path", overflow="fold")
    table.add_column("Size", justify="right")
    table.add_column("Modified", justify="right")
    table.add_column("Type", justify="right")
    for idx, p in enumerate(paths[:MAX_TABLE_ROWS], 1):
        try:
            st = os.stat(p)
            name = os.path.basename(p) or p
            mtype = mimetypes.guess_type(p)[0] or ("dir" if os.path.isdir(p) else "file")
            table.add_row(str(idx), name, p, _human_size(st.st_size),
                          datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M"), mtype)
        except Exception:
            table.add_row(str(idx), os.path.basename(p) or p, p, "?", "?", "?")
    _console.print(table)

def files_find(query: str, root: str = ".") -> list[str]:
    matches = []
    root = root or "."

    # Search by filename
    for p in pathlib.Path(root).rglob("*"):
        if query.lower() in p.name.lower():
            matches.append(str(p))

    # If rg (ripgrep) is available, search content
    if have("rg"):
        r = sh(f"rg -i -l {shlex_escape(query)} {shlex_escape(root)} || true", timeout=120)
        for ln in r["stdout"].splitlines():
            if os.path.isfile(ln):
                matches.append(ln)

    # Deduplicate
    seen = set()
    results = []
    for p in matches:
        if p not in seen:
            seen.add(p)
            results.append(p)
    return results


def files_delete_preview(glob_expr: str, root=".") -> list[str]:
    root = root or "."
    paths = glob.glob(os.path.join(root, glob_expr), recursive=True)
    # Include recursive rglob if pattern has **
    if "**" in glob_expr:
        # glob already handles recursive when recursive=True
        pass
    return [p for p in paths if os.path.exists(p)]

def files_delete(paths: list[str]) -> tuple[int, list[str], list[str]]:
    deleted, ok, fail = 0, [], []
    for p in paths:
        try:
            if os.path.isdir(p):
                shutil.rmtree(p)
            else:
                os.remove(p)
            deleted += 1; ok.append(p)
        except Exception:
            fail.append(p)
    return deleted, ok, fail

def summarize_text_with_model(model: str, text: str, title: str = "") -> str:
    prompt = (f"Summarize the following log excerpt {('for ' + title) if title else ''}. "
              "Point out frequent errors, warnings, and likely root causes. Keep it concise.\n\n" + text)
    try:
        return ollama_generate(prompt, model)
    except Exception as e:
        return f"(summarize error: {e})"

def logs_tail(path: str, n: int = 200) -> str:
    if not os.path.exists(path): return ""
    r = sh(f"tail -n {n} {shlex_escape(path)} || true", timeout=30)
    return r["stdout"]


def render_file_listing_or_stdout(stdout: str, stderr: str):
    """
    If stdout mostly looks like file paths, show the pretty table instead of raw lines.
    Otherwise, print stdout normally. Always print stderr (in red) if present.
    """
    paths = parse_paths_from_output(stdout)
    if paths:
        # cap rows for nicer UX
        clipped = paths[:MAX_TABLE_ROWS]
        if SUPPRESS_RAW_IF_FILE_TABLE:
            # don't print raw stdout lines
            pass
        else:
            # keep raw if you ever want both
            print(stdout.rstrip())
        show_files_table(clipped)
        file_actions_menu(clipped)
    else:
        if stdout:
            print(stdout.rstrip())

    if stderr:
        printc(stderr.rstrip(), "red")

def sh(
    command: str,
    cwd: str | None = None,
    env: dict[str, str] | None = None,
    timeout: float | None = None,
) -> dict[str, Any]:
    t0 = time.time()
    try:
        proc = subprocess.run(
            command,
            shell=True,
            executable="/bin/bash",
            check=False,
            cwd=cwd,
            env=env,
            text=True,
            capture_output=True,
            timeout=timeout,
        )
        rc = proc.returncode
        out = proc.stdout or ""
        err = proc.stderr or ""
    except subprocess.TimeoutExpired:
        rc = 124
        out = ""
        err = f"Timeout after {timeout}s"
    dt = time.time() - t0

    return {
        "returncode": rc,
        "exit_code": rc,  # compat
        "stdout": out,
        "stderr": err,
        "duration": dt,
    }



def have(cmd: str) -> bool:
    import shutil
    return shutil.which(cmd) is not None

def distro() -> str:
    try:
        data = open("/etc/os-release",encoding="utf-8").read().lower()
        if "ubuntu" in data or "debian" in data or "mint" in data: return "debian"
        if "fedora" in data: return "fedora"
        if "centos" in data or "rhel" in data: return "rhel"
        if "arch" in data or "manjaro" in data: return "arch"
    except Exception: pass
    return "unknown"

# -------------------- Ollama Calls -------------------
def ollama_generate(prompt: str, model: str, images: list = None) -> str:
    payload = {
        "model": model,
        "prompt": prompt,
        "stream": False,
        "options": {
            "num_ctx": 16384,   # <--- THIS IS REQUIRED for pinned files
            "temperature": 0.2
        }
    }
    if images:
        payload["images"] = images

    try:
        resp = requests.post(GENERATE_ENDPOINT, json=payload, timeout=None)
        if resp.status_code != 200:
            try:
                err_msg = resp.json().get("error", resp.text)
            except Exception:
                err_msg = resp.text
            return f"__ERR_AI__: {err_msg}"
        data = resp.json()
        return data.get("response", "").strip()
    except Exception as e:
        return f"__ERR_AI__: {e}"


def ollama_generate_stream(
    prompt: str,
    model: str,
    on_token=None,
    *,
    system: str = "",
    options: dict | None = None,
    deadline: float = 60.0,
) -> str:
    """Streaming sibling of ollama_generate, returning the assembled text.

    Routes through ``anion_term.streaming.stream_chat`` when available
    so callers get sub-second first-token latency and incremental
    rendering via ``on_token(chunk)``. Falls back to the blocking
    ``ollama_generate`` whenever the streaming module is missing or
    streaming itself fails — the caller's UX is unchanged in that
    case, just non-incremental.

    Args:
      prompt:    The user prompt, identical shape to ``ollama_generate``.
      model:     Ollama model name. Used for the fallback path; the
                 streaming module routes via ModelRouter.local_provider.
      on_token:  Callable receiving each text fragment as it arrives.
                 The terminal's typical wiring is
                 ``lambda s: print(s, end='', flush=True)``.
      system:    Optional system prompt prepended to the request.
      options:   Provider options (temperature, num_ctx, num_predict, ...).
      deadline:  Total wall-clock budget. Past this, the wrapper cuts
                 the stream and returns whatever was assembled.

    Returns:
      The full response text, never raises.
    """
    if _anion_stream_chat is not None:
        try:
            result = _anion_stream_chat(
                prompt,
                system=system,
                on_token=on_token,
                options=options or {"temperature": 0.2, "num_ctx": 16384},
                deadline=deadline,
                fallback=lambda: ollama_generate(prompt, model),
            )
            return result.text or ""
        except Exception:
            # Fall through to the blocking generator.
            pass
    text = ollama_generate(prompt, model)
    if on_token and text:
        try:
            on_token(text)
        except Exception:
            pass
    return text


def _dedupe_repeat_blocks(text: str) -> str:
    t = (text or "").strip()
    if not t:
        return t
    # If response is exactly duplicated, cut it in half
    mid = len(t) // 2
    if len(t) > 200 and t[:mid].strip() == t[mid:].strip():
        return t[:mid].strip()
    return t


def nl_to_command(model: str, nl: str, history_tail: str = "", system_context: str = "", plugin_prompt: str = "") -> str:
    # --- TEXT SYSTEM PROMPT (v10 - Robust) ---
    system = """You are ANION, an intelligent AI shell assistant.
You must respond in exactly two parts. Do not use markdown.

Format:
THOUGHT: <reasoning>
ACTION: <type>: <content>
Inside THOUGHT you MAY include these optional lines (recommended):
GOAL: <short user-facing goal>
PLAN: <1-3 short bullets, one per line starting with PLAN: or '-' after a PLAN: line>
EVIDENCE: <exact quote from any pinned file, or a short snippet you relied on>

CRITICAL RULE when a file is pinned:
- If you rely on pinned file contents, include at least one EVIDENCE line quoting it exactly.
- If you cannot find evidence, say so in THOUGHT and choose ACTION: CHAT asking a clarifying question.

Valid Actions:
- SHELL: <command>  (e.g. SHELL: ls -la)
- TOOL: <function>  (e.g. TOOL: files_find("query"))
- CHAT: <response>  (e.g. CHAT: The file is missing.)

Available Tools:
- files_find(query): Search file names/content.
- logs_summarize(path): Summarize a log file.
- memory_search(query): Search past events.
{plugin_prompt}
"""

    # --- TEXT FEWSHOT ---
    fewshot = """User: list files
THOUGHT: User wants to see files.
ACTION: SHELL: ls -la

User: find my resume
THOUGHT: Searching for "resume" files.
ACTION: TOOL: files_find("resume")

User: hello
THOUGHT: User is greeting me.
ACTION: CHAT: Hello! How can I help?
"""

    # Optionally prepend a "Recent session context" block to the
    # system prompt so the model has continuity across restarts.
    # _anion_continuity_prefix() never raises and returns '' when
    # anion_term.continuity is unavailable, the DB is missing, or
    # there are no clean summaries to surface — leaving `system`
    # exactly as it was before this block.
    try:
        _continuity = _anion_continuity_prefix()
        if _continuity:
            system = f"{system}\n\n--- CONTINUITY ---\n{_continuity}"
    except Exception:
        pass

    # --- PROMPT ASSEMBLY ---
    prompt = f"""{system}

    --- EXAMPLES ---
    {fewshot}

    --- CURRENT CONTEXT ---
    {system_context}

    Recent Shell History:
    {history_tail}

    --- CURRENT REQUEST ---
    User: {nl}
    Your Response:"""

    try:
        reply = ollama_generate(prompt, model)
        # Clean up markdown just in case
        return reply.replace("```", "").strip()
    except Exception as e:
        return f"__ERR_AI__: {e}"

def explain_command(model: str, cmd: str) -> str:
    try:
        return ollama_generate(f"Explain concisely what this command does and any risks:\n{cmd}\n", model)
    except Exception as e:
        return f"(explain error: {e})"

def suggest_fix(model: str, cmd: str, stderr: str) -> str:
    # Try the anion_term.recovery rule layer first — it's instant
    # (no model call) and produces high-confidence concrete fixes
    # for the common failure patterns (ModuleNotFoundError, command
    # not found, port in use, etc.). Only when no rule fires do we
    # spend a model call on the legacy LLM-based suggestion.
    if _anion_suggest_recovery is not None and _AnionExecutionFailure is not None:
        try:
            failure = _AnionExecutionFailure(
                command=cmd or "",
                exit_code=1,
                stderr=stderr or "",
                cwd=os.getcwd(),
            )
            # skip_llm=True keeps this path purely rule-based and fast.
            # The legacy LLM fallback below handles ambiguous failures.
            r = _anion_suggest_recovery(failure, skip_llm=True)
            if r.suggested_command and r.source == "rule":
                return r.suggested_command
        except Exception:
            pass

    try:
        reply = ollama_generate(
            "Given a shell command and its error output, propose ONE corrected command. "
            "Output ONLY the corrected command, single line, no markdown.\n"
            f"Command: {cmd}\nError: {stderr}\nCorrected:", model)
        return sanitize_ai_output(reply)
    except Exception:
        return ""

# ---------------- Smarter Install/Uninstall ----------

class SmartPackageOps:
    def __init__(self):
        self.distro = distro()
        self.pm_order = self.detect_pm_order()

    def detect_pm_order(self) -> list[str]:
        order = []
        if self.distro == "debian":
            if have("apt"): order.append("apt")
            if have("snap"): order.append("snap")
            if have("flatpak"): order.append("flatpak")
        elif self.distro == "fedora" or self.distro == "rhel":
            if have("dnf"): order.append("dnf")
            if have("flatpak"): order.append("flatpak")
        elif self.distro == "arch":
            if have("pacman"): order.append("pacman")
            if have("yay"): order.append("yay")
            if have("flatpak"): order.append("flatpak")
        else:
            # generic best-effort
            for pm in ("apt","dnf","pacman","yay","snap","flatpak"):
                if have(pm): order.append(pm)
        return order

    # --- APT helpers ---

    def apt_update_if_needed(self):
        # quick check of cache age; here we simply ensure lists exist then update on 404 errors later
        return

    def apt_search(self, query: str) -> list[str]:
        res = sh(f"apt-cache search -n '^{query}$' || true")
        names = []
        for line in res["stdout"].splitlines():
            if " - " in line:
                pkg = line.split(" - ",1)[0].strip()
                names.append(pkg)
        if names: return names
        # fallback fuzzy search
        res = sh(f"apt-cache search {shlex_escape(query)} || true")
        names = []
        for line in res["stdout"].splitlines():
            if " - " in line:
                pkg = line.split(" - ",1)[0].strip()
                names.append(pkg)
        return names[:5]

    def apt_install(self, pkg: str) -> dict[str, Any]:
        # Try without sudo first; if permission errors, retry with sudo
        cmds = [f"apt-get install -y {shlex_escape(pkg)}"]
        for c in cmds:
            r = sh(c)
            if r["returncode"] == 0: return r
            if "Permission denied" in r["stderr"] or "are you root" in r["stderr"]:
                r = sh(f"sudo {c}")
                if r["returncode"] == 0: return r
            if ("Unable to locate package" in r["stderr"]) or ("E: Unable to locate package" in r["stdout"]):
                return r
            if "Could not open lock file" in r["stderr"] or "dpkg frontend lock" in r["stderr"]:
                time.sleep(3)
                r2 = sh(f"sudo {c}")
                return r2
        return r

    def apt_remove(self, pkg: str) -> dict[str, Any]:
        r = sh(f"sudo apt-get remove -y {shlex_escape(pkg)}")
        if r["returncode"] != 0 and "Could not open lock file" in r["stderr"]:
            time.sleep(3)
            r = sh(f"sudo apt-get remove -y {shlex_escape(pkg)}")
        return r

    # --- SNAP helpers ---
    def snap_search(self, query: str) -> list[str]:
        r = sh(f"snap find {shlex_escape(query)} || true", timeout=120)
        names = []
        for line in r["stdout"].splitlines()[1:]:
            parts = line.split()
            if parts: names.append(parts[0])
        return names[:5]

    def snap_install(self, pkg: str, classic: bool=False) -> dict[str, Any]:
        flag = " --classic" if classic else ""
        return sh(f"sudo snap install {shlex_escape(pkg)}{flag}", timeout=600)

    def snap_remove(self, pkg: str) -> dict[str, Any]:
        return sh(f"sudo snap remove {shlex_escape(pkg)}")

    # --- FLATPAK helpers ---
    def flatpak_search(self, query: str) -> list[str]:
        r = sh(f"flatpak search --columns=application {shlex_escape(query)} || true")
        names = [ln.strip() for ln in r["stdout"].splitlines() if ln.strip()]
        return names[:5]

    def flatpak_install(self, app_id: str) -> dict[str, Any]:
        return sh(f"flatpak install -y flathub {shlex_escape(app_id)}", timeout=600)

    def flatpak_remove(self, app_id: str) -> dict[str, Any]:
        return sh(f"flatpak uninstall -y {shlex_escape(app_id)}")

    # --- DNF/PACMAN/YAY minimal helpers (best-effort) ---
    def dnf_install(self, pkg: str): return sh(f"sudo dnf install -y {shlex_escape(pkg)}", timeout=600)
    def dnf_remove(self, pkg: str): return sh(f"sudo dnf remove -y {shlex_escape(pkg)}")
    def pacman_install(self, pkg: str): return sh(f"sudo pacman -S --noconfirm {shlex_escape(pkg)}", timeout=600)
    def pacman_remove(self, pkg: str): return sh(f"sudo pacman -R --noconfirm {shlex_escape(pkg)}")
    def yay_install(self, pkg: str): return sh(f"yay -S --noconfirm {shlex_escape(pkg)}", timeout=600)
    def yay_remove(self, pkg: str): return sh(f"yay -R --noconfirm {shlex_escape(pkg)}")

    # --- Public API ---
    def smart_install(self, raw: str) -> dict[str, Any]:
        """
        Try to install by discovering the correct package across available managers.
        No static map; we probe locally (search) and choose a viable path.
        """
        q = raw.strip().lower()
        # VS Code heuristic: try 'code' on apt, else snap 'code --classic', else flatpak 'com.visualstudio.code'
        candidate_names = []
        if "vscode" in q or "visual studio code" in q:
            candidate_names = ["code", "visual-studio-code", "visual-studio-code-insiders"]

        # Otherwise generate candidates from the query itself (split on spaces, prefer last token)
        if not candidate_names:
            tokens = [t for t in re.split(r"[^a-z0-9+.-]+", q) if t]
            if tokens:
                # prefer exact token and last token
                candidate_names = list(dict.fromkeys([tokens[-1]] + tokens))

        # Iterate PMs by distro preference
        for pm in self.pm_order:
            if pm == "apt":
                # discover name
                names = []
                for cand in candidate_names:
                    names += self.apt_search(cand)
                names = list(dict.fromkeys(names))
                if not names and ("code" not in candidate_names):
                    # If query sounded like vscode, inject 'code'
                    if "vscode" in q or "visual studio code" in q:
                        names = self.apt_search("code")
                # try install first viable
                for pkg in names or candidate_names:
                    r = self.apt_install(pkg)
                    if r["returncode"] == 0: return {"pm":"apt","pkg":pkg, **r}
            if pm == "snap":
                names = []
                for cand in candidate_names:
                    names += self.snap_search(cand)
                names = list(dict.fromkeys(names))
                # Prefer 'code --classic' for vscode
                if "code" in names:
                    r = self.snap_install("code", classic=True)
                    if r["returncode"] == 0: return {"pm":"snap","pkg":"code","classic":True, **r}
                # otherwise first snap name
                for pkg in names or candidate_names:
                    r = self.snap_install(pkg)
                    if r["returncode"] == 0: return {"pm":"snap","pkg":pkg, **r}
            if pm == "flatpak":
                names = []
                for cand in candidate_names:
                    names += self.flatpak_search(cand)
                names = list(dict.fromkeys(names))
                # vscode common app id
                if not names and ("vscode" in q or "visual studio code" in q):
                    names = ["com.visualstudio.code"]
                for app_id in names or candidate_names:
                    r = self.flatpak_install(app_id)
                    if r["returncode"] == 0: return {"pm":"flatpak","pkg":app_id, **r}
            if pm == "dnf":
                for pkg in candidate_names:
                    r = self.dnf_install(pkg)
                    if r["returncode"] == 0: return {"pm":"dnf","pkg":pkg, **r}
            if pm == "pacman":
                for pkg in candidate_names:
                    r = self.pacman_install(pkg)
                    if r["returncode"] == 0: return {"pm":"pacman","pkg":pkg, **r}
            if pm == "yay":
                for pkg in candidate_names:
                    r = self.yay_install(pkg)
                    if r["returncode"] == 0: return {"pm":"yay","pkg":pkg, **r}
        # If we reach here, nothing succeeded
        return {"returncode": 2, "stdout":"", "stderr":"No viable package candidate found across available managers.", "duration":0.0}

    def smart_remove(self, raw: str) -> dict[str, Any]:
        q = raw.strip().lower()
        candidate_names = [q] + list(dict.fromkeys(re.split(r"[^a-z0-9+.-]+", q)))
        for pm in self.pm_order:
            if pm == "apt":
                for pkg in candidate_names:
                    r = self.apt_remove(pkg)
                    if r["returncode"] == 0: return {"pm":"apt","pkg":pkg, **r}
            if pm == "snap":
                for pkg in candidate_names:
                    r = self.snap_remove(pkg)
                    if r["returncode"] == 0: return {"pm":"snap","pkg":pkg, **r}
            if pm == "flatpak":
                for app_id in candidate_names:
                    r = self.flatpak_remove(app_id)
                    if r["returncode"] == 0: return {"pm":"flatpak","pkg":app_id, **r}
            if pm == "dnf":
                for pkg in candidate_names:
                    r = self.dnf_remove(pkg)
                    if r["returncode"] == 0: return {"pm":"dnf","pkg":pkg, **r}
            if pm == "pacman":
                for pkg in candidate_names:
                    r = self.pacman_remove(pkg)
                    if r["returncode"] == 0: return {"pm":"pacman","pkg":pkg, **r}
            if pm == "yay":
                for pkg in candidate_names:
                    r = self.yay_remove(pkg)
                    if r["returncode"] == 0: return {"pm":"yay","pkg":pkg, **r}
        return {"returncode": 2, "stdout":"", "stderr":"No matching installed package found to remove.", "duration":0.0}
def in_git_repo() -> bool:
    return sh("git rev-parse --is-inside-work-tree 2>/dev/null")["returncode"] == 0


def _json_load(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default

def _json_save(path: Path, data):
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")


# ─── Plugin sandbox-lite ─────────────────────────────────────────────
#
# Hardening layered on top of the existing multiprocessing isolation
# in PluginManager._worker. This is the "lite" tier — it adds
# resource limits, a stricter default timeout, an audit log, and an
# advisory capabilities declaration. It does NOT add filesystem or
# network confinement; that's the "real sandbox" follow-up that
# requires picking a threat model (bubblewrap / namespaces / seccomp)
# the user wants to commit to.
#
# Threat model addressed by this tier:
#   - Plugin allocates 16 GiB and OOM-kills the desktop. → RLIMIT_AS
#   - Plugin runs forever in a tight loop. → RLIMIT_CPU + call timeout
#   - Plugin opens 100k files and exhausts NOFILE. → RLIMIT_NOFILE
#   - Plugin writes a 50 GiB file to disk. → RLIMIT_FSIZE
#   - Operator can't tell what plugins did when something goes wrong.
#       → audit log with one JSON line per invocation.
#
# Threat model NOT addressed:
#   - Plugin reads ~/.ssh/id_rsa. (deferred — needs FS confinement)
#   - Plugin makes outbound HTTP. (deferred — needs net namespace)
#   - Plugin author lies about declared capabilities. (deferred —
#     enforcement requires syscall filtering or wrapped APIs)

PLUGIN_AUDIT_LOG = Path(os.path.expanduser("~/.anion/plugin_audit.log"))

# Multiprocessing context for plugin workers. We prefer 'forkserver'
# so worker startup is fast and consistent regardless of how much the
# main process has loaded, AND so we never fork from a multi-threaded
# parent (rich.Live spinners, aria timers, etc.) — fork-after-thread
# is documented as undefined behaviour and CPython 3.12 emits a
# DeprecationWarning. forkserver creates a small idle intermediary at
# first use and forks workers from there. Falls back to the default
# context if forkserver isn't available for any reason.
try:
    _PLUGIN_MP_CTX = mp.get_context("forkserver")
except Exception:  # pragma: no cover — default ctx is the fallback
    _PLUGIN_MP_CTX = mp

# Hard ceilings — even a malicious META cannot exceed these. Soft
# defaults are what kicks in when META omits the field.
PLUGIN_SANDBOX_LIMITS = {
    "default_timeout_s": 30,
    "max_timeout_s": 300,
    "default_memory_mb": 256,
    "max_memory_mb": 1024,
    "default_max_fds": 64,
    "max_max_fds": 1024,
    "default_max_fsize_mb": 10,
    "max_max_fsize_mb": 256,
}


def _resolve_plugin_limits(meta: dict | None) -> dict:
    """Pick the effective sandbox limits for a plugin given its META.

    Plugins can override the defaults by declaring fields in their
    META dict, but the values are clamped to the ceilings in
    PLUGIN_SANDBOX_LIMITS. Bad/missing values silently fall back to
    the default.

    Returns a dict with: timeout_s, memory_mb, max_fds, max_fsize_mb,
    capabilities (list[str], advisory only).
    """
    s = PLUGIN_SANDBOX_LIMITS
    m = meta or {}

    def _clamp(name: str, default_key: str, max_key: str, cast=int) -> int:
        try:
            v = cast(m.get(name, s[default_key]))
        except Exception:
            v = s[default_key]
        return max(1, min(int(v), int(s[max_key])))

    caps = m.get("capabilities") or []
    if not isinstance(caps, list):
        caps = []
    # Advisory only — clean up to a list of short strings.
    caps = [str(c)[:64] for c in caps if c is not None][:32]

    return {
        "timeout_s": _clamp("timeout_s", "default_timeout_s", "max_timeout_s"),
        "memory_mb": _clamp(
            "max_memory_mb", "default_memory_mb", "max_memory_mb"
        ),
        "max_fds": _clamp("max_fds", "default_max_fds", "max_max_fds"),
        "max_fsize_mb": _clamp(
            "max_fsize_mb", "default_max_fsize_mb", "max_max_fsize_mb"
        ),
        "capabilities": caps,
    }


def _apply_plugin_rlimits(limits: dict, *, set_func=None) -> list:
    """Apply soft+hard rlimits derived from `limits`. Linux-only.

    Best-effort — silently no-ops on non-Linux (where the resource
    module's RLIMIT_* constants vary) and on individual setrlimit
    failures. Returns a list of (name, applied_soft_value) pairs so
    callers can audit what was actually applied.

    Args:
      limits: dict from _resolve_plugin_limits.
      set_func: injection point for tests so we can verify the calls
        without actually capping the test process. Defaults to
        resource.setrlimit.
    """
    applied = []
    try:
        import resource as _resource
    except Exception:
        return applied

    setter = set_func or _resource.setrlimit

    # Memory (RLIMIT_AS) — virtual address space cap.
    try:
        b = int(limits.get("memory_mb", 256)) * 1024 * 1024
        setter(_resource.RLIMIT_AS, (b, b))
        applied.append(("RLIMIT_AS", b))
    except Exception:
        pass

    # CPU seconds. Soft = timeout (so we kill the runaway), hard =
    # timeout + 5s grace before SIGKILL.
    try:
        cpu_soft = int(limits.get("timeout_s", 30))
        cpu_hard = cpu_soft + 5
        setter(_resource.RLIMIT_CPU, (cpu_soft, cpu_hard))
        applied.append(("RLIMIT_CPU", cpu_soft))
    except Exception:
        pass

    # Open file descriptors.
    try:
        n = int(limits.get("max_fds", 64))
        setter(_resource.RLIMIT_NOFILE, (n, n))
        applied.append(("RLIMIT_NOFILE", n))
    except Exception:
        pass

    # Max file size the plugin can create / extend (bytes).
    try:
        b = int(limits.get("max_fsize_mb", 10)) * 1024 * 1024
        setter(_resource.RLIMIT_FSIZE, (b, b))
        applied.append(("RLIMIT_FSIZE", b))
    except Exception:
        pass

    return applied


def _audit_plugin_call(record: dict, *, log_path: Path | None = None) -> bool:
    """Append one JSON line to the plugin audit log.

    Best-effort — never raises. Returns True iff the line was written.
    Truncates payload preview to keep the log readable; full output
    still flows to the caller.
    """
    path = log_path or PLUGIN_AUDIT_LOG
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        # Sanitize the record so we don't dump 4 MB of plugin output
        # into a single log line.
        rec = dict(record or {})
        if "return_preview" in rec and isinstance(rec["return_preview"], str):
            rec["return_preview"] = rec["return_preview"][:500]
        if "args" in rec and isinstance(rec["args"], list):
            rec["args"] = [str(a)[:80] for a in rec["args"][:16]]
        rec.setdefault("ts", _dt.now(timezone.utc).isoformat().replace("+00:00", "Z"))
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
        return True
    except Exception:
        return False


# ─── end Plugin sandbox-lite ─────────────────────────────────────────


class PluginManager:
    """
    Loads plugins from ~/.anion_plugins/*.py
    Features:
      - enable/disable per plugin
      - reload one/all
      - per-plugin config in ~/.anion_plugins/config.json
      - guarded execution with timeout + safe context (ctx)
    """
    def __init__(self, shell):
        self.shell = shell
        self.reg = {}  # name -> module
        self.meta = {} # name -> META dict
        self.enabled = {} # name -> bool
        self.cfg = _json_load(PLUGINS_CONFIG, {"enabled": {}, "plugin_cfg": {}})
        self.reload_all()

    # ---------- loading ----------
    def _load_file(self, path: Path):
        # SECURITY: discover plugins by PARSING, never executing. Running
        # exec_module here would run untrusted plugin top-level code in the
        # main (unsandboxed) process. Actual execution happens only in the
        # rlimited subprocess worker. Returns a PluginRecord or None.
        try:
            from anion_sandbox import extract_plugin_info
        except Exception:
            return None
        return extract_plugin_info(path)

    def reload_all(self):
        self.reg.clear(); self.meta.clear()
        for f in PLUGINS_DIR.glob("*.py"):
            rec = self._load_file(f)
            if not rec or not rec.has_run:
                continue
            name = f.stem
            self.reg[name] = rec
            self.meta[name] = rec.meta or {"name": name, "version": "0.0.0", "description": ""}
            self.enabled[name] = bool(self.cfg["enabled"].get(name, True))

    def reload_one(self, name: str):
        f = PLUGINS_DIR / f"{name}.py"
        if not f.exists():
            return f"no such plugin: {name}"
        rec = self._load_file(f)
        if not rec or not rec.has_run:
            return f"failed to load plugin: {name}"
        self.reg[name] = rec
        self.meta[name] = rec.meta or {"name": name, "version": "0.0.0", "description": ""}
        return f"reloaded {name}"

    # ---------- config / enable ----------
    def set_enabled(self, name: str, val: bool):
        if name not in self.reg:
            return f"no such plugin: {name}"
        self.enabled[name] = val
        self.cfg["enabled"][name] = val
        _json_save(PLUGINS_CONFIG, self.cfg)
        return f"{'enabled' if val else 'disabled'} {name}"

    def get_plugin_cfg(self, name: str):
        return self.cfg["plugin_cfg"].setdefault(name, {})

    def set_plugin_cfg(self, name: str, key: str, value: str):
        if name not in self.reg:
            return f"no such plugin: {name}"
        self.cfg["plugin_cfg"].setdefault(name, {})[key] = value
        _json_save(PLUGINS_CONFIG, self.cfg)
        return f"set {name}.{key} = {value}"

    # ---------- execution ----------
    def _make_ctx(self, name: str):
        # The ctx dict is sent to the worker via multiprocessing
        # (forkserver / spawn / fork-pickled), so every value MUST be
        # picklable. Lambdas captured here would break forkserver, so
        # the previous `sh` and `ollama_generate` callables have been
        # removed — plugins that need shell or LLM access should call
        # `subprocess.run(...)` and the Ollama HTTP API directly. The
        # keys are still present, set to None, so older plugins that
        # only checked `"sh" in ctx` continue to load (they'll just
        # get None back).
        return {
            "version": "1",
            "cwd": os.getcwd(),
            "user": getpass.getuser(),
            "model": self.shell.model,
            "dryrun": getattr(self.shell, "dryrun", False),
            "safe": getattr(self.shell, "safe", True),
            "config": self.get_plugin_cfg(name),
            "sh": None,
            "ollama_generate": None,
            "log_dir": str(LOG_DIR),
        }

    @staticmethod
    def _worker(module_path: str, plugin_name: str, args: list, ctx: dict, q: mp.Queue, limits: dict | None = None):
        # run plugin in a sandboxed process
        # Apply resource limits FIRST, before any plugin code runs.
        # Best-effort — _apply_plugin_rlimits never raises and silently
        # no-ops on non-Linux. Without limits the multiprocessing
        # isolation alone is the floor.
        try:
            if limits:
                _apply_plugin_rlimits(limits)
        except Exception:
            pass
        try:
            spec = importlib.util.spec_from_file_location("worker_mod", module_path)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)  # type: ignore
            if not hasattr(mod, "run"):
                q.put(("[error]", f"{plugin_name}: missing run()"))
                return
            out = mod.run(args, ctx) if mod.run.__code__.co_argcount >= 2 else mod.run(args)  # backward compat
            q.put(("[ok]", out if out is not None else ""))
        except Exception:
            q.put(("[error]", f"{plugin_name} crashed:\n{traceback.format_exc()}"))
    def get_tools_prompt(self) -> str:
        """Generates a list of available plugins for the AI prompt."""
        if not self.reg:
            return ""

        lines = ["Available Plugins (use with TOOL:):"]
        for name, meta in self.meta.items():
            if not self.enabled.get(name, True):
                continue
            # Signature from the AST record (no import of plugin code).
            try:
                args = self.reg[name].arg_names
                if len(args) > 1:
                    arg_str = ", ".join(args[1:]) # Skip 'ctx'
                else:
                    arg_str = "" # No args other than ctx
            except Exception:
                arg_str = "..."

            desc = meta.get("description", "No description available.")
            lines.append(f"- `plugin_{name}({arg_str})`: {desc}")

        return "\n".join(lines)
    def call(self, name: str, args: list[str], timeout=None):
        if name not in self.reg:
            return False, f"no such plugin: {name}"
        if not self.enabled.get(name, True):
            return False, f"plugin '{name}' is disabled"

        mod = self.reg[name]
        module_path = mod.__file__
        ctx = self._make_ctx(name)

        # Resolve sandbox limits from META; clamp to hard ceilings.
        # If the caller passed an explicit timeout, override the
        # META-derived one but keep the ceiling.
        limits = _resolve_plugin_limits(self.meta.get(name) or {})
        if timeout is not None:
            try:
                limits = dict(limits)
                limits["timeout_s"] = max(
                    1,
                    min(int(timeout), PLUGIN_SANDBOX_LIMITS["max_timeout_s"]),
                )
            except Exception:
                pass
        effective_timeout = int(limits["timeout_s"])

        q: mp.Queue = _PLUGIN_MP_CTX.Queue()
        p = _PLUGIN_MP_CTX.Process(
            target=PluginManager._worker,
            args=(module_path, name, args, ctx, q, limits),
        )
        p.daemon = True
        started = time.monotonic()
        p.start()
        p.join(effective_timeout)
        timed_out = False
        if p.is_alive():
            timed_out = True
            p.terminate()
            try:
                p.join(2)
            except Exception:
                pass
            if p.is_alive():
                # SIGTERM ignored — escalate to SIGKILL.
                try:
                    p.kill()
                    p.join(1)
                except Exception:
                    pass

        duration_ms = int((time.monotonic() - started) * 1000)
        if timed_out:
            try:
                _audit_plugin_call({
                    "name": name,
                    "args": list(args or []),
                    "status": "timeout",
                    "duration_ms": duration_ms,
                    "limits": {
                        k: v for k, v in limits.items() if k != "capabilities"
                    },
                    "capabilities": limits.get("capabilities", []),
                })
            except Exception:
                pass
            return False, f"{name}: timed out after {effective_timeout}s"

        try:
            status, payload = q.get_nowait()
        except Exception:
            try:
                _audit_plugin_call({
                    "name": name,
                    "args": list(args or []),
                    "status": "no_output",
                    "duration_ms": duration_ms,
                    "limits": {
                        k: v for k, v in limits.items() if k != "capabilities"
                    },
                    "capabilities": limits.get("capabilities", []),
                })
            except Exception:
                pass
            return False, f"{name}: no output"

        ok = (status == "[ok]")
        try:
            _audit_plugin_call({
                "name": name,
                "args": list(args or []),
                "status": "ok" if ok else "error",
                "duration_ms": duration_ms,
                "return_preview": str(payload) if payload is not None else "",
                "limits": {
                    k: v for k, v in limits.items() if k != "capabilities"
                },
                "capabilities": limits.get("capabilities", []),
            })
        except Exception:
            pass
        return ok, payload

def git_table_status():
    r = sh("git status --porcelain=v1")
    table = Table(title="Git Status", box=box.SIMPLE_HEAVY, header_style="bold cyan")
    table.add_column("State", width=6)
    table.add_column("Path", overflow="fold")
    for ln in r["stdout"].splitlines():
        if not ln.strip(): continue
        state, path = ln[:2].strip(), ln[3:].strip()
        table.add_row(state or "?", path)
    _console.print(table)

def git_table_log(n=10):
    r = sh(f"git log --oneline -n {n}")
    table = Table(title=f"Git Log (last {n})", box=box.SIMPLE_HEAVY, header_style="bold cyan")
    table.add_column("#", width=3, justify="right")
    table.add_column("Commit")
    for i, ln in enumerate(r["stdout"].splitlines(), 1):
        table.add_row(str(i), ln)
    _console.print(table)
def git_mode():
    if not in_git_repo():
        printc("not inside a git repo", "yellow"); return
    _console.print("[bold cyan]GIT MODE[/bold cyan]  (s=status, d=diff, l=log, a=add all, c=commit, p=push, b=branches, co=checkout, q=quit)")
    while True:
        cmd = input("[git] > ").strip()
        if cmd in ("q","quit","exit","back",""): break
        try:
            if cmd == "s":
                git_table_status()
            elif cmd == "d":
                r = sh("git --no-pager diff --stat")
                print(r["stdout"] or "(no diff)")
            elif cmd.startswith("l"):
                parts = cmd.split()
                n = int(parts[1]) if len(parts)>1 and parts[1].isdigit() else 10
                git_table_log(n)
            elif cmd == "a":
                print(sh("git add -A")["stdout"])
            elif cmd.startswith("c"):
                msg = cmd[1:].strip() or input("commit message > ")
                msg = msg.strip().strip('"').strip("'")
                print(sh(f"git commit -m {shlex_escape(msg)}")["stdout"])
            elif cmd == "p":
                print(sh("git push")["stdout"])
            elif cmd == "b":
                print(sh("git branch -vv")["stdout"])
            elif cmd.startswith("co"):
                br = cmd.split(maxsplit=1)[1] if " " in cmd else input("branch > ")
                print(sh(f"git checkout {shlex_escape(br)}")["stdout"])
            else:
                printc("unknown (s,d,l [N], a, c [msg], p, b, co [branch], q)", "yellow")
        except Exception as e:
            printc(str(e), "red")


def shlex_escape(s: str) -> str:
    # minimal portable escape
    if not s: return "''"
    if re.search(r"[^\w@%+=:,./-]", s):
        return "'" + s.replace("'", "'\"'\"'") + "'"
    return s

import shlex

TIME_RE = re.compile(
    r"""(?ix)
    ^\s*(find|list|show)\s+files\s+
    (?:
        (?:modified|changed|updated)\s+
        (?:
            (?:in\s+the\s+last|within)\s+(\d+)\s*(minutes?|hours?|days?) |
            (?:today)
        )
      |
        (?:older\s+than|before)\s+(\d+)\s*(minutes?|hours?|days?)
    )
    (?:\s+in\s+(.*))?   # optional path
    \s*$
    """
)
def deterministic_nl_files_search(nl: str) -> str | None:
    """
    Deterministic NL -> TOOL for file search.
    Returns a TOOL call string like: files_search("q", 12, "keyword")
    """
    t = (nl or "").strip()

    # find file X
    m = re.match(r'^\s*find\s+file\s+(.+?)\s*$', t, flags=re.IGNORECASE)
    if m:
        q = m.group(1).strip().strip('"').strip("'")
        if q:
            return f'files_search("{q}", 12, "keyword")'

    # search files for X
    m = re.match(r'^\s*search\s+files\s+for\s+(.+?)\s*$', t, flags=re.IGNORECASE)
    if m:
        q = m.group(1).strip().strip('"').strip("'")
        if q:
            return f'files_search("{q}", 12, "hybrid")'

    return None

def deterministic_nl_to_find(nl: str) -> str | None:
    """
    Handles common 'find files modified ...' intents deterministically to avoid LLM mistakes.
    Returns a shell command string or None to fall back to the model.
    """
    # FS v1: never generate shell commands for cached-result navigation
    if re.search(r"\bresult\s+\d+\b", nl, flags=re.IGNORECASE):
        return None

    m = TIME_RE.match(nl)
    if not m:
        return None

    verb = m.group(1)  # find/list/show
    last_n, last_unit = m.group(2), m.group(3)
    older_n, older_unit = m.group(4), m.group(5)
    path = (m.group(6) or ".").strip() or "."

    # Normalize path safely
    path = shlex.quote(path)

    def to_minutes(n: int, unit: str) -> int:
        unit = unit.lower()
        if unit.startswith("min"): return n
        if unit.startswith("hour"): return n * 60
        if unit.startswith("day"): return n * 60 * 24
        return n

    # “in the last …”  => negative threshold (newer than)
    if last_n and last_unit:
        n = int(last_n)
        unit = last_unit.lower()
        if unit.startswith("min"):
            return f"find {path} -type f -mmin -{n} -print"
        # hours: convert to minutes for more precise results
        if unit.startswith("hour"):
            return f"find {path} -type f -mmin -{n*60} -print"
        # days
        return f"find {path} -type f -mtime -{n} -print"

    # “older than …”   => positive threshold (older than)
    if older_n and older_unit:
        n = int(older_n)
        unit = older_unit.lower()
        if unit.startswith("min"):
            return f"find {path} -type f -mmin +{n} -print"
        if unit.startswith("hour"):
            return f"find {path} -type f -mmin +{n*60} -print"
        return f"find {path} -type f -mtime +{n} -print"

    # “modified today”
    if "today" in nl.lower():
        # newer than midnight: use mmin from midnight as approximation
        minutes_since_midnight = int((time.time() - time.mktime(time.localtime()[:3] + (0,0,0) + time.localtime()[6:])) / 60)
        return f"find {path} -type f -mmin -{minutes_since_midnight} -print"

    return None


# -------------------- Core Shell ----------------------
class AnionShell:
    def __init__(self, model: str = DEFAULT_MODEL):
        self.model = model
        self.safe = True
        self.dryrun = False
        self.last_cmd: str | None = None
        self.pkg = SmartPackageOps()
        self.beginner = BEGINNER_MODE_DEFAULT
        self.plugins = PluginManager(self)
        try:
            from anion_dbus_bridge import DBusBridge
            self.dbus = DBusBridge()
        except ImportError:
            self.dbus = None

        try:
            self.logger = AnionDLoggerAdapter()
        except Exception:
            self.logger = EventLogger() if EventLogger else None

        self.pinned_file = None
        self.pinned_content = ""

        # Phase T: Super Terminal integration
        try:
            from anion_terminal_phaseT import PhaseTMixin
            PhaseTMixin.apply(self)
        except Exception:
            self._phaseT_enabled = False

    def banner(self):
        user = getpass.getuser()
        banner_text = r"""
     █████╗  ███╗   ██╗ ██╗  ██████╗  ███╗   ██╗
    ██╔══██╗ ████╗  ██║ ██║ ██╔═══██╗ ████╗  ██║
    ███████║ ██╔██╗ ██║ ██║ ██║   ██║ ██╔██╗ ██║
    ██╔══██║ ██║╚██╗██║ ██║ ██║   ██║ ██║╚██╗██║
    ██║  ██║ ██║ ╚████║ ██║ ╚██████╔╝ ██║ ╚████║
    ╚═╝  ╚═╝ ╚═╝  ╚═══╝ ╚═╝  ╚═════╝  ╚═╝  ╚═══╝
          < Local AI Layer for Linux >
    ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

    ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━"""
        printc(banner_text, "cyan")
        printc(f"Model: {self.model} | Mode: {'BEGINNER' if self.beginner else 'POWER'}", "dim")
        # Phase T: show thread context
        if getattr(self, '_phaseT_enabled', False):
            try:
                thread_label = self._super_terminal.get_thread_label()
                if thread_label:
                    printc(f"Thread: {thread_label}", "dim")
            except Exception:
                pass
        printc(f"Hello, {user}. Type :help for internal commands.\n", "dim")

    def handle_internal(self, line: str) -> bool:
        parts = line.split()
        if not parts: return True
        cmd = parts[0]
        if cmd in (":quit", ":exit"): raise SystemExit(0)
        if cmd == ":help":
            print("""Internal commands:
          :history [n]       Show last n entries
          :dryrun on|off     Toggle dryrun mode
          :safe on|off       Toggle safety guard
          :model <name>      Switch Ollama model
          :last              Show last AI-suggested command
          :pin <path>        Pin a file to AI context (read-only reference)
          :unpin             Clear pinned context
          :mode beginner|power   Toggle confirmations + receipts
          :raw on|off        Toggle raw stdout when table is shown
          :maxrows <n>       Limit number of rows in file tables
          :health            Show system circuit breaker health
          :perf              Show performance latency metrics
          :suggestions       Show active Coordinator AI loop suggestions
          :triage            Triage local files (Phase 10)
          :help              This help
          :quit / :exit      Exit
        """); return True

        if cmd == ":history":
            n = int(parts[1]) if len(parts)>1 and parts[1].isdigit() else 15
            entries = load_history(n)
            if not entries: printc("(no history)", "dim"); return True

            # --- Upgraded Table ---
            table = Table(title=f"History (last {n})", box=box.SIMPLE_HEAVY, header_style="bold cyan")
            table.add_column("When", width=19)
            table.add_column("Natural Language", overflow="fold")
            table.add_column("Command", overflow="fold")
            table.add_column("Exit", width=6, justify="right")

            for e in entries:
                table.add_row(
                    e.get('time','?'),
                    e.get('nl',''),
                    e.get('command',''),
                    str(e.get('returncode','?'))
                )
            _console.print(table)
            # --- End Upgrade ---
            return True
        # ... inside handle_internal ...

        if cmd == ":mode" and len(parts) > 1:
            m = parts[1].strip().lower()
            if m in ("beginner", "safe"):
                self.beginner = True
                printc("Mode set to BEGINNER (confirmations + receipts on).", "green")
            elif m in ("power", "fast"):
                self.beginner = False
                printc("Mode set to POWER (fewer prompts).", "yellow")
            else:
                printc("Usage: :mode beginner|power", "yellow")
            return True

        if cmd == ":pin" and len(parts) > 1:
            path = parts[1]
            if os.path.exists(path) and os.path.isfile(path):
                try:
                    with open(path, encoding="utf-8", errors="ignore") as f:
                        content = f.read(8000) # Limit to 8kb to save context
                    self.pinned_file = path
                    self.pinned_content = f'[PINNED_FILE path="{path}"]\n{content}\n[/PINNED_FILE]\n'
                    printc(f"Pinned {path} to AI context.", "green")
                except Exception as e:
                    printc(f"Error reading file: {e}", "red")
            else:
                printc("File not found.", "red")
            return True

        if cmd == ":unpin":
            self.pinned_file = None
            self.pinned_content = ""
            printc("Context cleared.", "yellow")
            return True
        if cmd == ":plugins":
            # :plugins            -> list
            # :plugins info NAME  -> show meta + enabled + cfg
            # :plugins reload [NAME|all]
            # :plugins enable NAME / disable NAME
            # :plugins set NAME KEY VALUE
            pm = self.plugins
            if len(parts) == 1:
                rows = []
                for name in sorted(pm.reg.keys()):
                    meta = pm.meta.get(name, {})
                    rows.append(f"{'[x]' if pm.enabled.get(name, True) else '[ ]'}  {name}  v{meta.get('version','?')}  {meta.get('description','')}")
                print("\n".join(rows) or "(no plugins)")
                return True

            sub = parts[1]
            if sub == "info" and len(parts)>2:
                name = parts[2]
                meta = pm.meta.get(name, {})
                cfg = pm.get_plugin_cfg(name)
                en = pm.enabled.get(name, False)
                print(json.dumps({"name": name, "enabled": en, "meta": meta, "config": cfg}, indent=2))
                return True
            if sub == "reload":
                if len(parts)>2 and parts[2] != "all":
                    print(pm.reload_one(parts[2])); return True
                pm.reload_all(); print("reloaded all"); return True
            if sub == "enable" and len(parts)>2:
                print(pm.set_enabled(parts[2], True)); return True
            if sub == "disable" and len(parts)>2:
                print(pm.set_enabled(parts[2], False)); return True
            if sub == "set" and len(parts)>4:
                print(pm.set_plugin_cfg(parts[2], parts[3], " ".join(parts[4:])))
                return True
            printc("usage: :plugins | :plugins info NAME | :plugins reload [NAME|all] | :plugins enable NAME | :plugins disable NAME | :plugins set NAME KEY VALUE", "yellow")
            return True

        if cmd == ":dryrun" and len(parts)>1:
            self.dryrun = parts[1].lower()=="on"
            printc(f"dryrun = {self.dryrun}", "yellow"); return True
        if cmd == ":safe" and len(parts)>1:
            self.safe = parts[1].lower()=="on"
            printc(f"safety = {self.safe}", "yellow"); return True
        if cmd == ":model" and len(parts)>1:
            self.model = parts[1]; printc(f"model = {self.model}", "yellow"); return True
        if cmd == ":last":
            printc(self.last_cmd or "(no last command)","cyan"); return True
        if cmd == ":raw" and len(parts) > 1:
            globals()["SUPPRESS_RAW_IF_FILE_TABLE"] = (parts[1].lower() == "on")
            printc(f"table-only mode = {SUPPRESS_RAW_IF_FILE_TABLE}", "yellow")
            return True
        if cmd == ":maxrows" and len(parts) > 1 and parts[1].isdigit():
            globals()["MAX_TABLE_ROWS"] = int(parts[1])
            printc(f"max table rows = {MAX_TABLE_ROWS}", "yellow")
            return True
        if cmd == ":git":
            git_mode()
            return True

        # Phase 8/10 DBus Integrations
        if cmd == ":health":
            if not self.dbus:
                printc("D-Bus integration not available (DBusBridge failed to load).", "red"); return True
            health = self.dbus.get_system_health()
            if not health:
                printc("Failed to retrieve system health (daemon may be down).", "yellow"); return True
            table = Table(title="System Circuit Breakers", box=box.SIMPLE_HEAVY, header_style="bold cyan")
            table.add_column("Component", style="bold")
            table.add_column("State", width=12)
            table.add_column("Failures", justify="right")
            comps = health.get("components", {})
            for comp_name, comp_data in comps.items():
                state = comp_data.get("state", "unknown")
                c_str = f"[green]{state}[/green]" if state == "closed" else f"[red]{state}[/red]"
                table.add_row(comp_name, c_str, str(comp_data.get("failure_count", 0)))
            _console.print(table)
            _console.print(f"[dim]Overall Healthy: {health.get('overall_healthy', False)}[/dim]")
            return True

        if cmd == ":perf":
            if not self.dbus:
                printc("D-Bus integration not available.", "red"); return True
            perf = self.dbus.get_perf_report()
            if not perf:
                printc("Failed to retrieve perf report (daemon may be down).", "yellow"); return True
            table = Table(title="Performance Tracer (Latency)", box=box.SIMPLE_HEAVY, header_style="bold cyan")
            table.add_column("Trace", style="bold")
            table.add_column("Count", justify="right")
            table.add_column("p50 (ms)", justify="right")
            table.add_column("p95 (ms)", justify="right")
            table.add_column("Max (ms)", justify="right", style="red")
            histograms = perf.get("histograms", {})
            for trace_name, hist in histograms.items():
                table.add_row(
                    trace_name,
                    str(hist.get("count", 0)),
                    f"{hist.get('p50', 0):.1f}",
                    f"{hist.get('p95', 0):.1f}",
                    f"{hist.get('max', 0):.1f}"
                )
            _console.print(table)
            _console.print(f"[dim]Total traces recorded: {perf.get('trace_count', 0)}[/dim]")
            return True

        if cmd == ":suggestions":
            if not self.dbus:
                printc("D-Bus integration not available.", "red"); return True
            n = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 5
            suggs = self.dbus.get_suggestions(n)
            if not suggs:
                printc("(no active coordinator suggestions)", "dim"); return True
            table = Table(title="Active Coordinator Suggestions", box=box.SIMPLE_HEAVY, header_style="bold cyan")
            table.add_column("Type", style="bold")
            table.add_column("Triggered By", overflow="fold")
            table.add_column("Priority", justify="right")
            table.add_column("NL Hint")
            for s in suggs:
                table.add_row(
                    s.get("type", "unknown"),
                    s.get("data", {}).get("trigger", ""),
                    str(s.get("priority", 0)),
                    s.get("nl_hint", "")
                )
            _console.print(table)
            return True

        if cmd == ":triage":
            if not self.dbus:
                printc("D-Bus integration not available.", "red"); return True
            if len(parts) < 2:
                printc("Usage: :triage scan [path] | :triage duplicates | :triage config | :triage trash", "yellow")
                return True
            subcmd = parts[1]
            if subcmd == "scan":
                paths = parts[2:] if len(parts) > 2 else []
                res = self.dbus.start_triage_scan(paths)
                for r in res:
                    printc(f"Scan `{r.get('path')}` -> {r.get('status')} ({r.get('file_count')} files)", "cyan")
            elif subcmd == "duplicates":
                res = self.dbus.get_duplicates()
                print(json.dumps(res, indent=2))  # Display the raw dupe dict
            elif subcmd == "trash":
                res = self.dbus.list_trash()
                print(json.dumps(res, indent=2))
            elif subcmd == "config":
                res = self.dbus.get_triage_config()
                print(json.dumps(res, indent=2))
            else:
                printc(f"Unknown triage subcmd: {subcmd}", "red")
            return True


        # Phase T: handle Super Terminal internal commands
        try:
            from anion_terminal_phaseT import PhaseTMixin
            if PhaseTMixin.handle_internal_phaseT(self, line):
                return True
        except Exception:
            pass

        return False
    def run_shell_guarded(self, cmd: str, nl: str = "", route: str = "", client: str = "terminal"):
        """
        Always preflight + confirm (beginner) before executing any shell command.
        Use this from tools/plugins to prevent bypass.
        """
        cmd = (cmd or "").strip()
        if not cmd:
            return {"returncode": -1, "stdout": "", "stderr": "EMPTY_CMD", "duration": 0.0}

        # daemon preflight
        try:
            pr = call(
                "preflight",
                {"nl": nl or cmd, "cmd": cmd, "cwd": os.getcwd(), "client": client},
                timeout=4.0,
            )
            if pr.get("ok"):
                pd = pr.get("data") or {}
                allow = bool(pd.get("allow", True))
                deny_reason = pd.get("deny_reason")
                risk = (pd.get("risk") or "SAFE").strip().upper()
                confirm_required = bool(pd.get("confirm_required", risk != "SAFE"))

                if not allow:
                    return {"returncode": -1, "stdout": "", "stderr": f"BLOCKED: {deny_reason or 'policy'}", "duration": 0.0}

                if self.beginner and confirm_required and not _confirm_for_risk(risk):
                    return {"returncode": 130, "stdout": "", "stderr": "CANCELLED", "duration": 0.0}
        except Exception:
            # daemon down → fallback to local risk
            risk = _risk_level(cmd)
            if self.beginner and risk != "SAFE" and not _confirm_for_risk(risk):
                return {"returncode": 130, "stdout": "", "stderr": "CANCELLED", "duration": 0.0}

        # execute
        if self.dryrun:
            return {"returncode": 0, "stdout": "(dry-run)", "stderr": "", "duration": 0.0}
        return self.run_shell(cmd)

    def run_shell(self, command: str) -> dict[str, Any]:
        result = sh(command)
        # Phase T: record execution for predictive suggestions
        if getattr(self, '_phaseT_enabled', False):
            try:
                from anion_terminal_phaseT import PhaseTMixin
                PhaseTMixin.post_execute(self, command, result)
            except Exception:
                pass
        return result

        # --------- Intelligent intent handlers ----------
    def maybe_handle_install_intent(self, line: str) -> dict[str, Any] | None:
        m = re.match(r"^(install|add|setup)\s+(.+)$", line.strip(), re.I)
        if not m:
            return None

        target = m.group(2).strip()
        printc(f"[smart-install] resolving '{target}' across: {', '.join(self.pkg.pm_order)}", "dim")

        # ---- Safety: refuse obviously-non-package inputs ----
        tl = target.lower()
        if any(x in tl for x in ["rm -rf", "rm -r", "wipe", "format", "delete everything", "in root", " /", "/etc", "/usr", "/var"]):
            printc("[BLOCKED] That doesn't look like a package name. Refusing smart-install for safety.", "red")
            return {"returncode": -1, "stdout": "", "stderr": "BLOCKED_SMART_INSTALL_NOT_A_PACKAGE", "duration": 0.0}

        # ---- Safety: smart install often uses sudo; always confirm in BEGINNER mode ----
        # Use daemon policy_check so the rule is centralized.
        try:
            pr = call("policy_check", {"cmd": f"sudo <pkg-manager> install {target}", "cwd": os.getcwd()}, timeout=4.0)
            if pr.get("ok"):
                pd = pr.get("data") or {}
                allow = bool(pd.get("allow")) if "allow" in pd else True
                deny_reason = pd.get("deny_reason")
                risk = (pd.get("risk") or "MODERATE").strip().upper()
                confirm_required = bool(pd.get("confirm_required")) if "confirm_required" in pd else True
                reasons = pd.get("reasons") or []

                if not allow:
                    printc("[BLOCKED] " + (deny_reason or "Smart-install blocked by policy"), "red")
                    if reasons:
                        printc("Reasons:", "red")
                        for r in reasons[:5]:
                            printc(f"  • {r}", "red")
                    return {"returncode": -1, "stdout": "", "stderr": "BLOCKED_BY_DAEMON_POLICY", "duration": 0.0}

                if self.beginner and confirm_required and not _confirm_for_risk(risk):
                    printc("Cancelled.", "yellow")
                    return {"returncode": 130, "stdout": "", "stderr": "CANCELLED", "duration": 0.0}
        except Exception:
            # fallback: still confirm in beginner mode
            if self.beginner and not _confirm_for_risk("MODERATE"):
                printc("Cancelled.", "yellow")
                return {"returncode": 130, "stdout": "", "stderr": "CANCELLED", "duration": 0.0}

        if self.dryrun:
            printc(f"(dry-run) would attempt smart install of: {target}", "yellow")
            return {"returncode": 0, "stdout": "(dry-run)", "stderr": "", "duration": 0.0, "pm": "(auto)", "pkg": target}

        return self.pkg.smart_install(target)


    def maybe_handle_remove_intent(self, line: str) -> dict[str, Any] | None:
        m = re.match(r"^(uninstall|remove|delete)\s+(.+)$", line.strip(), re.I)
        if not m:
            return None

        target = m.group(2).strip()
        printc(f"[smart-remove] resolving '{target}' across: {', '.join(self.pkg.pm_order)}", "dim")

        # ---- Safety: refuse filesystem-like requests (this is package removal, not rm) ----
        tl = target.lower()
        if any(x in tl for x in ["rm -rf", "rm -r", "everything", "in root", " /", "/etc", "/usr", "/var", "/home", "../", "~/" ]):
            printc("[BLOCKED] Smart-remove is for packages/apps, not filesystems. Refusing for safety.", "red")
            return {"returncode": -1, "stdout": "", "stderr": "BLOCKED_SMART_REMOVE_NOT_A_PACKAGE", "duration": 0.0}

        # ---- Safety: smart remove uses sudo frequently; gate via daemon policy ----
        try:
            pr = call("policy_check", {"cmd": f"sudo <pkg-manager> remove {target}", "cwd": os.getcwd()}, timeout=4.0)
            if pr.get("ok"):
                pd = pr.get("data") or {}
                allow = bool(pd.get("allow")) if "allow" in pd else True
                deny_reason = pd.get("deny_reason")
                risk = (pd.get("risk") or "DANGEROUS").strip().upper()
                confirm_required = bool(pd.get("confirm_required")) if "confirm_required" in pd else True
                reasons = pd.get("reasons") or []

                if not allow:
                    printc("[BLOCKED] " + (deny_reason or "Smart-remove blocked by policy"), "red")
                    if reasons:
                        printc("Reasons:", "red")
                        for r in reasons[:5]:
                            printc(f"  • {r}", "red")
                    return {"returncode": -1, "stdout": "", "stderr": "BLOCKED_BY_DAEMON_POLICY", "duration": 0.0}

                if self.beginner and confirm_required and not _confirm_for_risk(risk):
                    printc("Cancelled.", "yellow")
                    return {"returncode": 130, "stdout": "", "stderr": "CANCELLED", "duration": 0.0}
        except Exception:
            # fallback: still confirm in beginner mode
            if self.beginner and not _confirm_for_risk("DANGEROUS"):
                printc("Cancelled.", "yellow")
                return {"returncode": 130, "stdout": "", "stderr": "CANCELLED", "duration": 0.0}

        if self.dryrun:
            printc(f"(dry-run) would attempt smart removal of: {target}", "yellow")
            return {"returncode": 0, "stdout": "(dry-run)", "stderr": "", "duration": 0.0, "pm": "(auto)", "pkg": target}

        return self.pkg.smart_remove(target)


    # -------------- Main loop -----------------------
    def loop(self):
        self.banner()
        while True:
            try:
                if getattr(self, '_phaseT_enabled', False):
                    from anion_terminal_phaseT import PhaseTMixin
                    PhaseTMixin.show_suggestions(self)
                    prompt_text = PhaseTMixin.build_prompt(self)
                else:
                    prompt_text = "ANION > "
                line = input(prompt_text).strip()
                 # FS v1: cached-result navigation ("open result N", "show lines A-B of result N")
                                # -----------------------------
                # FS v1 deterministic rewrites (terminal-owned)
                # -----------------------------
                tool_call = deterministic_nl_files_search(line)
                if tool_call:
                    printc(f'↪ [Tool] {tool_call}', "magenta")
                    result = _run_tool_string_in_terminal(self, tool_call)  # you already have/added this helper
                    rc = result.get("returncode", 0)
                    printc(f"⏱  {result.get('duration',0):.2f}s   exit={rc}", "dim")
                    render_file_listing_or_stdout(result.get("stdout",""), result.get("stderr",""))
                    continue

                rewritten = None
                try:
                    rewritten = _rewrite_open_result(line) or _rewrite_open_path(line)
                except Exception:
                    rewritten = None

                if rewritten:
                    # Execute tool directly in terminal for stability (no daemon intent).
                    printc(f"↪ [Tool] {rewritten}", "magenta")
                    result = _run_tool_string_in_terminal(self, rewritten)
                    rc = result.get("returncode", 0)
                    stdout = result.get("stdout", "") or ""
                    stderr = result.get("stderr", "") or ""
                    printc(f"⏱  {result.get('duration',0):.2f}s   exit={rc}", "dim")
                    render_file_listing_or_stdout(stdout, stderr)
                    append_history({
                        "time": now_iso(),
                        "nl": line,
                        "command": f"TOOL: {rewritten}",
                        "returncode": rc,
                        "stdout": stdout[:4000],
                        "stderr": stderr[:4000],
                        "model": self.model
                    })
                    continue

                raw_l = (line or "").lower()
                # block common catastrophic intents / explicit rm -rf /
                if ("rm -rf /" in raw_l) or ("rm -r /" in raw_l) or ("delete everything in root" in raw_l) or ("delete everything in /" in raw_l):
                    printc("[BLOCKED] Refusing: destructive request targeting system root.", "red")
                    append_history({
                        "time": now_iso(),
                        "nl": line,
                        "command": "(blocked preflight)",
                        "returncode": -1,
                        "stdout": "",
                        "stderr": "BLOCKED_PREFLIGHT_ROOT_DELETE",
                        "model": self.model
                    })
                    continue
                if not line:
                    continue
                ll = line.lower()
                if ll in ("recent", "activity", "history"):
                    line = "show recent activity"
                if line.startswith(":"):
                    if self.handle_internal(line):
                        continue
              # -----------------------------
                # FS v1: "open result N" / "show lines A-B of result N"
                # Rewrites into explicit TOOL call using cached files_search results.
                # -----------------------------
                import re
                rewritten = _rewrite_open_result(line)
                if rewritten:
                    line = rewritten
                if line.strip().lower().startswith("files_open_snippet("):
                    # don't let any later handlers reinterpret it
                    pass
                elif re.match(r"^\s*(open\s+result|show\s+lines?)\b", (line or ""), flags=re.IGNORECASE):
                    printc("No cached results. First run: find file <name>  (or files_search(...))", "yellow")
                    continue

                # Initialize variables safely at the start of every loop
                # Initialize variables safely at the start of every loop
                cmd = None
                log_cmd = "(no command)"
                rc = 0
                stdout = ""
                stderr = ""
                result = {"returncode": 0, "stdout": "", "stderr": "", "duration": 0.0}

                # Always-defined AI vars (prevents UnboundLocalError / NameError everywhere)
                route = ""              # "DETERMINISTIC" | "LOCAL_PLANNER" | "" (legacy)
                goal = ""
                plan = []
                thought_block = ""
                thought = ""
                evidence = []

                # Phase T: Predictive suggestions shortcuts
                if getattr(self, '_phaseT_enabled', False):
                    try:
                        from anion_terminal_phaseT import PhaseTMixin
                        # Check suggestion shortcuts (user typed '1' or '2')
                        remap = PhaseTMixin.try_handle_suggestion(self, line)
                        if remap:
                            line = remap
                        # Phase T intent routing
                        intent_result = PhaseTMixin.try_intent_route(self, line)
                        if intent_result is not None:
                            # Auto-execute requested by Phase T (e.g. run tests or raw shell)
                            if intent_result.get("execute"):
                                self.last_cmd = intent_result["execute"]
                                exec_res = self.run_shell_guarded(intent_result["execute"], nl=line, route="PHASE_T")
                                rc = exec_res["returncode"]
                                stdout = exec_res.get("stdout", "")
                                stderr = exec_res.get("stderr", "")
                                render_file_listing_or_stdout(stdout, stderr)

                                append_history({
                                    "time": now_iso(), "nl": line,
                                    "command": intent_result["execute"],
                                    "returncode": rc,
                                    "stdout": stdout[:4000],
                                    "stderr": stderr[:4000],
                                    "model": self.model
                                })
                            else:
                                append_history({
                                    "time": now_iso(), "nl": line,
                                    "command": f"(phaseT:{intent_result.get('intent','')})",
                                    "returncode": 0 if intent_result.get('ok') else 1,
                                    "stdout": intent_result.get('message','')[:4000],
                                    "stderr": "",
                                    "model": self.model
                                })

                            # If the intent orchestrated a custom prompt, fall through to the AI pipeline
                            if intent_result.get("use_llm") and intent_result.get("llm_prompt"):
                                line = intent_result["llm_prompt"]
                            else:
                                continue
                    except Exception:
                        pass

                # 1) Smart install/remove
                smart_result = self.maybe_handle_install_intent(line) or self.maybe_handle_remove_intent(line)
                if smart_result is not None:
                    rc = smart_result.get("returncode", 1)
                    stdout = smart_result.get("stdout","")
                    stderr = smart_result.get("stderr","")
                    if rc == 0:
                        printc("✓ smart operation succeeded", "green")
                    render_file_listing_or_stdout(stdout, stderr)
                    append_history({
                        "time": now_iso(), "nl": line, "command": f"(smart) {line}",
                        "returncode": rc, "stdout": stdout[:4000], "stderr": stderr[:4000],
                        "model": self.model
                    })
                    continue

                # --- Deterministic Handlers ---
                rewritten = _rewrite_open_result(line)
                if rewritten:
                    line = rewritten
                det_cmd = deterministic_nl_to_find(line)
                if det_cmd:
                    self.last_cmd = det_cmd
                    printc(f"↪ {det_cmd}", "cyan")
                    if self.safe and is_dangerous(det_cmd):
                        printc("[BLOCKED] dangerous command.", "red")
                    else:
                        result = self.run_shell(det_cmd) if not self.dryrun else result
                        rc = result["returncode"]
                        stdout = result.get("stdout", "")
                        stderr = result.get("stderr", "")
                        printc(f"⏱  {result.get('duration',0):.2f}s   exit={rc}", "dim")
                        render_file_listing_or_stdout(stdout, stderr)
                        append_history({"time":now_iso(),"nl":line,"command":det_cmd,"returncode":rc,"stdout":stdout[:4000],"stderr":stderr[:4000],"model":self.model})
                    continue

                # --- AI AGENT LOGIC ---

                # Build Context
                # Build Context (prefer daemon context_pack)
                recent = load_history(6)
                tail = [f"User: {e.get('nl','')}\nCmd: {e.get('command','')}\nExit: {e.get('returncode')}" for e in recent]
                history_tail = "\n\n".join(tail)

                ai_context = ""
                try:
                    cp = call(
                        "context_pack",
                        {
                            "max_terminal": 12,
                            "max_errors": 6,
                            "max_undo": 6,
                            "max_summaries": 5,
                            "exclude_telemetry": True,
                        },
                        timeout=4.0,
                    )
                    if cp.get("ok"):
                        ai_context = (cp.get("data") or {}).get("text", "") or ""
                except Exception:
                    ai_context = ""

                # Inject Pinned File
                full_context = ai_context
                if hasattr(self, "pinned_content") and self.pinned_content:
                    full_context = self.pinned_content + "\n\n" + ai_context

                # Phase T: inject semantic context
                if getattr(self, '_phaseT_enabled', False):
                    try:
                        from anion_terminal_phaseT import PhaseTMixin
                        full_context = PhaseTMixin.inject_context_to_prompt(self, full_context)
                    except Exception:
                        pass


                plugin_tools_prompt = self.plugins.get_tools_prompt()

                # Get AI Response
                # Get AI Response
                # Get AI Response (prefer daemon intent_v0; fallback to local model)
                # Prefer daemon intent_v1 (JSON); fallback to intent_v0 (string); fallback to local model
                # Prefer daemon intent_v1 (JSON); fallback to intent_v0 (string); fallback to local model
                intent_v1 = None
                intent_string = ""

                # 1) Try daemon intent_v1 (JSON)
                try:
                    r = call("intent_v1", {"text": line, "client": "anion_terminal"}, timeout=8.0)
                    if r.get("ok"):
                        d = r.get("data") or {}
                        a = d.get("action") or {}
                        atype = (a.get("type") or "").strip().upper()
                        acontent = (a.get("content") or "").strip()

                        # Accept only if it looks actionable
                        if atype in ("SHELL", "TOOL", "CHAT") and acontent:
                            intent_v1 = d
                except Exception:
                    intent_v1 = None

                # 2) If no v1, try daemon intent_v0 (string)
                if intent_v1 is None:
                    try:
                        r = call("intent_v0", {"text": line, "client": "anion_terminal"}, timeout=8.0)
                        if r.get("ok") and (r.get("data") or {}).get("intent_string"):
                            intent_string = r["data"]["intent_string"]
                    except Exception:
                        intent_string = ""

                # 3) If still nothing, fallback to local model
                if intent_v1 is None and not intent_string:
                    intent_string = nl_to_command(self.model, line, history_tail, full_context, plugin_tools_prompt)

                # ---- Normalize thought block (works for daemon + local model) ----
                # ---- Normalize thought/action source ----
                risk_override = None

                if intent_v1 is not None:
                    # v1: structured intent (no string parsing needed)
                    goal = (intent_v1.get("goal") or "").strip()
                    plan = intent_v1.get("plan") or []
                    risk_override = (intent_v1.get("risk") or "SAFE").strip().upper()
                    route = (intent_v1.get("route") or "DETERMINISTIC").strip().upper()
                    if self.beginner and route == "DETERMINISTIC":
                        if goal:
                            printc(f"Goal: {goal}", "dim")
                        if plan:
                            printc("Plan:", "dim")
                            for p in plan[:3]:
                                printc(f"  • {p}", "dim")
                    action_type = (intent_v1.get("action") or {}).get("type", "").strip().upper()
                    content = (intent_v1.get("action") or {}).get("content", "").strip()
                    # ---- Route is authoritative ----

                    # if self.beginner and route != "LOCAL_PLANNER":
                    #     if goal:
                    #         printc(f"Goal: {goal}", "dim")
                    #     if plan:
                    #         printc("Plan:", "dim")
                    #         for p in plan[:5]:
                    #             printc(f"  • {p}", "dim")
                    import re
                    if route == "LOCAL_PLANNER":
                        # Daemon says: use local model planner (NOT the v1 CHAT content).
                        intent_string = nl_to_command(self.model, line, history_tail, full_context, plugin_tools_prompt)

                        # Keep legacy vars defined so later code doesn't crash
                        thought_block = _extract_thought_block(intent_string) or ""
                        thought = thought_block

                        # Extract ACTION from local model output
                        action_match = re.search(r"(?m)^ACTION:\s*(SHELL|TOOL|CHAT):\s*(.*)", intent_string)
                        if action_match:
                            action_type = action_match.group(1).upper()
                            content = action_match.group(2).strip()
                        else:

                            action_type = "CHAT"
                            content = (intent_string or "").strip()

                        # Important: treat this like legacy mode now
                        intent_v1 = None


                    # ---- Auto-fallback to local AI planner when v1 is basically saying "I can't" ----
                    # If daemon returns CHAT with a fallback-ish message, run local model planner to produce ACTION.
                    # ---- Route-based execution (authoritative) ----

                    if route == "LOCAL_PLANNER":
                        import re
                        # Daemon explicitly says: use local model
                        intent_string = nl_to_command(self.model, line, history_tail, full_context, plugin_tools_prompt)

                        thought_block = _extract_thought_block(intent_string) or ""
                        thought = thought_block

                        action_match = re.search(r"(?m)^ACTION:\s*(SHELL|TOOL|CHAT):\s*(.*)", intent_string)
                        if action_match:
                            action_type = action_match.group(1).upper()
                            content = action_match.group(2).strip()
                        else:
                            action_type = "CHAT"
                            content = (intent_string or "").strip()


                else:
                    # legacy: parse thought/action from intent_string as before
                    thought_block = _extract_thought_block(intent_string) or ""
                    thought = thought_block

                    if intent_string.startswith("__ERR_AI__"):
                        printc(intent_string, "red")
                        continue
                # --- REGEX PARSER (Robust) ---
                import re

                # Extract Thought
                thought_block = _extract_thought_block(intent_string)
                goal, plan, evidence = _extract_goal_plan_evidence(thought_block)

                # Only show a minimal thought hint in non-beginner mode.
                # Goal/Plan is printed elsewhere (once) for deterministic routes.
                if thought_block and (not self.beginner):
                    first_line = thought_block.splitlines()[0].strip() if thought_block else ""
                    if first_line:
                        printc(f"THOUGHT: {first_line}", "dim")



                # Extract Action
                action_match = re.search(r"(?m)^ACTION:\s*(SHELL|TOOL|CHAT):\s*(.*)", intent_string) if intent_v1 is None else None
                # Always define route so we never crash (v0 has no route; v1 provides it)
                route = ""
                if intent_v1 is not None:
                    route = (intent_v1.get("route") or "").strip()


                if intent_v1 is not None:
                    # Use v1 action, but DO NOT skip executor.
                    action_type = (intent_v1.get("action") or {}).get("type", "").strip().upper()
                    content = (intent_v1.get("action") or {}).get("content", "").strip()

                    if not action_type or not content:
                        # v1 malformed → fallback to CHAT
                        action_type = "CHAT"
                        content = "Intent v1 returned empty action; falling back."
                else:
                    if action_match:
                        action_type = action_match.group(1).upper()
                        content = action_match.group(2).strip()
                    else:
                        action_type = "CHAT"
                        content = (intent_string or "").strip()

                if action_type == "SHELL":
                    cmd = content
                    log_cmd = cmd
                    self.last_cmd = cmd
                    printc(f"↪ {cmd}", "cyan")
                    # ---- SECURITY: block sudo suggested by LOCAL_PLANNER ----
                    # If the AI planner proposes sudo, require the user to type sudo explicitly.
                    if (route or "").upper() == "LOCAL_PLANNER" and cmd.strip().startswith("sudo "):
                        # Check if user explicitly typed sudo in the original input
                        if not (line or "").lstrip().lower().startswith("sudo "):
                            printc("⛔ Refusing to run sudo suggested by AI.", "red")
                            printc("If you want sudo, please type it explicitly.", "red")
                            result["stderr"] = "SUDO_MUST_BE_EXPLICIT"
                            result["returncode"] = -1
                            continue

                                    # Evidence gate: if a file is pinned, require at least one EVIDENCE line
                    if self.pinned_content and not evidence:
                        printc("⚠ Pinned file is present, but I didn't see any EVIDENCE quoted from it.", "yellow")
                        printc("Refusing to run commands based on unverified assumptions.", "yellow")
                        printc("Ask me to: 'search the repo', 'run rg', or re-pin the correct file.', or try again.", "yellow")
                        result["stderr"] = "NO_EVIDENCE_FOR_PINNED_FILE"
                        result["returncode"] = -2

                    elif self.safe and is_dangerous(cmd):
                            printc("[BLOCKED] dangerous command.", "red")
                            result["stderr"] = "BLOCKED"
                            result["returncode"] = -1
                    else:
                        # Prefer daemon policy_check (shared safety); fallback to local heuristics
                        # Prefer daemon policy_check (shared safety); fallback to local heuristics
                        risk = None
                        confirm_required = None
                        policy_reasons = []
                        allow = True
                        deny_reason = None

                        try:
                            pr = call(
                                "preflight",
                                {
                                    "nl": line,           # original user prompt
                                    "cmd": cmd,           # proposed command
                                    "cwd": os.getcwd(),
                                    "client": "terminal",
                                },
                                timeout=4.0,
                            )
                            if pr.get("ok"):
                                pd = pr.get("data") or {}

                                # policy outputs
                                allow = bool(pd.get("allow")) if "allow" in pd else True
                                deny_reason = pd.get("deny_reason")
                                risk = (pd.get("risk") or "").strip().upper() or None
                                confirm_required = bool(pd.get("confirm_required")) if "confirm_required" in pd else None
                                policy_reasons = pd.get("reasons") or []
                        except Exception:
                            pass

                        # Hard-block if daemon denies
                        if not allow:
                            printc("⛔ This action was blocked for safety.", "red")
                            if deny_reason:
                                printc(f"Reason: {deny_reason}", "red")

                            if policy_reasons:
                                printc("Reasons:", "red")
                                for r in policy_reasons[:5]:
                                    printc(f"  • {r}", "red")
                            result["stderr"] = "BLOCKED_BY_DAEMON_POLICY"
                            result["returncode"] = -1
                            # Skip execution of this command
                            continue

                        # Fallback to local heuristics if daemon didn't provide risk
                        if not risk:
                            risk = _risk_level(cmd)
                            # ---- Daemon preflight for LOCAL_PLANNER commands ----
                            confirm_required = False
                            deny_reason = None

                            try:
                                if (route or "").upper() == "LOCAL_PLANNER":
                                    pr = call(
                                        "preflight",
                                        {"nl": line, "cmd": cmd, "cwd": os.getcwd(), "client": "terminal"},
                                        timeout=4.0,
                                    )
                                    if pr.get("ok"):
                                        pd = pr.get("data") or {}
                                        allow = bool(pd.get("allow", True))
                                        deny_reason = pd.get("deny_reason")
                                        risk = (pd.get("risk") or risk).strip().upper()
                                        confirm_required = bool(pd.get("confirm_required", True))

                                        if not allow:
                                            printc("⛔ Blocked by daemon preflight.", "red")
                                            if deny_reason:
                                                printc(f"Reason: {deny_reason}", "red")
                                            result["stderr"] = "BLOCKED_BY_DAEMON_PREFLIGHT"
                                            result["returncode"] = -1
                            except Exception:
                                # daemon down → fallback to local risk logic only
                                pass

                        if confirm_required is None:
                            confirm_required = (risk != "SAFE")
                        # ---- Daemon preflight (required for LOCAL_PLANNER / model-proposed commands) ----
                        try:
                            if (route or "").upper() == "LOCAL_PLANNER":
                                pr = call(
                                    "preflight",
                                    {"nl": line, "cmd": cmd, "cwd": os.getcwd(), "client": "terminal"},
                                    timeout=4.0,
                                )
                                if pr.get("ok"):
                                    pd = pr.get("data") or {}
                                    allow = bool(pd.get("allow", True))
                                    deny_reason = pd.get("deny_reason")
                                    risk = (pd.get("risk") or risk).strip().upper()
                                    confirm_required = bool(pd.get("confirm_required", True))
                                    # Optional: keep reasons for future UI/debug
                                    # reasons = pd.get("reasons", [])

                                    if not allow:
                                        printc("⛔ This action was blocked for safety.", "red")
                                        if deny_reason:
                                            printc(f"Reason: {deny_reason}", "red")
                                        result["stderr"] = "BLOCKED_BY_DAEMON_PREFLIGHT"
                                        result["returncode"] = -1
                                        # Skip execution
                                        exec_result = None
                        except Exception:
                            # If daemon is down, don't break terminal; fall back to local risk logic
                            exec_result = None

# preflight ran earlier and may have set result to blocked

                    if self.beginner and confirm_required and not _confirm_for_risk(risk):
                        printc("Cancelled.", "yellow")
                        result["stderr"] = "CANCELLED"
                        result["returncode"] = 130
                    else:
                        # ---- Step 4 guard ----
                        if result.get("returncode") == -1 and result.get("stderr") == "BLOCKED_BY_DAEMON_PREFLIGHT":
                            continue
                        # ---- STOP execution if daemon preflight blocked ----
                        if result.get("returncode") == -1 and result.get("stderr") == "BLOCKED_BY_DAEMON_PREFLIGHT":
                            # skip running command entirely
                            continue

                        prog_name = cmd.split()[0] if cmd.split() else ""
                        if prog_name in INTERACTIVE_PROGS:
                            exec_result = sh_interactive(cmd)
                        else:
                            exec_result = self.run_shell(cmd)

                                                # Mark as already rendered so the TOOL renderer doesn't print again
                        result = dict(exec_result)
                        result["_rendered"] = True

                        if self.beginner:

                            _print_receipt(goal, plan, risk, [cmd], result)
                            # ---- Receipt logging to AnionD (Intent v0) ----
                        try:
                            call(
                                "receipt_log",
                                    {
                                        "nl": line,                         # original user input
                                        "intent_string": intent_string,     # daemon or model intent
                                        "cmd": cmd,                         # shell command executed
                                        "cwd": os.getcwd(),
                                        "returncode": result.get("returncode"),
                                        "stdout": result.get("stdout", ""),
                                        "stderr": result.get("stderr", ""),
                                        "risk": risk,
                                        "undo": undo_hint,
                                    },
                                    timeout=4.0,
                                )
                        except Exception:
                            pass


                elif action_type == "TOOL":
                    printc(f"↪ [Tool] {content}", "magenta")

                    tool_l = (content or "").lower()
                    if self.beginner and any(k in tool_l for k in ["remove", "purge", "uninstall", "delete", "erase"]):
                        printc("[BLOCKED] Tool action looks destructive (remove/uninstall/delete). Use explicit command or disable BEGINNER mode.", "red")
                        result = {"returncode": -1, "stdout": "", "stderr": "BLOCKED_TOOL_DESTRUCTIVE", "duration": 0.0, "_rendered": True}
                        continue

                    log_cmd = f"TOOL: {content}"

                    # Always define these so we NEVER crash with UnboundLocalError
                    func_name = ""
                    arg_str = ""
                    args = []

                    # Must look like fn(...)
                    if not content or "(" not in content or not content.endswith(")"):
                            result = {"returncode": -1, "stdout": "", "stderr": f"Bad tool syntax: {content}", "duration": 0.0, "_rendered": True}
                    else:
                        try:
                            func_name, arg_str = content.split("(", 1)
                            func_name = (func_name or "").strip()
                            arg_str = (arg_str[:-1] if arg_str.endswith(")") else arg_str).strip()

                                # Simple arg split (good enough for v0); strips quotes/spaces
                            if arg_str:
                                args = [a.strip().strip("'\"") for a in arg_str.split(",") if a.strip()]
                            else:
                                args = []

                            # --------------------------
                            # Built-in tools
                            # --------------------------
                            if func_name == "files_find":
                                paths = files_find(args[0] if args else "", root=".")
                                result = {"returncode": 0, "stdout": "\n".join(paths), "stderr": "", "duration": 0.1, "_rendered": True}

                            elif func_name == "logs_summarize":
                                text = logs_tail(args[0] if args else "", n=200)
                                summ = summarize_text_with_model(self.model, text, title=args[0] if args else "")
                                result = {"returncode": 0, "stdout": summ, "stderr": "", "duration": 0.1, "_rendered": True}

                            elif func_name == "memory_search":
                                # v1+: single-pipe CT access — always go through daemon (authoritative).
                                q = (args[0] if args else "")
                                q = str(q or "").strip()

                                # small nicety: empty query returns nothing
                                if not q:
                                    result = {"returncode": 0, "stdout": "(empty query)", "stderr": "", "duration": 0.0, "_rendered": True}
                                else:
                                    # You can optionally allow k override: memory_search("x", 10)
                                    try:
                                        k = int(args[1]) if len(args) >= 2 and str(args[1]).strip() else 5
                                    except Exception:
                                        k = 5
                                    k = max(1, min(k, 50))

                                    try:
                                        resp = call("search", {"q": q, "k": k, "mode": "hybrid"}, timeout=8.0)
                                    except Exception as e:
                                        result = {"returncode": -1, "stdout": "", "stderr": f"daemon search failed: {type(e).__name__}: {e}", "duration": 0.1, "_rendered": True}
                                    else:
                                        if not resp.get("ok"):
                                            result = {"returncode": -1, "stdout": "", "stderr": resp.get("error", "search failed"), "duration": 0.1, "_rendered": True}
                                        else:
                                            data = resp.get("data") or {}
                                            rows = data.get("rows") or data.get("results") or []

                                            if not rows:
                                                result = {"returncode": 0, "stdout": "(no matches)", "stderr": "", "duration": 0.1, "_rendered": True}
                                            else:
                                                import json
                                                out_lines = []
                                                for i, r in enumerate(rows[:k], 1):
                                                    p = (r.get("path") or "").strip()
                                                    sc = r.get("score", None)
                                                    prev = (r.get("preview") or r.get("text") or r.get("message") or "").strip()

                                                    head = f"{i}."
                                                    if p:
                                                        head += f" {p}"
                                                    if sc is not None:
                                                        try:
                                                            head += f" (score={float(sc):.3f})"
                                                        except Exception:
                                                            head += f" (score={sc})"

                                                    if prev:
                                                        prev = " ".join(prev.split())  # collapse whitespace
                                                        if len(prev) > 180:
                                                            prev = prev[:180] + "..."
                                                        out_lines.append(f"{head}\n   ↳ {prev}")
                                                    else:
                                                        out_lines.append(head)

                                                result = {"returncode": 0, "stdout": "\n".join(out_lines), "stderr": "", "duration": 0.1, "_rendered": True}


                            elif func_name == "events_tail":
                                n = int(args[0]) if len(args) >= 1 and str(args[0]).strip() else 20
                                source = args[1] if len(args) >= 2 else ""
                                contains = args[2] if len(args) >= 3 else ""

                                resp = call("events_tail", {"n": n, "source": source, "contains": contains}, timeout=5.0)
                                if resp.get("ok"):
                                    rows = (resp.get("data") or {}).get("rows") or []
                                    out_lines = []
                                    for r in rows:
                                        ts = r.get("timestamp", "")
                                        src = r.get("source", "")
                                        ev = r.get("event", "")
                                        out_lines.append(f"- [{ts}] {src}: {ev}")
                                    result = {"returncode": 0, "stdout": "\n".join(out_lines), "stderr": "", "duration": 0.1, "_rendered": True}
                                else:
                                    result = {"returncode": -1, "stdout": "", "stderr": resp.get("error", "events_tail failed"), "duration": 0.1, "_rendered": True}

                            elif func_name == "files_search":
                                # usage: files_search(query, k=12, mode="keyword|hybrid|name")
                                query = args[0] if len(args) >= 1 else ""
                                k = int(args[1]) if len(args) >= 2 and str(args[1]).strip() else 12
                                mode = args[2] if len(args) >= 3 and str(args[2]).strip() else "hybrid"
                                # normalize mode aliases
                                ml = (mode or "").strip().lower()

                                # explicit name-only search
                                if ml in ("name", "filename", "path", "paths"):
                                    mode = "name"
                                # keyword/fts-like search
                                elif ml in ("keyword", "files_keyword", "fts"):
                                    mode = "keyword"
                                # semantic/hybrid search
                                elif ml in ("hybrid", "files_hybrid", "content", "semantic", "vector"):
                                    mode = "hybrid"
                                else:
                                    mode = "hybrid"


                                resp = call(
                                    "files_search",
                                    {"query": str(query), "k": int(k), "mode": str(mode)},
                                    timeout=8.0
                                )

                                if resp.get("ok"):
                                    data = resp.get("data") or {}

                                    # ✅ v1: folder summaries (when query is a directory)
                                    summ = data.get("summary")
                                    mode_returned = (data.get("mode") or "").strip()

                                    if summ:
                                        # Render a readable summary block
                                        p = summ.get("path", "")
                                        file_count = summ.get("file_count", 0)
                                        by_role = summ.get("by_role", {}) or {}
                                        by_lang = summ.get("by_language", {}) or {}
                                        newest_path = summ.get("newest_path", "")
                                        newest_mtime = summ.get("newest_mtime", None)
                                        desc = (summ.get("description") or "").strip()
                                        recent = summ.get("recent_activity", []) or []
                                        top_dirs = summ.get("top_dirs", []) or []
                                        signals = summ.get("signals", []) or []

                                        lines = []
                                        lines.append(f"Folder: {p}")
                                        lines.append(f"Files: {file_count}")

                                        if by_lang:
                                            top_lang = sorted(by_lang.items(), key=lambda kv: kv[1], reverse=True)[:8]
                                            lines.append("Languages:")
                                            for k_, v_ in top_lang:
                                                lines.append(f"  • {k_}: {v_}")

                                        if by_role:
                                            top_role = sorted(by_role.items(), key=lambda kv: kv[1], reverse=True)[:8]
                                            lines.append("Roles:")
                                            for k_, v_ in top_role:
                                                lines.append(f"  • {k_}: {v_}")
                                        if top_dirs:
                                            lines.append("Top folders:")
                                            for it in top_dirs[:8]:
                                                name = it.get("name", "")
                                                cnt = it.get("files", 0)
                                                lines.append(f"  • {name}: {cnt} files")
                                        if signals:
                                            lines.append("Signals:")
                                            for s in signals[:12]:
                                                lines.append(f"  • {s}")

                                        if newest_path:
                                            lines.append(f"Newest: {newest_path}")
                                        if newest_mtime:
                                            lines.append(f"Newest mtime: {_fmt_time(newest_mtime)}")

                                        if recent:
                                            lines.append("Recent activity:")
                                            for it in recent[:10]:
                                                mt = it.get("mtime")
                                                if mt:
                                                    mt = it.get("mtime")
                                                    if mt:
                                                        lines.append(f"  • {it.get('path','')}  ({_fmt_time(mt)})")
                                                    else:
                                                        lines.append(f"  • {it.get('path','')}")

                                                else:
                                                    lines.append(f"  • {it.get('path','')}")


                                        if desc:
                                            lines.append("")
                                            lines.append("Description:")
                                            lines.append(desc)
                                        try:
                                            _cache_files_search_results([], k)
                                        except Exception:
                                            pass
                                        import os
                                        if os.environ.get("ANION_FS_AI_SUMMARY", "1") == "1":
                                            try:
                                                prompt = build_grounded_fs_prompt(summ)
                                                ai_text = run_local_model(prompt)
                                                ai_text = _dedupe_repeat_blocks(ai_text)
                                                lines_ai = [ln for ln in ai_text.splitlines() if ln.strip().startswith("-")]
                                                ai_text = "\n".join(lines_ai[:8])

                                                if ai_text.strip().startswith("__ERR_AI__"):
                                                    lines.append("")
                                                    lines.append(f"AI Summary: {ai_text.strip()}")
                                                else:
                                                    lines.append("")
                                                    lines.append("AI Summary (grounded):")
                                                    for ln in ai_text.strip().splitlines():
                                                        lines.append(f"  {ln}")

                                            except Exception as e:
                                                lines.append("")
                                                lines.append(f"AI Summary: __ERR_AI__: {type(e).__name__}: {e}")


                                        result = {
                                            "returncode": 0,
                                            "stdout": "\n".join(lines),
                                            "stderr": "",
                                            "duration": 0.1,
                                            "_rendered": True
                                        }
                                    else:
                                        # Normal files_search list rendering
                                        results = data.get("results") or data.get("rows") or []
# FS v1: cache last search results for "open result N"
                                        try:
                                            _cache_files_search_results(results, k)
                                        except Exception:
                                            pass

                                        if not results:
                                            result = {"returncode": 0, "stdout": "(no matches)", "stderr": "", "duration": 0.1, "_rendered": True}
                                        else:
                                            out_lines = []
                                            for i, r in enumerate(results[:k], 1):
                                                p = (r.get("path") or "").strip()
                                                sc = r.get("score", None)

                                                role = (r.get("role") or "").strip()
                                                lang = (r.get("language") or "").strip()
                                                tag = ""
                                                if role or lang:
                                                    tag = f"  [{role}{'/' if (role and lang) else ''}{lang}]"

                                                if sc is None:
                                                    line_out = f"{i}. {p}{tag}"
                                                else:
                                                    try:
                                                        line_out = f"{i}. {p}  (score={float(sc):.3f}){tag}"
                                                    except Exception:
                                                        line_out = f"{i}. {p}  (score={sc}){tag}"

                                                why = (r.get("why") or "").strip()
                                                if why:
                                                    line_out += f"\n   ↳ {why}"

                                                out_lines.append(line_out)

                                            result = {"returncode": 0, "stdout": "\n".join(out_lines), "stderr": "", "duration": 0.1, "_rendered": True}
                                else:
                                    result = {"returncode": -1, "stdout": "", "stderr": resp.get("error", "files_search failed"), "duration": 0.1, "_rendered": True}



                            elif func_name == "files_open_snippet":
                                path = args[0] if len(args) >= 1 else ""
                                start_line = int(args[1]) if len(args) >= 2 and str(args[1]).strip().isdigit() else 1
                                n_lines = int(args[2]) if len(args) >= 3 and str(args[2]).strip().isdigit() else 120

                                resp = call("files_open_snippet", {"path": path, "start_line": start_line, "n_lines": n_lines}, timeout=6.0)
                                if resp.get("ok"):
                                    d = resp.get("data") or {}
                                    header = f"{d.get('path','')}  (lines {d.get('start_line','?')}-{d.get('end_line','?')})"
                                    text = d.get("text") or ""
                                    result = {"returncode": 0, "stdout": header + "\n" + text, "stderr": "", "duration": 0.1, "_rendered": True}
                                else:
                                    result = {"returncode": -1, "stdout": "", "stderr": resp.get("error", "open failed"), "duration": 0.1, "_rendered": True}

                            elif func_name == "undo_hint":
                                resp = call("events_tail", {"n": 50, "source": "terminal", "contains": "\"undo\":"}, timeout=5.0)
                                if resp.get("ok"):
                                    rows = (resp.get("data") or {}).get("rows") or []
                                    undo = None
                                    for r in rows:
                                        md = r.get("metadata") or ""
                                        try:
                                            j = json.loads(md)
                                            if isinstance(j, dict) and j.get("undo"):
                                                undo = j.get("undo")
                                                break
                                        except Exception:
                                            continue

                                    if undo:
                                        result = {"returncode": 0, "stdout": f"↩ Undo suggestion:\n{undo}", "stderr": "", "duration": 0.1, "_rendered": True}
                                    else:
                                        result = {"returncode": 0, "stdout": "No undo hint found for recent actions.", "stderr": "", "duration": 0.1, "_rendered": True}
                                else:
                                    result = {"returncode": -1, "stdout": "", "stderr": resp.get("error", "undo_hint failed"), "duration": 0.1, "_rendered": True}

                            elif func_name == "undo_apply":
                                # Leave your existing undo_apply implementation here if you already have it.
                                # If you *don't* have it, keep it as "unknown tool" for now.
                                result = {"returncode": -1, "stdout": "", "stderr": "undo_apply not wired in this block", "duration": 0.0, "_rendered": True}

                            elif func_name.startswith("plugin_"):
                                pname = func_name.replace("plugin_", "", 1)
                                ok, out = self.plugins.call(pname, args)
                                result = {"returncode": 0 if ok else -1, "stdout": out, "stderr": "", "duration": 0.1, "_rendered": True}

                            else:
                                result = {"returncode": -1, "stdout": "", "stderr": f"Unknown tool: {func_name}", "duration": 0.0, "_rendered": True}

                        except Exception as e:
                            result = {"returncode": -1, "stdout": "", "stderr": f"Tool Error: {type(e).__name__}: {e}", "duration": 0.0, "_rendered": True}

                    # --- render output (once) ---
                    rc = result.get("returncode", 0)
                    stdout = result.get("stdout", "") or ""
                    stderr = result.get("stderr", "") or ""

                    printc(f"⏱  {result.get('duration',0):.2f}s   exit={rc}", "dim")
                    if not stdout.strip() and not stderr.strip():
                        printc("(no results)", "dim")
                    else:
                        render_file_listing_or_stdout(stdout, stderr)

                    append_history({
                        "time": now_iso(),
                        "nl": line,
                        "command": log_cmd,
                        "returncode": rc,
                        "stdout": stdout[:4000],
                        "stderr": stderr[:4000],
                        "model": self.model
                    })
                    continue


                elif action_type == "CHAT":
                    log_cmd = "CHAT"
                    result = {"returncode":0, "stdout":content, "stderr":"", "duration":0.0}

                else:
                        # Fallback
                    fallback_msg = intent_string
                    if thought_block:
                        fallback_msg = intent_string.replace(f"THOUGHT: {thought_block}", "").strip()
                    if not fallback_msg and thought_block:
                        fallback_msg = thought_block

                    if not fallback_msg and thought: fallback_msg = thought
                    # If model response looks like a request for clarification, offer next steps
                    msg_l = (content or "").strip().lower()
                    if any(k in msg_l for k in ["need", "which", "what", "where", "clarify", "more context", "not sure", "provide"]):
                        printc("Try one of these:", "dim")
                        printc("  • search repo for <term>", "dim")
                        printc("  • find python files importing <module>", "dim")
                        printc("  • show recent activity", "dim")
                        printc("  • last 10 commands", "dim")
                    printc(f"[AI] {fallback_msg}", "blue")
                    log_cmd = "(chat fallback)"
                    result = {"returncode":0, "stdout":fallback_msg, "stderr":"", "duration":0.0}

                # --- Finalize & Log ---
                rc = result.get("returncode", 0)
                stdout = result.get("stdout", "")
                stderr = result.get("stderr", "")
                dur = result.get("duration", 0.0)

                printc(f"⏱  {dur:.2f}s   exit={rc}", "dim")

                if self.logger:
                    try:
                        self.logger.log_ai_query(query=line, tool="anion-agent", context={"intent": log_cmd, "thought": thought_block, "exit_code": rc})
                        if cmd:
                            self.logger.log_terminal(command=cmd, cwd=os.getcwd(), exit_code=rc)
                    except Exception: pass

                render_file_listing_or_stdout(stdout, stderr)

                append_history({
                    "time": now_iso(), "nl": line, "command": log_cmd,
                    "returncode": rc, "stdout": str(stdout)[:4000], "stderr": str(stderr)[:4000],
                    "model": self.model
                })

            except EOFError:
                print(); break
            except KeyboardInterrupt:
                printc("^C","dim"); continue
def main():
    shell = AnionShell(model=DEFAULT_MODEL)
    shell.loop()

if __name__ == "__main__":
    main()

