#!/usr/bin/env python3
"""
anion_audit.py — Tier 1, Step 5: hash-chained, tamper-evident audit log.

A control-plane operator must be able to prove "no entries were edited."
Anion already has several logs (plugin audit, cross-device timeline,
EventLogger) — none are tamper-evident. This one is.

Each entry stores the hash of the previous entry, forming a chain:

    entry_hash = sha256( prev_hash || seq || ts || canonical(payload) )

The first ("genesis") entry chains from ``"0" * 64``. Any edit, deletion, or
reordering of a past row breaks every hash after it, which ``verify()``
detects and pinpoints. Append-only by contract — there is no update/delete
API. SQLite-backed (stdlib), thread-safe, fail-safe.

The unified guardrail (step 4) uses this as its audit sink automatically:
``Guardrail._audit_sink()`` imports ``get_audit_log()`` and calls
``append(entry) -> entry_hash``, using the returned hash as the audit id that
proves which chain link recorded the action.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import sqlite3
import threading
from dataclasses import dataclass

GENESIS_HASH = "0" * 64


def _iso_now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _canonical(payload: dict) -> str:
    return json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def _entry_hash(prev_hash: str, seq: int, ts: str, payload_json: str) -> str:
    h = hashlib.sha256()
    h.update(prev_hash.encode("utf-8"))
    h.update(b"\n")
    h.update(str(seq).encode("utf-8"))
    h.update(b"\n")
    h.update(ts.encode("utf-8"))
    h.update(b"\n")
    h.update(payload_json.encode("utf-8"))
    return h.hexdigest()


@dataclass
class AuditEntry:
    seq: int
    ts: str
    payload: dict
    prev_hash: str
    entry_hash: str


def _default_db_path() -> str:
    home = os.environ.get("ANION_HOME") or os.path.expanduser("~/.anion")
    return os.path.join(home, "audit.db")


class HashChainedAuditLog:
    """Append-only, hash-chained audit log backed by SQLite."""

    def __init__(self, db_path: str | None = None):
        self._lock = threading.RLock()
        self.db_path = db_path or _default_db_path()
        if self.db_path != ":memory:":
            os.makedirs(os.path.dirname(self.db_path), exist_ok=True)
        self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self._conn.execute(
            """CREATE TABLE IF NOT EXISTS audit_chain (
                   seq        INTEGER PRIMARY KEY,
                   ts         TEXT NOT NULL,
                   payload    TEXT NOT NULL,
                   prev_hash  TEXT NOT NULL,
                   entry_hash TEXT NOT NULL
               )"""
        )
        self._conn.commit()

    # ── Append (the only mutator) ───────────────────────────────────────

    def append(self, entry: dict) -> str:
        """Append a payload; return its entry hash (the audit id). Fail-safe."""
        try:
            payload = dict(entry) if isinstance(entry, dict) else {"value": entry}
            payload_json = _canonical(payload)
            with self._lock:
                cur = self._conn.cursor()
                row = cur.execute(
                    "SELECT seq, entry_hash FROM audit_chain ORDER BY seq DESC LIMIT 1"
                ).fetchone()
                prev_seq, prev_hash = (row[0], row[1]) if row else (0, GENESIS_HASH)
                seq = prev_seq + 1
                ts = _iso_now()
                ehash = _entry_hash(prev_hash, seq, ts, payload_json)
                cur.execute(
                    "INSERT INTO audit_chain (seq, ts, payload, prev_hash, entry_hash)"
                    " VALUES (?,?,?,?,?)",
                    (seq, ts, payload_json, prev_hash, ehash),
                )
                self._conn.commit()
            return ehash
        except Exception:
            return ""

    # ── Read ────────────────────────────────────────────────────────────

    def count(self) -> int:
        with self._lock:
            return self._conn.execute("SELECT COUNT(*) FROM audit_chain").fetchone()[0]

    def head_hash(self) -> str:
        with self._lock:
            row = self._conn.execute(
                "SELECT entry_hash FROM audit_chain ORDER BY seq DESC LIMIT 1"
            ).fetchone()
        return row[0] if row else GENESIS_HASH

    def entries(self, limit: int | None = None) -> list[AuditEntry]:
        sql = "SELECT seq, ts, payload, prev_hash, entry_hash FROM audit_chain ORDER BY seq ASC"
        with self._lock:
            rows = self._conn.execute(sql).fetchall()
        out = [
            AuditEntry(seq=r[0], ts=r[1], payload=json.loads(r[2]),
                       prev_hash=r[3], entry_hash=r[4])
            for r in rows
        ]
        return out[-limit:] if limit else out

    # ── Verify ──────────────────────────────────────────────────────────

    def verify(self) -> tuple[bool, int | None]:
        """Recompute the chain. Returns (ok, first_broken_seq).

        Detects edited payloads/timestamps, deleted rows, reordering, and a
        tampered hash. ``first_broken_seq`` is the seq of the first row that
        fails, or None when the chain is intact.
        """
        with self._lock:
            rows = self._conn.execute(
                "SELECT seq, ts, payload, prev_hash, entry_hash FROM audit_chain ORDER BY seq ASC"
            ).fetchall()
        prev_hash = GENESIS_HASH
        for idx, (seq, ts, payload_json, stored_prev, stored_hash) in enumerate(rows, start=1):
            if seq != idx:
                return False, seq           # gap / reorder
            if stored_prev != prev_hash:
                return False, seq           # broken link
            if _entry_hash(prev_hash, seq, ts, payload_json) != stored_hash:
                return False, seq           # edited content or hash
            prev_hash = stored_hash
        return True, None

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.close()
            except Exception:
                pass


# ── Global singleton ───────────────────────────────────────────────────

_global_audit: HashChainedAuditLog | None = None
_global_lock = threading.Lock()


def get_audit_log() -> HashChainedAuditLog:
    global _global_audit
    with _global_lock:
        if _global_audit is None:
            _global_audit = HashChainedAuditLog()
        return _global_audit


def reset_audit_log() -> None:
    """For tests."""
    global _global_audit
    with _global_lock:
        if _global_audit is not None:
            _global_audit.close()
        _global_audit = None
