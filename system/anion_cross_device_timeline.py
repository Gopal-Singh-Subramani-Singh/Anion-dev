#!/usr/bin/env python3
"""
anion_cross_device_timeline.py — Phase Cx-D: cross-device activity timeline

A small SQLite-backed event log that records discovery + pair events. The UI's
DevicesPanel reads this back as the "timeline" feed.

Why a dedicated table?
======================
Anion already has ``EventLogger`` for global events; we use *that* schema where
possible. But the timeline UI panel needs:

  * Stable column ordering across pair/discover events
  * Indexed reads by ``ts`` and ``peer_id`` (for "show me everything for
    laptop-XYZ")
  * To work even when ``EventLogger`` is unavailable (early bootstrap, tests)

So we keep our own table ``cross_device_timeline`` with a deliberately simple
schema:

  id INTEGER PK AUTOINCREMENT
  ts REAL                — wall-clock seconds (``time.time()``)
  kind TEXT NOT NULL     — e.g. ``peer.discovered`` / ``pair.trusted``
  peer_id TEXT           — denormalised so filtering is cheap
  peer_name TEXT
  payload TEXT           — JSON blob with kind-specific extras

All writes are best-effort; failure modes never propagate up. Reads accept
filters but always return JSON-friendly dicts.
"""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import threading
import time
from collections.abc import Callable, Iterable
from typing import Any

logger = logging.getLogger("anion-cross-device-timeline")


DEFAULT_TIMELINE_PATH = os.path.expanduser(
    os.environ.get(
        "ANION_CROSS_DEVICE_TIMELINE",
        "~/.anion/cross_device_timeline.db",
    )
)

# Kinds we care to render distinctly in the UI. Adding new ones is OK —
# unrecognised kinds are still stored and surfaced as raw events.
KNOWN_KINDS = {
    "discovery.started",
    "discovery.stopped",
    "peer.discovered",
    "peer.left",
    "peer.forgotten",
    "pair.initiated",
    "pair.incoming",
    "pair.trusted",
    "pair.rejected",
    "pair.cancelled",
    "pair.expired",
}

# Hard cap to keep the table bounded without operator intervention. Tunable
# via env so tests / power users can override.
DEFAULT_MAX_ROWS = int(os.environ.get("ANION_CROSS_DEVICE_TIMELINE_MAX", "5000"))


