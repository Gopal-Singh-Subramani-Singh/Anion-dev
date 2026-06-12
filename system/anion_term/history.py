"""anion_term.history — persisted file-search and command history.

Today the terminal keeps file-search results in two module-level
globals:

  LAST_FILE_RESULTS: list[dict]
  LAST_FILE_INDEX:   dict[int, dict]   # 1-based index → row

When the user re-launches the terminal those caches are gone, so
``open result 3`` can't follow up on yesterday's search and
``continue`` has no idea what was on screen. This module backs both
caches with SQLite at ``~/.anion/term_history.db`` so they survive
restarts.

Public surface:

  ``PersistedFileSearchHistory(db_path=None)``
    .record_search(query, results, *, session_id=None) -> int (search_id)
    .latest_results(*, session_id=None) -> list[dict]
    .get_path_by_index(idx, *, session_id=None) -> Optional[str]
    .recent_searches(limit=20) -> list[SearchRecord]
    .clear_session(session_id=None) -> int   # rows deleted

The terminal can keep its current call sites and just swap the
in-memory globals for an instance of this class. The sole public
methods exactly mirror the existing API surface, so the integration
commit is essentially:

    _file_history = PersistedFileSearchHistory()
    def _cache_files_search_results(results, k=50):
        _file_history.record_search("", results[:k])
    def _get_cached_result_path(idx):
        return _file_history.get_path_by_index(idx) or ""

No LLM, no tools, no policy. Just storage with a clean lifecycle.
"""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import threading
import time
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger("anion.term.history")


# Default DB path. The terminal already creates ~/.anion for other
# stores, so co-locating ours there keeps cleanup simple.
DEFAULT_DB_PATH = os.path.expanduser("~/.anion/term_history.db")


# Schema version stored as PRAGMA user_version. Bump when we change
# tables — the open path will run upgrades in order.
_SCHEMA_VERSION = 1


# ── Public dataclasses ────────────────────────────────────────────────


@dataclass(frozen=True)
class SearchRecord:
    """One row from the searches table.

    ``results`` is the parsed JSON payload (list[dict]) the terminal
    passed to ``record_search``.
    """

    search_id: int
    query: str
    session_id: str
    created_at: float
    results: list[dict[str, Any]]


# ── Implementation ────────────────────────────────────────────────────


