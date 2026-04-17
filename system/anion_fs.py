#!/usr/bin/env python3
"""
Anion File System Intelligence (v0) — READ-ONLY
Ops:
  - files_search: delegates to CT file_vec search (keyword/hybrid)
  - open_snippet: safe bounded text snippet reader

Design goals:
  - ground truth paths
  - no writes/deletes
  - bounded reads
  - allowed roots restriction (ANION_FS_ROOTS)
"""

from __future__ import annotations
import subprocess
import os
from typing import Any, Dict, List
import fnmatch
import time

FALLBACK_ROOT = os.path.realpath(os.path.expanduser(os.environ.get("ANION_FS_FALLBACK_ROOT", "~/anion")))
FALLBACK_MAX_HITS = 50
FALLBACK_MAX_FILES_SCANNED = 60_000  # safety cap
FALLBACK_MAX_SECONDS = 1.2           # keep it snapp
SNIFF_MAX_BYTES = 2048
SNIFF_MAX_FILE_BYTES = 2_000_000  # only sniff small-ish files

MAX_OPEN_BYTES = 500_000
MAX_OPEN_LINES = 400

def _fallback_find(query: str, root: str, k: int) -> List[Dict[str, Any]]:
    q = (query or "").strip()
    if not q:
        return []

    # if user typed "aniond.py" treat as glob-ish; else substring match
    want_glob = any(ch in q for ch in ["*", "?", "[", "]"])
    ql = q.lower()

    t0 = time.time()
    hits: List[Dict[str, Any]] = []
    scanned = 0

    for dirpath, dirnames, filenames in os.walk(root):
        # time + scan caps
        if (time.time() - t0) > FALLBACK_MAX_SECONDS:
            break
        scanned += 1
        if scanned > FALLBACK_MAX_FILES_SCANNED:
            break

        for name in filenames:
            if (time.time() - t0) > FALLBACK_MAX_SECONDS:
                break

            match = False
            if want_glob:
                match = fnmatch.fnmatch(name, q)
            else:
                match = (ql in name.lower())

            if not match:
                continue

            p = os.path.join(dirpath, name)
            rp = os.path.realpath(p)

            # enforce allowed roots
            if not is_allowed_path(rp):
                continue

            try:
                st = os.stat(rp)
                hits.append({
                    "fid": _fid_for_path(rp),
                    "path": rp,
                    "score": 0.10,  # fallback score (low confidence)
                    "mtime": float(st.st_mtime),
                    "size": int(st.st_size),
                    "preview": "",
                    "why": "fallback_scan",
                })
            except Exception:
                continue

            if len(hits) >= min(k, FALLBACK_MAX_HITS):
                return hits

    return hits


def _name_boost(query: str, path: str) -> float:
    q = (query or "").strip().lower()
    b = os.path.basename(path).lower()
    if not q:
        return 0.0
    if b == q:
        return 10.0
    if q in b:
        return 3.0
    qstem = os.path.splitext(q)[0]
    bstem = os.path.splitext(b)[0]
    if qstem and qstem == bstem:
        return 2.0
    return 0.0


def _infer_role_language(path: str) -> Dict[str, str]:
    name = os.path.basename(path).lower()
    ext = os.path.splitext(name)[1].lower()

    code = {
        ".py": "python", ".js": "javascript", ".ts": "typescript",
        ".jsx": "javascript", ".tsx": "typescript",
        ".go": "go", ".rs": "rust",
        ".c": "c", ".h": "c", ".cpp": "cpp", ".hpp": "cpp",
        ".java": "java", ".kt": "kotlin",
        ".sh": "shell", ".bash": "shell", ".zsh": "shell",
        ".ps1": "powershell", ".lua": "lua", ".rb": "ruby",
    }
    config = {
        ".json": "json", ".yaml": "yaml", ".yml": "yaml", ".toml": "toml",
        ".ini": "ini", ".cfg": "ini", ".conf": "conf", ".env": "env",
        ".service": "systemd",
    }
    data = {".csv": "csv", ".tsv": "tsv", ".db": "sqlite", ".sqlite": "sqlite"}
    docs = {".md": "markdown", ".txt": "text", ".rst": "rst"}

    if name in ("dockerfile", "makefile"):
        return {"role": "config", "language": name}
    if ext in code:
        return {"role": "code", "language": code[ext]}
    if ext in config:
        return {"role": "config", "language": config[ext]}
    if ext == ".log" or "journal" in name:
        return {"role": "log", "language": "text"}
    if ext in data:
        return {"role": "data", "language": data[ext]}
    if ext in docs:
        return {"role": "doc", "language": docs[ext]}
    return {"role": "other", "language": "unknown"}

