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

import os
from typing import Any, Dict, List


MAX_OPEN_BYTES = 500_000
MAX_OPEN_LINES = 400


def allowed_roots() -> List[str]:
    """
    Allowed roots for reading files.
    Override with ANION_FS_ROOTS (colon-separated). Default: HOME.
    """
    env = (os.environ.get("ANION_FS_ROOTS") or "").strip()
    roots: List[str] = []
    if env:
        for part in env.split(":"):
            p = part.strip()
            if p:
                roots.append(os.path.realpath(os.path.expanduser(p)))
    if not roots:
        roots = [os.path.realpath(os.path.expanduser("~"))]

    out: List[str] = []
    seen = set()
    for r in roots:
        if r not in seen:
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


def files_search(logger: Any, query: str, k: int = 12, mode: str = "hybrid") -> Dict[str, Any]:
    """
    Search files using existing CT file indexing (file_vecs).
    logger: your CT EventLogger instance.
    mode: 'keyword' | 'hybrid'
    Returns: {"ok": True, "data": {"rows": [...]}}
    """
    mode = _normalize_files_mode(mode)
    q = (query or "").strip()
    k = max(1, min(int(k or 12), 50))
    mode = (mode or "hybrid").strip().lower()
    if mode not in ("keyword", "hybrid"):
        mode = "hybrid"

    if mode == "hybrid":
        rows = logger.search_files_hybrid(q, k=k)
    else:
        rows = logger.search_files_keyword(q, k=k)

    out_rows: List[Dict[str, Any]] = []
    for r in (rows or []):
        d = dict(r) if isinstance(r, dict) else {"path": str(r)}
        p = (d.get("path") or "").strip()
        if not p:
            continue
        rp = os.path.realpath(os.path.expanduser(p))
        if not is_allowed_path(rp):
            continue

        out_rows.append({
            "path": rp,
            "score": float(d.get("score", d.get("kw", 0.0)) or 0.0),
            "mtime": d.get("mtime"),
            "size": d.get("size"),
            "preview": (d.get("preview") or d.get("text") or "")[:240].replace("\n", " "),
        })

    return {"ok": True, "data": {"results": out_rows}}
