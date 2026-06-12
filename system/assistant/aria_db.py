#!/usr/bin/env python3
"""
assistant/aria_db.py — Phase ARIA-ACTION: Shared SQLite store

A single file owns all ARIA action persistence so reminders, timers, todos,
and action history live in one place. Honors ``ANION_HOME`` for test isolation
so tests can point at a tmp dir.

Schema is created lazily on first connection.
"""

from __future__ import annotations

import os
import sqlite3
import threading
import time
from typing import Any

# ── Paths ──────────────────────────────────────────────────────────────


def anion_home() -> str:
    """Return the directory where ARIA state lives (~/.anion by default)."""
    home = os.environ.get("ANION_HOME") or os.path.expanduser("~/.anion")
    os.makedirs(home, exist_ok=True)
    return home


def aria_db_path() -> str:
    return os.path.join(anion_home(), "aria.db")


# ── Connection ─────────────────────────────────────────────────────────


_lock = threading.RLock()
_local = threading.local()


def _new_connection() -> sqlite3.Connection:
    conn = sqlite3.connect(aria_db_path(), timeout=30.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    _ensure_schema(conn)
    return conn


def get_conn() -> sqlite3.Connection:
    """Thread-local connection. Created on first use."""
    conn: sqlite3.Connection | None = getattr(_local, "conn", None)
    if conn is None:
        conn = _new_connection()
        _local.conn = conn
    return conn


def reset_connection() -> None:
    """Close the thread-local connection (used by tests when ANION_HOME changes)."""
    conn: sqlite3.Connection | None = getattr(_local, "conn", None)
    if conn is not None:
        try:
            conn.close()
        except Exception:
            pass
        _local.conn = None


# ── Schema ─────────────────────────────────────────────────────────────


SCHEMA_STATEMENTS: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS reminders (
        id TEXT PRIMARY KEY,
        text TEXT NOT NULL,
        due_at TEXT NOT NULL,
        created_at TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'pending',
        source TEXT NOT NULL DEFAULT 'aria'
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_reminders_due_at ON reminders(due_at)
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_reminders_status ON reminders(status)
    """,
    """
    CREATE TABLE IF NOT EXISTS timers (
        id TEXT PRIMARY KEY,
        label TEXT NOT NULL,
        duration_seconds INTEGER NOT NULL,
        started_at TEXT NOT NULL,
        ends_at TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'running',
        source TEXT NOT NULL DEFAULT 'aria'
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_timers_ends_at ON timers(ends_at)
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_timers_status ON timers(status)
    """,
    """
    CREATE TABLE IF NOT EXISTS todos (
        id TEXT PRIMARY KEY,
        text TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'open',
        created_at TEXT NOT NULL,
        completed_at TEXT,
        linked_thread TEXT,
        linked_goal TEXT,
        linked_workspace TEXT,
        source TEXT NOT NULL DEFAULT 'aria'
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_todos_status ON todos(status)
    """,
    """
    CREATE TABLE IF NOT EXISTS action_history (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        action_type TEXT NOT NULL,
        risk TEXT NOT NULL,
        ok INTEGER NOT NULL,
        message TEXT,
        metadata_json TEXT,
        created_at TEXT NOT NULL
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_action_history_created
        ON action_history(created_at)
    """,
    """
    CREATE TABLE IF NOT EXISTS memories (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        content TEXT NOT NULL,
        created_at TEXT NOT NULL,
        source TEXT NOT NULL DEFAULT 'aria'
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS notes (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        title TEXT NOT NULL,
        body TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL
    )
    """,
)


def _ensure_schema(conn: sqlite3.Connection) -> None:
    with _lock:
        cur = conn.cursor()
        for stmt in SCHEMA_STATEMENTS:
            cur.execute(stmt)
        conn.commit()


# ── Action history helper ─────────────────────────────────────────────


def log_action(
    action_type: str,
    risk: str,
    ok: bool,
    message: str = "",
    metadata: dict[str, Any] | None = None,
) -> None:
    import json

    payload = json.dumps(metadata or {}, default=str)
    with _lock:
        conn = get_conn()
        conn.execute(
            "INSERT INTO action_history "
            "(action_type, risk, ok, message, metadata_json, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (action_type, risk, 1 if ok else 0, message, payload, _utc_now()),
        )
        conn.commit()


def list_action_history(limit: int = 50) -> list[dict[str, Any]]:
    with _lock:
        conn = get_conn()
        rows = conn.execute(
            "SELECT * FROM action_history ORDER BY id DESC LIMIT ?",
            (max(1, min(limit, 500)),),
        ).fetchall()
        return [dict(r) for r in rows]


# ── Memory + notes helpers ─────────────────────────────────────────────


def add_memory(content: str, source: str = "aria") -> dict[str, Any]:
    with _lock:
        conn = get_conn()
        cur = conn.execute(
            "INSERT INTO memories (content, created_at, source) VALUES (?, ?, ?)",
            (content, _utc_now(), source),
        )
        conn.commit()
        return {"id": cur.lastrowid, "content": content}


_MEM_STOP = {
    "what", "do", "you", "your", "know", "about", "remember", "recall", "the",
    "my", "a", "an", "is", "are", "of", "i", "me", "tell", "did", "say", "said",
    "told", "on", "in", "at", "to", "for", "where", "when", "how", "that", "this",
    "it", "we", "our", "have", "had", "was", "were", "anything", "stored",
}


def _mem_terms(query: str) -> list[str]:
    """Significant search terms from a recall query, with light stemming so
    'parking' also matches a fact about 'park'."""
    import re as _re
    terms: set = set()
    for t in _re.findall(r"[a-z0-9]+", query.lower()):
        if len(t) < 3 or t in _MEM_STOP:
            continue
        terms.add(t)
        for suf in ("ing", "ed", "es", "ly", "s"):
            if t.endswith(suf) and len(t) - len(suf) >= 3:
                terms.add(t[: -len(suf)])
                break
    return sorted(terms)


def search_memory(query: str, limit: int = 5) -> list[dict[str, Any]]:
    with _lock:
        conn = get_conn()
        q = (query or "").strip()
        if q:
            terms = _mem_terms(q)
            lim = max(1, min(limit, 50))
            if terms:
                where = " OR ".join(["content LIKE ?"] * len(terms))
                params = [f"%{t}%" for t in terms] + [lim]
                rows = conn.execute(
                    f"SELECT * FROM memories WHERE {where} ORDER BY id DESC LIMIT ?",
                    params,
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM memories WHERE content LIKE ? ORDER BY id DESC LIMIT ?",
                    (f"%{q}%", lim),
                ).fetchall()
            return [dict(r) for r in rows]
        rows = conn.execute(
            "SELECT * FROM memories ORDER BY id DESC LIMIT ?",
            (max(1, min(limit, 50)),),
        ).fetchall()
        return [dict(r) for r in rows]


def add_note(title: str, body: str = "") -> dict[str, Any]:
    with _lock:
        conn = get_conn()
        cur = conn.execute(
            "INSERT INTO notes (title, body, created_at) VALUES (?, ?, ?)",
            (title, body, _utc_now()),
        )
        conn.commit()
        return {"id": cur.lastrowid, "title": title, "body": body}


def list_notes(limit: int = 20) -> list[dict[str, Any]]:
    with _lock:
        conn = get_conn()
        rows = conn.execute(
            "SELECT * FROM notes ORDER BY id DESC LIMIT ?",
            (max(1, min(limit, 100)),),
        ).fetchall()
        return [dict(r) for r in rows]


def find_note(query: str) -> dict[str, Any] | None:
    with _lock:
        conn = get_conn()
        row = conn.execute(
            "SELECT * FROM notes WHERE title LIKE ? OR body LIKE ? "
            "ORDER BY id DESC LIMIT 1",
            (f"%{query}%", f"%{query}%"),
        ).fetchone()
        return dict(row) if row else None


# ── Utilities ─────────────────────────────────────────────────────────


def _utc_now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