def _norm_mode(mode: str) -> str:
    m = (mode or "hybrid").strip().lower()
    # accept terminal/legacy aliases
    aliases = {
        "files_keyword": "keyword",
        "files_hybrid": "hybrid",
        "files_embed": "embed",
        "name_only": "name",
        "filename": "name",
        "content": "embed",
        "semantic": "embed",
    }
    return aliases.get(m, m)

import os, time
from typing import Any, Dict, List, Tuple, Optional

# ----------------------------
# v1 semantic awareness
# ----------------------------

_CODE_EXT = {
    ".py": "python",
    ".js": "javascript",
    ".ts": "typescript",
    ".jsx": "javascript",
    ".tsx": "typescript",
    ".go": "go",
    ".rs": "rust",
    ".c": "c",
    ".h": "c",
    ".cpp": "cpp",
    ".hpp": "cpp",
    ".java": "java",
    ".kt": "kotlin",
    ".sh": "shell",
    ".bash": "shell",
    ".zsh": "shell",
    ".ps1": "powershell",
    ".lua": "lua",
    ".rb": "ruby",
}

_CONFIG_EXT = {
    ".json": "json",
    ".yaml": "yaml",
    ".yml": "yaml",
    ".toml": "toml",
    ".ini": "ini",
    ".cfg": "ini",
    ".conf": "conf",
    ".env": "env",
    ".service": "systemd",
}

_DATA_EXT = {
    ".csv": "csv",
    ".tsv": "tsv",
    ".parquet": "parquet",
    ".sqlite": "sqlite",
    ".db": "sqlite",
}

_DOC_EXT = {
    ".md": "markdown",
    ".txt": "text",
    ".rst": "rst",
}

_LOG_EXT = {
    ".log": "log",
}


def _infer_role_language_from_content(path: str, preview: str) -> Dict[str, str]:
    s = (preview or "").lstrip()
    sl = s.lower()
    name = os.path.basename(path).lower()

    # shebang
    if s.startswith("#!"):
        if "python" in sl:
            return {"role": "code", "language": "python"}
        return {"role": "code", "language": "shell"}

    # JSON-ish
    if s.startswith("{") or s.startswith("["):
        return {"role": "config", "language": "json"}

    # YAML-ish
    if sl.startswith("---") or "\n" in s and (":" in s.split("\n", 1)[0]):
        # crude but useful
        return {"role": "config", "language": "yaml"}

    # INI-ish
    if s.startswith("[") and "]" in s.split("\n", 1)[0]:
        return {"role": "config", "language": "ini"}

    # Python hints
    if "def " in s or "import " in s or "from " in s:
        return {"role": "code", "language": "python"}

    # mostly printable -> text/doc
    printable = sum(1 for ch in s[:1000] if ch == "\n" or ch == "\t" or (32 <= ord(ch) <= 126))
    total = max(1, min(len(s), 1000))
    if (printable / total) > 0.95:
        # treat as doc/text unless filename screams config
        if name.endswith((".env", ".conf", ".cfg")):
            return {"role": "config", "language": "text"}
        return {"role": "doc", "language": "text"}

    return {"role": "other", "language": "unknown"}