class CrossDeviceTimeline:
    """Append-only event log with indexed reads.

    Attributes
    ----------
    db_path : str
        Path to the SQLite file. ``":memory:"`` is supported.
    max_rows : int
        Soft cap; trim to this size after each insert to avoid unbounded
        growth.
    clock : Callable[[], float]
        Time source — overridable for deterministic tests.
    """

    SCHEMA = """
    CREATE TABLE IF NOT EXISTS cross_device_timeline (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        ts REAL NOT NULL,
        kind TEXT NOT NULL,
        peer_id TEXT,
        peer_name TEXT,
        payload TEXT
    );
    """

    INDEXES = [
        "CREATE INDEX IF NOT EXISTS idx_cdt_ts ON cross_device_timeline(ts)",
        "CREATE INDEX IF NOT EXISTS idx_cdt_peer ON cross_device_timeline(peer_id)",
        "CREATE INDEX IF NOT EXISTS idx_cdt_kind ON cross_device_timeline(kind)",
    ]

    def __init__(
        self,
        *,
        db_path: str = DEFAULT_TIMELINE_PATH,
        max_rows: int = DEFAULT_MAX_ROWS,
        clock: Callable[[], float] = time.time,
    ):
        self.db_path = db_path
        self.max_rows = max_rows if max_rows > 0 else DEFAULT_MAX_ROWS
        self.clock = clock
        self._lock = threading.RLock()
        self._conn: sqlite3.Connection | None = None
        self._init_error: str | None = None
        self._ensure()

    # ── Setup ───────────────────────────────────────────────────────────────

    def _ensure(self) -> None:
        if self.db_path != ":memory:":
            d = os.path.dirname(self.db_path)
            if d:
                try:
                    os.makedirs(d, exist_ok=True)
                except OSError as exc:
                    self._init_error = f"makedirs failed: {exc}"
                    return
        try:
            self._conn = sqlite3.connect(
                self.db_path,
                check_same_thread=False,
                isolation_level=None,  # autocommit
            )
            self._conn.row_factory = sqlite3.Row
            with self._lock:
                cur = self._conn.cursor()
                cur.executescript(self.SCHEMA)
                for stmt in self.INDEXES:
                    cur.execute(stmt)
        except sqlite3.Error as exc:
            self._init_error = f"sqlite open failed: {exc}"
            self._conn = None

    @property
    def healthy(self) -> bool:
        return self._conn is not None and self._init_error is None

    @property
    def init_error(self) -> str | None:
        return self._init_error

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                try:
                    self._conn.close()
                except Exception:
                    pass
                self._conn = None

    # ── Writes ──────────────────────────────────────────────────────────────

    def record(self, kind: str, payload: dict[str, Any] | None = None) -> bool:
        """Insert a single event. Never raises; returns ``False`` on failure."""
        if self._conn is None:
            return False
        if not kind or not isinstance(kind, str):
            return False
        payload = payload or {}
        peer_id = _coerce_str(payload.get("device_id") or payload.get("peer_id"))
        peer_name = _coerce_str(payload.get("device_name") or payload.get("peer_name"))
        try:
            blob = json.dumps(payload, ensure_ascii=False, default=_json_default)
        except (TypeError, ValueError):
            blob = "{}"
        ts = self.clock()
        try:
            with self._lock:
                cur = self._conn.cursor()
                cur.execute(
                    "INSERT INTO cross_device_timeline "
                    "(ts, kind, peer_id, peer_name, payload) VALUES (?,?,?,?,?)",
                    (ts, kind[:128], peer_id, peer_name, blob),
                )
            self._maybe_trim()
            return True
        except sqlite3.Error as exc:
            logger.debug("timeline.record failed: %s", exc)
            return False

    def make_recorder(self) -> Callable[[str, dict[str, Any]], None]:
        """Return a recorder callable suitable for ``CrossDevicePairEngine``."""

        def _recorder(kind: str, payload: dict[str, Any]) -> None:
            self.record(kind, payload or {})

        return _recorder

    # ── Reads ───────────────────────────────────────────────────────────────

    def list_events(
        self,
        *,
        limit: int = 50,
        peer_id: str | None = None,
        kinds: Iterable[str] | None = None,
        since: float | None = None,
    ) -> list[dict[str, Any]]:
        """Return events ordered newest-first."""
        if self._conn is None:
            return []
        limit = max(1, min(int(limit), 1000))
        params: list[Any] = []
        clauses: list[str] = []
        if peer_id:
            clauses.append("peer_id = ?")
            params.append(peer_id)
        if kinds:
            kinds_list = [k for k in kinds if isinstance(k, str) and k]
            if kinds_list:
                placeholders = ",".join(["?"] * len(kinds_list))
                clauses.append(f"kind IN ({placeholders})")
                params.extend(kinds_list)
        if since is not None:
            clauses.append("ts >= ?")
            params.append(float(since))
        sql = "SELECT id, ts, kind, peer_id, peer_name, payload FROM cross_device_timeline"
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(limit)
        try:
            with self._lock:
                cur = self._conn.cursor()
                rows = cur.execute(sql, params).fetchall()
        except sqlite3.Error as exc:
            logger.debug("timeline.list_events failed: %s", exc)
            return []
        out: list[dict[str, Any]] = []
        now = self.clock()
        for r in rows:
            out.append(self._row_to_dict(r, now))
        return out

    def latest_for_peer(self, peer_id: str) -> dict[str, Any] | None:
        if not peer_id or self._conn is None:
            return None
        try:
            with self._lock:
                cur = self._conn.cursor()
                row = cur.execute(
                    "SELECT id, ts, kind, peer_id, peer_name, payload "
                    "FROM cross_device_timeline WHERE peer_id = ? "
                    "ORDER BY id DESC LIMIT 1",
                    (peer_id,),
                ).fetchone()
        except sqlite3.Error:
            return None
        if row is None:
            return None
        return self._row_to_dict(row, self.clock())

    def count(self) -> int:
        if self._conn is None:
            return 0
        try:
            with self._lock:
                cur = self._conn.cursor()
                row = cur.execute(
                    "SELECT COUNT(*) AS c FROM cross_device_timeline"
                ).fetchone()
            return int(row["c"]) if row else 0
        except sqlite3.Error:
            return 0

    def stats(self) -> dict[str, Any]:
        """Return a compact summary the UI's empty-state can consume."""
        if self._conn is None:
            return {"healthy": False, "count": 0, "by_kind": {}, "peers": 0}
        by_kind: dict[str, int] = {}
        peers = 0
        try:
            with self._lock:
                cur = self._conn.cursor()
                rows = cur.execute(
                    "SELECT kind, COUNT(*) AS c FROM cross_device_timeline "
                    "GROUP BY kind"
                ).fetchall()
                for r in rows:
                    by_kind[str(r["kind"])] = int(r["c"])
                peer_row = cur.execute(
                    "SELECT COUNT(DISTINCT peer_id) AS c "
                    "FROM cross_device_timeline WHERE peer_id IS NOT NULL "
                    "AND peer_id != ''"
                ).fetchone()
                peers = int(peer_row["c"]) if peer_row else 0
        except sqlite3.Error:
            return {"healthy": True, "count": 0, "by_kind": {}, "peers": 0}
        return {
            "healthy": True,
            "count": sum(by_kind.values()),
            "by_kind": by_kind,
            "peers": peers,
        }

    def clear(self) -> int:
        """Remove all events. Returns rows deleted. Use sparingly."""
        if self._conn is None:
            return 0
        try:
            with self._lock:
                cur = self._conn.cursor()
                cur.execute("DELETE FROM cross_device_timeline")
                deleted = cur.rowcount
            return int(deleted) if deleted is not None else 0
        except sqlite3.Error:
            return 0

    # ── Internals ───────────────────────────────────────────────────────────

    def _maybe_trim(self) -> None:
        if self._conn is None or self.max_rows <= 0:
            return
        try:
            with self._lock:
                cur = self._conn.cursor()
                row = cur.execute(
                    "SELECT COUNT(*) AS c FROM cross_device_timeline"
                ).fetchone()
                count = int(row["c"]) if row else 0
                if count <= self.max_rows:
                    return
                # Delete oldest until we're back under cap. We use a sub-query
                # so this works regardless of the autoincrement state.
                excess = count - self.max_rows
                cur.execute(
                    "DELETE FROM cross_device_timeline WHERE id IN ("
                    "SELECT id FROM cross_device_timeline ORDER BY id ASC LIMIT ?"
                    ")",
                    (excess,),
                )
        except sqlite3.Error as exc:
            logger.debug("timeline._maybe_trim failed: %s", exc)

    @staticmethod
    def _row_to_dict(row: sqlite3.Row, now: float) -> dict[str, Any]:
        try:
            payload = json.loads(row["payload"]) if row["payload"] else {}
            if not isinstance(payload, dict):
                payload = {"value": payload}
        except (json.JSONDecodeError, TypeError):
            payload = {}
        ts = float(row["ts"])
        return {
            "id": int(row["id"]),
            "ts": ts,
            "kind": str(row["kind"]),
            "peer_id": row["peer_id"],
            "peer_name": row["peer_name"],
            "payload": payload,
            "age_seconds": max(0, int(now - ts)),
            "relative": _format_relative(now - ts),
        }


# ─────────────────────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────────────────────


def _coerce_str(v: Any) -> str | None:
    if v is None:
        return None
    s = str(v)
    return s if s else None


def _json_default(obj: Any) -> Any:
    # Best-effort fallback for sets / non-JSON-native types.
    if isinstance(obj, (set, frozenset)):
        return sorted(obj)
    if hasattr(obj, "to_dict") and callable(obj.to_dict):
        try:
            return obj.to_dict()
        except Exception:
            pass
    return str(obj)


def _format_relative(seconds: float) -> str:
    """Render seconds as '12s' / '4m' / '2h' / '3d'. Always positive."""
    s = int(max(0, seconds))
    if s < 60:
        return f"{s}s"
    if s < 3600:
        return f"{s // 60}m"
    if s < 86_400:
        return f"{s // 3600}h"
    return f"{s // 86_400}d"