class PersistedFileSearchHistory:
    """File-search history backed by SQLite.

    Thread-safe via a single connection guarded by an RLock. The DB
    is opened with WAL so concurrent readers (e.g. a sidebar that
    polls history while the user types) don't block writers.

    Each instance carries a ``current_session_id`` (a process-id +
    timestamp string) so multiple terminals running at once don't
    overwrite each other's "latest" view. ``clear_session()`` and
    ``latest_results()`` use that ID by default.
    """

    def __init__(
        self,
        db_path: str | None = None,
        *,
        session_id: str | None = None,
        max_rows_per_session: int = 200,
    ) -> None:
        self._path = os.path.expanduser(db_path or DEFAULT_DB_PATH)
        self._lock = threading.RLock()
        self._max_rows = max(1, int(max_rows_per_session))
        self._session = (
            session_id
            or f"{os.getpid()}-{int(time.time() * 1000)}"
        )
        self._ensure_db()

    @property
    def session_id(self) -> str:
        return self._session

    @property
    def db_path(self) -> str:
        return self._path

    # ── Schema management ──

    def _ensure_db(self) -> None:
        """Create the DB and tables if missing; run any migrations."""
        os.makedirs(os.path.dirname(self._path) or ".", exist_ok=True)
        with self._lock, self._connect() as conn:
            cur = conn.cursor()
            # Set WAL on first open so concurrent reads don't lock writes.
            try:
                cur.execute("PRAGMA journal_mode=WAL;")
            except sqlite3.Error:
                pass

            current_version = cur.execute("PRAGMA user_version").fetchone()[0] or 0

            if current_version < 1:
                cur.execute("""
                    CREATE TABLE IF NOT EXISTS searches (
                        id          INTEGER PRIMARY KEY AUTOINCREMENT,
                        session_id  TEXT NOT NULL,
                        query       TEXT NOT NULL DEFAULT '',
                        created_at  REAL NOT NULL,
                        results     TEXT NOT NULL DEFAULT '[]'
                    );
                """)
                cur.execute(
                    "CREATE INDEX IF NOT EXISTS idx_searches_session "
                    "ON searches(session_id, id DESC);"
                )
                cur.execute(f"PRAGMA user_version = {_SCHEMA_VERSION};")
                conn.commit()

    def _connect(self) -> sqlite3.Connection:
        """Open a connection. Caller wraps in `with` for auto-close.

        timeout=2.0 picks up the lock briefly even when WAL has lots of
        readers.
        """
        return sqlite3.connect(self._path, timeout=2.0, isolation_level=None)

    # ── Pruning ──

    def _prune_session(self, conn: sqlite3.Connection, session_id: str) -> None:
        """Keep only the most recent ``_max_rows`` rows for ``session_id``.

        Called after every record_search to prevent unbounded growth in
        long-lived sessions.
        """
        cur = conn.cursor()
        cur.execute(
            "DELETE FROM searches WHERE session_id = ? AND id NOT IN ("
            "  SELECT id FROM searches WHERE session_id = ? "
            "  ORDER BY id DESC LIMIT ?"
            ")",
            (session_id, session_id, self._max_rows),
        )

    # ── Public methods ──

    def record_search(
        self,
        query: str,
        results: Iterable[dict[str, Any]],
        *,
        session_id: str | None = None,
    ) -> int:
        """Persist one file-search result set; return its row id.

        The terminal calls this whenever ``files_find`` produces a
        table the user might index into. Subsequent ``open result N``
        commands resolve N against the most-recent row's results.

        ``results`` is shallow-copied; the input iterable is consumed.
        Each entry should be a dict with at least a ``"path"`` key —
        anything else is preserved verbatim in JSON.
        """
        rows = list(results or [])
        sid = session_id or self._session
        ts = time.time()
        payload = json.dumps(rows, default=str, ensure_ascii=False)
        with self._lock, self._connect() as conn:
            cur = conn.cursor()
            cur.execute(
                "INSERT INTO searches(session_id, query, created_at, results) "
                "VALUES (?,?,?,?)",
                (sid, query or "", ts, payload),
            )
            row_id = cur.lastrowid
            self._prune_session(conn, sid)
            return int(row_id or 0)

    def latest_results(
        self, *, session_id: str | None = None
    ) -> list[dict[str, Any]]:
        """Return the most-recent search's results for the session.

        Empty list when the session has no rows yet. Mirrors the
        legacy ``LAST_FILE_RESULTS`` global.
        """
        sid = session_id or self._session
        with self._lock, self._connect() as conn:
            row = conn.execute(
                "SELECT results FROM searches "
                "WHERE session_id = ? ORDER BY id DESC LIMIT 1",
                (sid,),
            ).fetchone()
        if not row:
            return []
        try:
            data = json.loads(row[0] or "[]")
            if isinstance(data, list):
                return data
        except json.JSONDecodeError:
            logger.debug("latest_results: corrupt JSON for session=%s", sid)
        return []

    def get_path_by_index(
        self, idx: int, *, session_id: str | None = None
    ) -> str | None:
        """Resolve a 1-based index against the session's latest results.

        Mirrors the legacy ``LAST_FILE_INDEX[idx].get("path")`` lookup.
        Returns None when the index is out of range or the row is
        malformed.
        """
        try:
            n = int(idx)
        except (TypeError, ValueError):
            return None
        if n < 1:
            return None
        rows = self.latest_results(session_id=session_id)
        if n > len(rows):
            return None
        entry = rows[n - 1]
        if not isinstance(entry, dict):
            return None
        path = entry.get("path")
        return str(path).strip() if path else None

    def recent_searches(
        self,
        limit: int = 20,
        *,
        session_id: str | None = None,
    ) -> list[SearchRecord]:
        """Return up to ``limit`` recent searches, newest first.

        When ``session_id`` is given, restricts to that session;
        otherwise returns rows across all sessions (handy for an
        "across-window history" view).
        """
        n = max(1, min(int(limit), 500))
        params: tuple
        if session_id is not None:
            sql = (
                "SELECT id, session_id, query, created_at, results "
                "FROM searches WHERE session_id = ? ORDER BY id DESC LIMIT ?"
            )
            params = (session_id, n)
        else:
            sql = (
                "SELECT id, session_id, query, created_at, results "
                "FROM searches ORDER BY id DESC LIMIT ?"
            )
            params = (n,)
        out: list[SearchRecord] = []
        with self._lock, self._connect() as conn:
            for row_id, sid, query, ts, raw in conn.execute(sql, params):
                try:
                    parsed = json.loads(raw or "[]")
                except json.JSONDecodeError:
                    parsed = []
                if not isinstance(parsed, list):
                    parsed = []
                out.append(SearchRecord(
                    search_id=int(row_id),
                    session_id=str(sid or ""),
                    query=str(query or ""),
                    created_at=float(ts or 0.0),
                    results=parsed,
                ))
        return out

    def clear_session(self, session_id: str | None = None) -> int:
        """Delete all rows for ``session_id`` (default: current session).

        Returns the number of rows removed. Useful for the terminal's
        ``clear`` / ``new session`` commands.
        """
        sid = session_id or self._session
        with self._lock, self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM searches WHERE session_id = ?", (sid,)
            )
            return int(cur.rowcount or 0)


__all__ = [
    "DEFAULT_DB_PATH",
    "PersistedFileSearchHistory",
    "SearchRecord",
]