# ----------------------------
# v1 folder summaries
# ----------------------------



def folder_summary(dir_path: str, max_files: int = 50000, max_seconds: float = 1.5) -> Dict[str, Any]:
    TOP_DIRS_N = 8
    top_dirs_counter: Dict[str, int] = {}
    signals: List[str] = []
    EXCLUDE_DIRS = {".git", ".venv", "__pycache__", ".mypy_cache", ".pytest_cache", "node_modules", "dist", "build", ".anion", "trash", "snapshots", ".anion_trash"}
    EXCLUDE_EXTS = {".pyc", ".pyo", ".so", ".o", ".a", ".bin"}
    t0 = time.time()
    by_role: Dict[str, int] = {}
    by_lang: Dict[str, int] = {}
    file_count = 0
    newest_mtime, newest_path = 0.0, ""
    recent: List[tuple[float, str]] = []

    RECENT_N = 12
    def _exists(root: str, name: str) -> bool:
        return os.path.exists(os.path.join(root, name))

    # Phase 8 Resource Scaling
    try:
        from anion_resource_monitor import ResourceMonitor
        rm = ResourceMonitor()
        if rm.is_critical():
            max_seconds = min(0.4, max_seconds)
    except Exception:
        pass


    for sig in ["README.md","README.txt","DAEMON_API.md","pyproject.toml","requirements.txt","setup.py","package.json","tsconfig.json",".git",".gitignore"]:
        if _exists(dir_path, sig):
            signals.append(sig)

    for root, dirs, files in os.walk(dir_path):
        dirs[:] = [d for d in dirs if d not in EXCLUDE_DIRS]
        for name in files:
            if (time.time() - t0) > max_seconds or file_count >= max_files:
                break
            ext = os.path.splitext(name)[1].lower()
            if ext in EXCLUDE_EXTS:
                continue
            p = os.path.realpath(os.path.join(root, name))
            if not is_allowed_path(p):
                continue
                # v1: top-level folder stats (one level under dir_path)
            try:
                rel = os.path.relpath(p, dir_path)
                top = rel.split(os.sep, 1)[0] if rel else ""
                if top and top not in (".", ""):
                    # skip root-level files (e.g. ".gitignore") from "Top folders"
                    if os.sep not in rel:
                        continue
                    top_dirs_counter[top] = top_dirs_counter.get(top, 0) + 1

            except Exception:
                pass

            try:
                st = os.stat(p)
            except Exception:
                continue

            file_count += 1
            meta = _infer_role_language(p)
                        # v1.1: content sniff for unknown/ext-less files (folder summary)
            if meta.get("language") == "unknown":
                try:
                    if st.st_size <= SNIFF_MAX_FILE_BYTES:
                        with open(p, "rb") as f:
                            head = f.read(SNIFF_MAX_BYTES)
                        preview = head.decode("utf-8", errors="replace")
                        meta = _infer_role_language_from_content(p, preview)
                except Exception:
                    pass

            by_role[meta["role"]] = by_role.get(meta["role"], 0) + 1
            by_lang[meta["language"]] = by_lang.get(meta["language"], 0) + 1

            mt = float(st.st_mtime)
            if mt > newest_mtime:
                newest_mtime, newest_path = mt, p

            recent.append((mt, p))
            recent.sort(reverse=True, key=lambda x: x[0])
            recent = recent[:RECENT_N]

        if (time.time() - t0) > max_seconds or file_count >= max_files:
            break

    top_role = max(by_role, key=by_role.get) if by_role else "other"
    top_lang = max(by_lang, key=by_lang.get) if by_lang else "unknown"

    if by_role.get("code", 0) >= 5:
        desc = f"Likely a {top_lang} codebase (dominant role: code)."
    elif by_role.get("config", 0) >= 3 and by_role.get("code", 0) == 0:
        desc = "Likely a configuration/environment folder."
    elif by_role.get("log", 0) >= 3:
        desc = "Likely a logs/output folder."
    else:
        desc = f"Mixed folder (top role: {top_role}, top language: {top_lang})."
    
    top_dirs = [{"name": k, "files": v} for k, v in sorted(top_dirs_counter.items(), key=lambda kv: kv[1], reverse=True)[:TOP_DIRS_N]]

    # Phase 4 semantic FS: Quick dependency graph extraction for Python
    dep_graph: Dict[str, List[str]] = {}
    import re
    # Match `import X`, `import X, Y`, `from X import Y`
    re_import = re.compile(r"^(?:from\s+([a-zA-Z0-9_.]+)\s+import|import\s+([a-zA-Z0-9_., ]+))")
    
    # We only scan the most recent/important files for the graph if under caps
    MAX_GRAPH_HITS = 100
    graph_hits = 0
    t_start_graph = time.time()
    
    for _, p in recent:
        if graph_hits >= MAX_GRAPH_HITS or (time.time() - t_start_graph) > 0.5:
            break
        if p.endswith(".py") and os.path.isfile(p):
            try:
                deps = set()
                with open(p, "r", encoding="utf-8", errors="ignore") as f:
                    # just read top 100 lines
                    for _ in range(100):
                        line = f.readline()
                        if not line: break
                        line = line.strip()
                        m = re_import.match(line)
                        if m:
                            pkg = m.group(1) or m.group(2)
                            if pkg:
                                # clean up `import A, B`
                                for part in pkg.split(","):
                                    clean = part.strip().split(" ")[0].split(".")[0]
                                    if clean and clean not in ("import", "from"):
                                        deps.add(clean)
                if deps:
                    rel_p = os.path.relpath(p, dir_path)
                    dep_graph[rel_p] = sorted(list(deps))
                    graph_hits += 1
            except Exception:
                pass


    return {
        "path": os.path.realpath(dir_path),
        "file_count": file_count,
        "by_role": dict(sorted(by_role.items(), key=lambda kv: kv[1], reverse=True)),
        "by_language": dict(sorted(by_lang.items(), key=lambda kv: kv[1], reverse=True)),
        "newest_mtime": newest_mtime,
        "newest_path": newest_path,
        "recent_activity": [{"mtime": mt, "path": p} for mt, p in recent],
        "description": desc,
        "elapsed_sec": time.time() - t0,
        "top_dirs": top_dirs,
        "signals": signals,
        "dependency_graph": dep_graph,
        "capped": (file_count >= max_files) or ((time.time() - t0) > max_seconds),
    }

