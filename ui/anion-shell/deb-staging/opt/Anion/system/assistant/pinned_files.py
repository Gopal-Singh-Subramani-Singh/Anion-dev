#!/usr/bin/env python3
"""
assistant/pinned_files.py — Phase VISIBILITY: Pinned files for chat

Pinned files participate in DecisionContext:
    - pin_file(path)           — add a file to the pinned set
    - unpin_file(path)         — remove a file
    - list_pinned_files()      — current set
    - clear_pinned_files()     — remove all
    - build_pinned_file_context(query, paths) — chunked, redaction-aware
                                                 snippet builder

Storage: JSON at ~/.anion/pinned_files.json (single user/device).
Large files: TF-IDF-style chunk ranking (top 3 chunks).
Privacy: never returns absolute paths in cloud prompts unless redaction
         layer is bypassed by caller; this module only assembles snippets.
"""

from __future__ import annotations

import json
import math
import os
import re
import threading
from collections.abc import Iterable

# ── Pin store ──────────────────────────────────────────────────────────

_PIN_PATH = os.path.expanduser("~/.anion/pinned_files.json")
_lock = threading.Lock()


def _ensure_dir() -> None:
    d = os.path.dirname(_PIN_PATH)
    if d and not os.path.exists(d):
        os.makedirs(d, exist_ok=True)


def _load_store() -> list[str]:
    try:
        with open(_PIN_PATH, encoding="utf-8") as f:
            data = json.load(f)
            if isinstance(data, list):
                return [str(p) for p in data if isinstance(p, str)]
    except FileNotFoundError:
        return []
    except Exception:
        return []
    return []


def _save_store(paths: list[str]) -> None:
    _ensure_dir()
    tmp = _PIN_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(paths, f, indent=2)
    os.replace(tmp, _PIN_PATH)


def pin_file(path: str) -> list[str]:
    """Pin a file. Idempotent. Returns the new pin set."""
    if not path or not isinstance(path, str):
        return list_pinned_files()
    norm = os.path.abspath(os.path.expanduser(path))
    with _lock:
        paths = _load_store()
        if norm not in paths:
            paths.append(norm)
            _save_store(paths)
        return list(paths)


def unpin_file(path: str) -> list[str]:
    """Unpin a file. Returns the new pin set."""
    if not path or not isinstance(path, str):
        return list_pinned_files()
    norm = os.path.abspath(os.path.expanduser(path))
    with _lock:
        paths = _load_store()
        out = [p for p in paths if p != norm]
        if out != paths:
            _save_store(out)
        return list(out)


def list_pinned_files() -> list[str]:
    """Return the list of currently pinned file paths."""
    with _lock:
        return _load_store()


def clear_pinned_files() -> None:
    """Remove all pins."""
    with _lock:
        _save_store([])


# ── Chunking + scoring ─────────────────────────────────────────────────

_WORD_RE = re.compile(r"\w+")


def get_words(text: str) -> list[str]:
    return _WORD_RE.findall(text.lower())


def compute_tfidf_scores(query: str, chunks: list[str]) -> list[float]:
    """Lightweight TF-IDF score per chunk against the query.

    Pure stdlib, no numpy. For empty queries every chunk gets equal score
    so the caller can fall back to first N chunks.
    """
    query_words = get_words(query)
    if not query_words:
        return [1.0] * len(chunks)

    n_docs = len(chunks)
    if n_docs == 0:
        return []

    # Document frequency per query word
    df = {qw: 0 for qw in set(query_words)}
    chunk_words_list: list[list[str]] = []
    for chunk in chunks:
        cw = get_words(chunk)
        chunk_words_list.append(cw)
        seen = set(cw)
        for qw in df:
            if qw in seen:
                df[qw] += 1

    scores: list[float] = []
    for cw in chunk_words_list:
        if not cw:
            scores.append(0.0)
            continue
        tf = {}
        for w in cw:
            tf[w] = tf.get(w, 0) + 1
        score = 0.0
        for qw in query_words:
            if df.get(qw, 0) == 0 or qw not in tf:
                continue
            tf_score = tf[qw] / len(cw)
            idf = math.log((1 + n_docs) / (1 + df[qw])) + 1.0
            score += tf_score * idf
        scores.append(score)
    return scores


def chunk_text(text: str, chunk_size: int = 4000, overlap: int = 500) -> list[str]:
    """Split text into chunks of `chunk_size` characters with `overlap`."""
    if len(text) <= chunk_size:
        return [text]
    if overlap < 0:
        overlap = 0
    if overlap >= chunk_size:
        overlap = max(chunk_size // 4, 0)

    chunks: list[str] = []
    start = 0
    n = len(text)
    while start < n:
        end = min(start + chunk_size, n)
        if end < n:
            last_newline = text.rfind("\n", start, end)
            if last_newline != -1 and last_newline > start + chunk_size // 2:
                end = last_newline + 1
        chunks.append(text[start:end])
        if end >= n:
            break
        start = max(end - overlap, start + 1)
    return chunks


def extract_file_context(path: str, query: str, top_k: int = 3) -> str:
    """Read a file safely and return either full content (small) or top
    relevant chunks (large)."""
    if not path or not os.path.exists(path) or not os.path.isfile(path):
        return f"[File not found or unreadable: {path}]"

    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            content = f.read()
    except Exception as e:
        return f"[Error reading {path}: {e}]"

    MAX_FILE_CHARS = 8000

    short = os.path.basename(path)

    if len(content) <= MAX_FILE_CHARS:
        return f"--- File: {short} ({path}) ---\n{content}\n--- End of {short} ---"

    chunks = chunk_text(content, chunk_size=3000, overlap=400)
    scores = compute_tfidf_scores(query, chunks)

    chunk_scores = list(enumerate(scores))
    chunk_scores.sort(key=lambda x: x[1], reverse=True)

    top_indices = sorted([idx for idx, _ in chunk_scores[: max(1, top_k)]])

    out = [f"--- File: {short} ({path}) — top {len(top_indices)} relevant chunks ---"]
    for i in top_indices:
        out.append(f"... chunk {i+1}/{len(chunks)} ...\n{chunks[i].strip()}")
    out.append(f"--- End of {short} ---")
    return "\n\n".join(out)


def build_pinned_file_context(user_query: str, paths: Iterable[str] | None = None) -> str:
    """Build a context string from a list of pinned files.

    If `paths` is None, uses the persisted pin store.
    """
    if paths is None:
        paths_list = list_pinned_files()
    else:
        paths_list = [str(p) for p in paths if p]

    if not paths_list:
        return ""

    contexts = []
    for p in paths_list:
        contexts.append(extract_file_context(p, user_query or ""))
    return "\n\n".join(contexts)
