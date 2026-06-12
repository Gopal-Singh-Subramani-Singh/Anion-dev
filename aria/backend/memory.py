"""ARIA local memory.

SQLite-backed storage with FTS5 over memories. Notes are also mirrored to
``vault/notes/`` as Markdown so the user has a plain-text copy.

This module is deliberately written with synchronous sqlite3. SQLite calls are
short and non-blocking enough for ARIA's load. Server.py wraps long calls in
``asyncio.to_thread`` if needed.
"""
from __future__ import annotations

import datetime as _dt
import re
import sqlite3
import threading
from collections.abc import Iterable
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from .config import Settings, get_settings

# ── module state ─────────────────────────────────────────────────────────────

_LOCK = threading.RLock()
_CONN: sqlite3.Connection | None = None
_DB_PATH: Path | None = None
_VAULT_NOTES_DIR: Path | None = None


SCHEMA: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS memories (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      content TEXT NOT NULL,
      importance INTEGER DEFAULT 5,
      source TEXT,
      created_at TEXT NOT NULL,
      updated_at TEXT NOT NULL
    );
    """,
    """
    CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts
    USING fts5(content, content='memories', content_rowid='id');
    """,
    """
    CREATE TRIGGER IF NOT EXISTS memories_ai
    AFTER INSERT ON memories BEGIN
      INSERT INTO memories_fts(rowid, content) VALUES (new.id, new.content);
    END;
    """,
    """
    CREATE TRIGGER IF NOT EXISTS memories_ad
    AFTER DELETE ON memories BEGIN
      INSERT INTO memories_fts(memories_fts, rowid, content)
      VALUES ('delete', old.id, old.content);
    END;
    """,
    """
    CREATE TRIGGER IF NOT EXISTS memories_au
    AFTER UPDATE ON memories BEGIN
      INSERT INTO memories_fts(memories_fts, rowid, content)
      VALUES ('delete', old.id, old.content);
      INSERT INTO memories_fts(rowid, content) VALUES (new.id, new.content);
    END;
    """,
    """
    CREATE TABLE IF NOT EXISTS conversation_turns (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      conversation_id TEXT NOT NULL,
      role TEXT NOT NULL,
      content TEXT NOT NULL,
      created_at TEXT NOT NULL
    );
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_turns_conv
      ON conversation_turns(conversation_id, id DESC);
    """,
    """
    CREATE TABLE IF NOT EXISTS tasks (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      title TEXT NOT NULL,
      priority TEXT,
      due_date TEXT,
      status TEXT DEFAULT 'active',
      created_at TEXT NOT NULL,
      completed_at TEXT
    );
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_tasks_status
      ON tasks(status, due_date);
    """,
    """
    CREATE TABLE IF NOT EXISTS notes (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      title TEXT NOT NULL,
      body TEXT NOT NULL,
      created_at TEXT NOT NULL,
      updated_at TEXT NOT NULL
    );
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_notes_title
      ON notes(title);
    """,
    """
    CREATE TABLE IF NOT EXISTS action_log (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      action_name TEXT NOT NULL,
      raw_args TEXT,
      status TEXT,
      result TEXT,
      created_at TEXT NOT NULL
    );
    """,
)


# ── helpers ──────────────────────────────────────────────────────────────────


def _now() -> str:
    return _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")


def _slugify(text: str, max_len: int = 64) -> str:
    text = (text or "note").strip().lower()
    text = re.sub(r"[^a-z0-9\-_\s]+", "", text)
    text = re.sub(r"[\s_]+", "-", text).strip("-")
    if not text:
        text = "note"
    return text[:max_len]


def _row_to_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    return dict(row) if row is not None else None


def _rows_to_list(rows: Iterable[sqlite3.Row]) -> list[dict[str, Any]]:
    return [dict(r) for r in rows]


@contextmanager
def _cursor():
    """Yield a cursor with a row factory and serialize writes via a lock."""
    if _CONN is None:
        raise RuntimeError("memory.init_db() has not been called yet.")
    with _LOCK:
        cur = _CONN.cursor()
        try:
            yield cur
            _CONN.commit()
        except Exception:
            _CONN.rollback()
            raise
        finally:
            cur.close()


# ── init ─────────────────────────────────────────────────────────────────────


def init_db(settings: Settings | None = None) -> Path:
    """Create the database, schema, and vault directories. Idempotent."""
    global _CONN, _DB_PATH, _VAULT_NOTES_DIR

    settings = settings or get_settings()
    db_path = settings.database_abs()
    db_path.parent.mkdir(parents=True, exist_ok=True)

    vault_root = settings.vault_abs()
    vault_root.mkdir(parents=True, exist_ok=True)
    for sub in ("briefings", "coaching", "learnings", "notes", "reflections"):
        (vault_root / sub).mkdir(parents=True, exist_ok=True)

    with _LOCK:
        if _CONN is not None:
            try:
                _CONN.close()
            except Exception:
                pass

        conn = sqlite3.connect(str(db_path), check_same_thread=False, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        conn.execute("BEGIN;")
        try:
            for stmt in SCHEMA:
                conn.execute(stmt)
            conn.execute("COMMIT;")
        except Exception:
            conn.execute("ROLLBACK;")
            raise

        _CONN = conn
        _DB_PATH = db_path
        _VAULT_NOTES_DIR = vault_root / "notes"

    return db_path


def close_db() -> None:
    global _CONN
    with _LOCK:
        if _CONN is not None:
            try:
                _CONN.close()
            finally:
                _CONN = None


# ── memories ─────────────────────────────────────────────────────────────────


def add_memory(content: str, importance: int = 5, source: str = "user") -> dict[str, Any]:
    content = (content or "").strip()
    if not content:
        raise ValueError("memory content must not be empty")
    importance = max(1, min(10, int(importance)))
    now = _now()
    with _cursor() as cur:
        cur.execute(
            "INSERT INTO memories(content, importance, source, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?)",
            (content, importance, source, now, now),
        )
        mid = cur.lastrowid
        cur.execute("SELECT * FROM memories WHERE id = ?", (mid,))
        return _row_to_dict(cur.fetchone()) or {}


def search_memory(query: str, limit: int = 10) -> list[dict[str, Any]]:
    query = (query or "").strip()
    if not query:
        return []
    safe = _fts_query(query)
    with _cursor() as cur:
        cur.execute(
            """
            SELECT m.*
            FROM memories_fts f
            JOIN memories m ON m.id = f.rowid
            WHERE f.memories_fts MATCH ?
            ORDER BY m.importance DESC, m.id DESC
            LIMIT ?
            """,
            (safe, max(1, int(limit))),
        )
        rows = _rows_to_list(cur.fetchall())
    if rows:
        return rows
    # Fallback to LIKE if FTS yields nothing (e.g. very short query).
    like = f"%{query}%"
    with _cursor() as cur:
        cur.execute(
            "SELECT * FROM memories WHERE content LIKE ? "
            "ORDER BY importance DESC, id DESC LIMIT ?",
            (like, max(1, int(limit))),
        )
        return _rows_to_list(cur.fetchall())


def _fts_query(text: str) -> str:
    """Build a forgiving FTS5 query string from arbitrary user text."""
    tokens = re.findall(r"[A-Za-z0-9]+", text)
    if not tokens:
        return '""'
    quoted = [f'"{t}"' for t in tokens if len(t) > 1]
    if not quoted:
        return '""'
    return " OR ".join(quoted)


def top_memory_digest(limit: int = 12) -> list[dict[str, Any]]:
    """Return the most-important recent memories for prompt building."""
    with _cursor() as cur:
        cur.execute(
            "SELECT * FROM memories ORDER BY importance DESC, id DESC LIMIT ?",
            (max(1, int(limit)),),
        )
        return _rows_to_list(cur.fetchall())


# ── conversation turns ──────────────────────────────────────────────────────


def save_turn(conversation_id: str, role: str, content: str) -> dict[str, Any]:
    if role not in ("user", "assistant", "system"):
        raise ValueError(f"invalid role: {role!r}")
    content = (content or "").strip()
    if not content:
        return {}
    now = _now()
    with _cursor() as cur:
        cur.execute(
            "INSERT INTO conversation_turns(conversation_id, role, content, created_at)"
            " VALUES (?, ?, ?, ?)",
            (conversation_id or "default", role, content, now),
        )
        tid = cur.lastrowid
        cur.execute("SELECT * FROM conversation_turns WHERE id = ?", (tid,))
        return _row_to_dict(cur.fetchone()) or {}


def recent_conversation(conversation_id: str, limit: int = 12) -> list[dict[str, Any]]:
    with _cursor() as cur:
        cur.execute(
            "SELECT * FROM conversation_turns WHERE conversation_id = ?"
            " ORDER BY id DESC LIMIT ?",
            (conversation_id or "default", max(1, int(limit))),
        )
        rows = _rows_to_list(cur.fetchall())
    rows.reverse()
    return rows


# ── tasks ───────────────────────────────────────────────────────────────────


def add_task(title: str, priority: str | None = None,
             due_date: str | None = None) -> dict[str, Any]:
    title = (title or "").strip()
    if not title:
        raise ValueError("task title must not be empty")
    pri = (priority or "").strip().lower() or None
    if pri and pri not in {"low", "medium", "high", "urgent"}:
        pri = None
    now = _now()
    with _cursor() as cur:
        cur.execute(
            "INSERT INTO tasks(title, priority, due_date, status, created_at)"
            " VALUES (?, ?, ?, 'active', ?)",
            (title, pri, (due_date or "").strip() or None, now),
        )
        tid = cur.lastrowid
        cur.execute("SELECT * FROM tasks WHERE id = ?", (tid,))
        return _row_to_dict(cur.fetchone()) or {}


def complete_task(task_id_or_title: str | int) -> dict[str, Any] | None:
    now = _now()
    with _cursor() as cur:
        row: sqlite3.Row | None = None
        try:
            tid = int(task_id_or_title)
            cur.execute("SELECT * FROM tasks WHERE id = ?", (tid,))
            row = cur.fetchone()
        except (TypeError, ValueError):
            cur.execute(
                "SELECT * FROM tasks WHERE status = 'active' AND lower(title) = lower(?)"
                " ORDER BY id DESC LIMIT 1",
                (str(task_id_or_title),),
            )
            row = cur.fetchone()
            if row is None:
                cur.execute(
                    "SELECT * FROM tasks WHERE status = 'active' AND lower(title) LIKE lower(?)"
                    " ORDER BY id DESC LIMIT 1",
                    (f"%{task_id_or_title}%",),
                )
                row = cur.fetchone()
        if row is None:
            return None
        cur.execute(
            "UPDATE tasks SET status = 'done', completed_at = ? WHERE id = ?",
            (now, row["id"]),
        )
        cur.execute("SELECT * FROM tasks WHERE id = ?", (row["id"],))
        return _row_to_dict(cur.fetchone())


def list_tasks(filter: str | None = None) -> list[dict[str, Any]]:
    f = (filter or "active").strip().lower() or "active"
    with _cursor() as cur:
        if f == "all":
            cur.execute(
                "SELECT * FROM tasks ORDER BY"
                " CASE status WHEN 'active' THEN 0 ELSE 1 END, id DESC"
            )
        elif f in ("active", "open", "pending"):
            cur.execute(
                "SELECT * FROM tasks WHERE status = 'active' ORDER BY id DESC"
            )
        elif f in ("done", "completed", "closed"):
            cur.execute(
                "SELECT * FROM tasks WHERE status = 'done' ORDER BY id DESC"
            )
        elif f == "today":
            today = _dt.date.today().isoformat()
            cur.execute(
                "SELECT * FROM tasks WHERE status = 'active' AND"
                " (due_date IS NULL OR due_date = ?) ORDER BY id DESC",
                (today,),
            )
        else:
            like = f"%{f}%"
            cur.execute(
                "SELECT * FROM tasks WHERE lower(title) LIKE lower(?)"
                " ORDER BY status, id DESC",
                (like,),
            )
        return _rows_to_list(cur.fetchall())


# ── notes (with vault mirroring) ────────────────────────────────────────────


def create_note(title: str, body: str) -> dict[str, Any]:
    title = (title or "").strip() or "Untitled"
    body = body or ""
    now = _now()
    with _cursor() as cur:
        cur.execute(
            "INSERT INTO notes(title, body, created_at, updated_at) VALUES (?, ?, ?, ?)",
            (title, body, now, now),
        )
        nid = cur.lastrowid
        cur.execute("SELECT * FROM notes WHERE id = ?", (nid,))
        row = _row_to_dict(cur.fetchone()) or {}
    _mirror_note_to_vault(row)
    return row


def read_note(query: str) -> dict[str, Any] | None:
    q = (query or "").strip()
    if not q:
        return None
    with _cursor() as cur:
        # exact title match first
        cur.execute(
            "SELECT * FROM notes WHERE lower(title) = lower(?) ORDER BY id DESC LIMIT 1",
            (q,),
        )
        row = cur.fetchone()
        if row is not None:
            return _row_to_dict(row)
        # try by integer id
        try:
            nid = int(q)
            cur.execute("SELECT * FROM notes WHERE id = ?", (nid,))
            row = cur.fetchone()
            if row is not None:
                return _row_to_dict(row)
        except ValueError:
            pass
        # fall back to LIKE on title and body
        like = f"%{q}%"
        cur.execute(
            "SELECT * FROM notes WHERE lower(title) LIKE lower(?) OR lower(body) LIKE lower(?)"
            " ORDER BY id DESC LIMIT 1",
            (like, like),
        )
        row = cur.fetchone()
        return _row_to_dict(row)


def list_notes(limit: int = 50) -> list[dict[str, Any]]:
    with _cursor() as cur:
        cur.execute(
            "SELECT id, title, created_at, updated_at FROM notes"
            " ORDER BY id DESC LIMIT ?",
            (max(1, int(limit)),),
        )
        return _rows_to_list(cur.fetchall())


def delete_note(title: str) -> dict[str, Any] | None:
    q = (title or "").strip()
    if not q:
        return None
    with _cursor() as cur:
        cur.execute(
            "SELECT * FROM notes WHERE lower(title) = lower(?) ORDER BY id DESC LIMIT 1",
            (q,),
        )
        row = cur.fetchone()
        if row is None:
            try:
                nid = int(q)
                cur.execute("SELECT * FROM notes WHERE id = ?", (nid,))
                row = cur.fetchone()
            except ValueError:
                pass
        if row is None:
            like = f"%{q}%"
            cur.execute(
                "SELECT * FROM notes WHERE lower(title) LIKE lower(?) ORDER BY id DESC LIMIT 1",
                (like,),
            )
            row = cur.fetchone()
        if row is None:
            return None
        nid = row["id"]
        cur.execute("DELETE FROM notes WHERE id = ?", (nid,))
        deleted = _row_to_dict(row)
    if deleted:
        _delete_note_in_vault(deleted)
    return deleted


def _vault_path_for(row: dict[str, Any]) -> Path | None:
    if _VAULT_NOTES_DIR is None:
        return None
    slug = _slugify(row.get("title") or f"note-{row.get('id')}")
    return _VAULT_NOTES_DIR / f"{int(row.get('id') or 0):04d}-{slug}.md"


def _mirror_note_to_vault(row: dict[str, Any]) -> None:
    path = _vault_path_for(row)
    if path is None:
        return
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        title = row.get("title") or "Untitled"
        body = row.get("body") or ""
        created = row.get("created_at") or ""
        updated = row.get("updated_at") or ""
        content = (
            f"---\n"
            f"id: {row.get('id')}\n"
            f"title: \"{title.replace(chr(34), '')}\"\n"
            f"created_at: {created}\n"
            f"updated_at: {updated}\n"
            f"---\n\n"
            f"# {title}\n\n"
            f"{body}\n"
        )
        path.write_text(content, encoding="utf-8")
    except Exception:
        # Mirror failure must never break the DB write.
        pass


def _delete_note_in_vault(row: dict[str, Any]) -> None:
    path = _vault_path_for(row)
    if path is None:
        return
    try:
        if path.exists():
            path.unlink()
    except Exception:
        pass


# ── action log ──────────────────────────────────────────────────────────────


def log_action(action_name: str, raw_args: str | None = None,
               status: str = "ok", result: str | None = None) -> dict[str, Any]:
    now = _now()
    with _cursor() as cur:
        cur.execute(
            "INSERT INTO action_log(action_name, raw_args, status, result, created_at)"
            " VALUES (?, ?, ?, ?, ?)",
            (action_name, raw_args or "", status, (result or "")[:8000], now),
        )
        lid = cur.lastrowid
        cur.execute("SELECT * FROM action_log WHERE id = ?", (lid,))
        return _row_to_dict(cur.fetchone()) or {}


def recent_actions(limit: int = 50) -> list[dict[str, Any]]:
    with _cursor() as cur:
        cur.execute(
            "SELECT * FROM action_log ORDER BY id DESC LIMIT ?",
            (max(1, int(limit)),),
        )
        return _rows_to_list(cur.fetchall())