def files_search(logger, query: str, k: int = 12, mode: str = "hybrid") -> Dict[str, Any]:
    if os.environ.get("ANION_FS_DEBUG") == "1":
        print("FS allowed roots:", allowed_roots())

    q = (query or "").strip()
    if not q:
        return {"ok": True, "data": {"rows": [], "results": []}}

    k = max(1, min(int(k or 12), 50))

    # v1 folder summaries: if query looks like a directory path
    maybe_path = os.path.expanduser(q)
    if ("/" in q or q.startswith(".")) and os.path.isdir(maybe_path):
        rp_dir = os.path.realpath(maybe_path)
        if is_allowed_path(rp_dir):
            summ = folder_summary(rp_dir)
            return {"ok": True, "data": {"rows": [], "results": [], "summary": summ, "query": q, "mode": "folder_summary"}}

    # normalize mode to what caller expects
    m = (mode or "hybrid").strip().lower()
    if m not in ("keyword", "hybrid", "name"):
        m = "hybrid"
    # v1: folder summary if query is a directory path
    q_exp = os.path.expanduser(q)
    if os.path.isdir(q_exp):
        rp_dir = os.path.realpath(q_exp)
        if is_allowed_path(rp_dir):
            summ = folder_summary(rp_dir)
            return {"ok": True, "data": {"mode": "folder_summary", "summary": summ, "results": [], "rows": []}}
    # v1: if query is a directory path, return folder summary
    qp = os.path.realpath(os.path.expanduser(q))
    if os.path.isdir(qp):
        if not is_allowed_path(qp):
            return {"ok": False, "error": f"Path not allowed: {qp}"}
        summ = folder_summary(qp)
        return {"ok": True, "data": {"mode": "summary", "summary": summ, "rows": []}}


    # --- Primary: CT index search ---
    rows: List[Dict[str, Any]] = []
    try:
        if m in ("keyword", "name"):
            rows = logger.search_files_keyword(q, k=k)
        else:
            # Phase 2/8: Use DBusBridge Semantic Search
            try:
                from anion_dbus_bridge import DBusBridge
                bridge = DBusBridge()
                dbus_hits = bridge.search(q, k)
                
                # Transform dbus hits to match expected RPC schema
                rows = []
                for h in dbus_hits:
                    row = dict(h)
                    if "snippet" in row and "preview" not in row:
                        row["preview"] = row["snippet"]
                    rows.append(row)
            except Exception as e:
                if os.environ.get("ANION_FS_DEBUG") == "1":
                    print(f"[fs] D-Bus search failed, falling back: {e}")
                rows = logger.search_files_hybrid(q, k=k)
    except Exception:
        rows = []

    # normalize + enforce allowed roots + semantic metadata + name boost
    out: List[Dict[str, Any]] = []
    seen = set()
    for r in rows or []:
        p = (r.get("path") or "").strip()
        if not p:
            continue
        rp = os.path.realpath(os.path.expanduser(p))
        if rp in seen:
            continue
        if not is_allowed_path(rp):
            continue
        seen.add(rp)

        d = dict(r)
        d["path"] = rp

        meta = _infer_role_language(rp)

        # Optional v1.1: content sniff for unknown/ext-less files
        if meta.get("language") == "unknown" and meta.get("role") == "other":
            try:
                st = os.stat(rp)
                if st.st_size <= SNIFF_MAX_FILE_BYTES:
                    with open(rp, "rb") as f:
                        head = f.read(SNIFF_MAX_BYTES)
                    # decode safely
                    preview = head.decode("utf-8", errors="replace")
                    meta = _infer_role_language_from_content(rp, preview)
            except Exception:
                pass

        d["role"] = meta["role"]
        d["language"] = meta["language"]

        # boosted score (so exact filename wins)
        base_score = float(d.get("score", d.get("kw", 0.0)) or 0.0)
        boost = _name_boost(q, rp)
        d["score_base"] = base_score
        d["score_boost"] = boost
        d["score"] = base_score + boost

        out.append(d)

    # sort by boosted score
    out.sort(key=lambda x: float(x.get("score", 0.0) or 0.0), reverse=True)
    out = out[:k]

    # --- Fallback: scoped find when index is empty ---
    if not out:
        root = os.path.realpath(os.path.expanduser("~/anion"))

        if os.path.isdir(root):
            pattern = f"*{q}*"
            cmd = ["find", root, "-type", "f", "-iname", pattern]
            t0 = time.time()
            try:
                proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=6)
                paths = [ln.strip() for ln in proc.stdout.splitlines() if ln.strip()]
            except Exception:
                paths = []

            for p in paths[:k]:
                rp = os.path.realpath(p)
                if not is_allowed_path(rp):
                    continue
                meta = _infer_role_language(rp)
                out.append({
                    "path": rp,
                    "score": 0.25 + _name_boost(q, rp),  # still boost exact filename
                    "mtime": None,
                    "size": None,
                    "preview": "",
                    "why": "fallback_find_scoped",
                    "role": meta["role"],
                    "language": meta["language"],
                })

            try:
                logger.log_event("system", "files_search_fallback", {
                    "subsystem": "files",
                    "query": q,
                    "root": root,
                    "count": len(out),
                    "duration": time.time() - t0,
                })
            except Exception:
                pass

    return {"ok": True, "data": {"rows": out, "results": out, "query": q, "mode": m}}

def allowed_roots() -> List[str]:
    """
    Allowed roots for reading files.

    Priority:
    1) ANION_FS_ROOTS (colon-separated) if set
    2) Home directory + XDG user directories
    """
    roots: List[str] = []

    # 1) Explicit override via env var
    env = (os.environ.get("ANION_FS_ROOTS") or "").strip()
    if env:
        for part in env.split(":"):
            p = part.strip()
            if p:
                roots.append(os.path.realpath(os.path.expanduser(p)))
    else:
        # 2) Default: HOME + XDG user dirs
        home = os.path.realpath(os.path.expanduser("~"))
        roots.append(home)

        xdg_file = os.path.join(home, ".config", "user-dirs.dirs")
        if os.path.isfile(xdg_file):
            try:
                with open(xdg_file, "r", encoding="utf-8") as f:
                    for line in f:
                        line = line.strip()
                        if not line or line.startswith("#"):
                            continue
                        if "=" not in line:
                            continue
                        _, val = line.split("=", 1)
                        val = val.strip().strip('"')
                        val = val.replace("$HOME", home)
                        if val:
                            roots.append(os.path.realpath(val))
            except Exception:
                pass

    # De-duplicate and normalize
    out: List[str] = []
    seen = set()
    for r in roots:
        if r not in seen and os.path.isdir(r):
            seen.add(r)
            out.append(r)

    return out


def _normalize_files_mode(mode: str) -> str:
    m = (mode or "files_hybrid").strip().lower()

    # accept legacy/user-friendly aliases
    if m in ("hybrid", "content", "semantic"):
        return "files_hybrid"
    if m in ("name", "path", "filename"):
        return "files_keyword"

    # accept explicit CT modes
    if m in ("files_keyword", "files_hybrid"):
        return m

    # default safe
    return "files_hybrid"

def is_allowed_path(path: str) -> bool:
    rp = os.path.realpath(os.path.expanduser(path))
    for root in allowed_roots():
        if rp == root or rp.startswith(root + os.sep):
            return True
    return False


def open_snippet(path: str, start_line: int = 1, n_lines: int = 120) -> Dict[str, Any]:
    """
    Safe, bounded snippet open.
    Returns: {"ok": bool, "data": {...}} or {"ok": False, "error": "..."}
    """
    try:
        start_line = int(start_line or 1)
    except Exception:
        start_line = 1
    try:
        n_lines = int(n_lines or 120)
    except Exception:
        n_lines = 120

    start_line = max(1, start_line)
    n_lines = max(1, min(n_lines, MAX_OPEN_LINES))

    rp = os.path.realpath(os.path.expanduser(path or ""))
    if not rp:
        return {"ok": False, "error": "missing path"}
    if not is_allowed_path(rp):
        return {"ok": False, "error": "PATH_DENIED"}
    if not os.path.exists(rp):
        return {"ok": False, "error": "NOT_FOUND"}
    if os.path.isdir(rp):
        return {"ok": False, "error": "IS_DIR"}

    # bounded bytes + binary-ish detection
    with open(rp, "rb") as bf:
        head = bf.read(min(4096, MAX_OPEN_BYTES))
        if b"\x00" in head:
            return {"ok": False, "error": "BINARY"}
        rest = bf.read(MAX_OPEN_BYTES - len(head) + 1)
        data = head + rest

    truncated_bytes = len(data) > MAX_OPEN_BYTES
    if truncated_bytes:
        data = data[:MAX_OPEN_BYTES]

    text = data.decode("utf-8", errors="replace")
    all_lines = text.splitlines()

    s = start_line - 1
    e = min(len(all_lines), s + n_lines)
    snippet_lines = all_lines[s:e] if s < len(all_lines) else []

    return {
        "ok": True,
        "data": {
            "path": rp,
            "start_line": start_line,
            "end_line": start_line + max(0, len(snippet_lines) - 1),
            "n_lines": n_lines,
            "total_lines_read": len(snippet_lines),
            "truncated_bytes": bool(truncated_bytes),
            "text": "\n".join(snippet_lines),
        },
    }

# ---------------------------------------------------------------------------
# Phase 4: AI File System Layer (Snapshots & Semantic Diffing)
# ---------------------------------------------------------------------------

import shutil
import datetime

SNAPSHOT_DIR = os.path.expanduser("~/.anion/snapshots")

def create_snapshot(path: str) -> Dict[str, Any]:
    """
    Safely copy a file to the snapshots directory.
    Returns: {"ok": True, "data": {"snapshot_path": "..."}}
    """
    rp = os.path.realpath(os.path.expanduser(path or ""))
    if not is_allowed_path(rp):
        return {"ok": False, "error": "PATH_DENIED"}
    if not os.path.isfile(rp):
        return {"ok": False, "error": "NOT_FOUND_OR_NOT_FILE"}

    os.makedirs(SNAPSHOT_DIR, exist_ok=True)
    basename = os.path.basename(rp)
    timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    snap_name = f"{basename}_{timestamp}.bak"
    snap_path = os.path.join(SNAPSHOT_DIR, snap_name)

    try:
        shutil.copy2(rp, snap_path)
        return {"ok": True, "data": {"snapshot_path": snap_path, "original_path": rp}}
    except Exception as e:
        return {"ok": False, "error": f"Failed to create snapshot: {e}"}

import urllib.request
import json
import difflib

def semantic_diff(old_path: str, new_path: str, model: str = "llama3.2:3b") -> Dict[str, Any]:
    """
    Create a unified diff between two files, then optionally summarize it using Ollama.
    Returns the raw diff and the AI summary.
    """
    op = os.path.realpath(os.path.expanduser(old_path))
    np = os.path.realpath(os.path.expanduser(new_path))

    # Allow old_path to be in the snapshot dir even if not strictly an allowed root
    if not is_allowed_path(op) and not op.startswith(SNAPSHOT_DIR):
         return {"ok": False, "error": f"Old path denied: {op}"}
    if not is_allowed_path(np):
         return {"ok": False, "error": f"New path denied: {np}"}

    try:
        with open(op, "r", encoding="utf-8", errors="replace") as f1:
            old_lines = f1.readlines()
        with open(np, "r", encoding="utf-8", errors="replace") as f2:
            new_lines = f2.readlines()
    except Exception as e:
        return {"ok": False, "error": f"Failed to read files: {e}"}

    diff_gen = difflib.unified_diff(
        old_lines, new_lines,
        fromfile=os.path.basename(op),
        tofile=os.path.basename(np),
        n=3
    )
    diff_text = "".join(diff_gen)

    if not diff_text.strip():
        return {"ok": True, "data": {"diff": "", "summary": "No changes detected."}}

    # If diff is massive, truncate it before sending to LLM
    prompt_diff = diff_text
    if len(prompt_diff) > 4000:
        prompt_diff = prompt_diff[:4000] + "\n... [diff truncated] ..."

    system_prompt = "You are an expert coder. Summarize these code changes concisely in 1-2 sentences. Focus on intent."
    user_prompt = f"Changes:\n```diff\n{prompt_diff}\n```\nSummarize the purpose of this change."

    summary = "Diff generated (Ollama unavailable)."
    # Phase 4: Route through centralized OllamaGateway
    try:
        from anion_ollama import get_gateway
        gateway = get_gateway()
        result = gateway.generate(
            prompt=user_prompt,
            model=model,
            system_prompt=system_prompt,
            options={"temperature": 0.1, "num_predict": 100},
            timeout=10,
            use_cache=True,
        )
        if result.ok and not result.fallback_used and result.output:
            summary = result.output.strip()
    except Exception:
        pass  # fallback to basic string

    return {"ok": True, "data": {"diff": diff_text[:10000], "summary": summary}}
