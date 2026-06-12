#!/usr/bin/env python3
"""
assistant/timers.py — Phase ARIA-ACTION: Timers engine

SQLite-backed so timers survive restart. ``tick()`` returns timers that
have just fired since last call (and marks them done).

Public API
----------
TimerEngine.start_timer(label, duration_seconds) -> dict
TimerEngine.list_timers(status=None) -> list[dict]
TimerEngine.cancel_timer(timer_id) -> dict
TimerEngine.tick(at=None) -> list[dict]    # returns newly-due timers
TimerEngine.parse_natural(text) -> tuple[str, int]  # (label, duration_s)
"""

from __future__ import annotations

import datetime as _dt
import re
import uuid
from typing import Any

from assistant.aria_db import _lock, get_conn
from assistant.reminders import _DURATION_WORDS  # reuse mapping

_TIMER_RE = re.compile(
    r"(\d+(?:\.\d+)?)\s*(seconds?|secs?|s|minutes?|mins?|m|hours?|hrs?|h)\b",
    re.I,
)
_TIMER_LABEL_RE = re.compile(
    r"(?:start|set|begin)?\s*(?:a\s+)?(?P<label>[a-zA-Z][a-zA-Z _-]{0,40})?\s*(?:focus\s+)?timer",
    re.I,
)


def _utcnow() -> _dt.datetime:
    """UTC now as a naive datetime (utcnow() replacement that works on
    Python 3.12+ without the deprecation warning)."""
    return _dt.datetime.now(_dt.timezone.utc).replace(tzinfo=None)


def parse_natural(text: str) -> tuple[str, int | None]:
    """Extract (label, duration_seconds) from a free-form timer phrase."""
    raw = text.strip()
    label = "Timer"
    duration_s: int | None = None

    m = _TIMER_RE.search(raw)
    if m:
        amount = float(m.group(1))
        unit = m.group(2).lower()
        duration_s = int(amount * _DURATION_WORDS.get(unit, 60))

    # Strip the duration phrase so the label search doesn't capture digits/units.
    cleaned = _TIMER_RE.sub(" ", raw)

    if re.search(r"\bfocus\b", cleaned, re.I):
        label = "Focus"
    else:
        # Look for an explicit "<word> timer" label, ignoring filler words
        ml = re.search(
            r"\b(?P<label>[A-Za-z][A-Za-z _-]{1,40}?)\s+timer\b",
            cleaned,
            re.I,
        )
        if ml:
            cand = ml.group("label").strip()
            cand_lower = cand.lower()
            filler = {"a", "an", "the", "set", "start", "begin", "for", "of", "my"}
            words = [w for w in re.split(r"\s+", cand) if w.lower() not in filler]
            if words:
                label = " ".join(words).title()

    return label or "Timer", duration_s


class TimerEngine:
    """SQLite-backed timer engine."""

    def start_timer(self, label: str, duration_seconds: int) -> dict[str, Any]:
        if duration_seconds <= 0:
            raise ValueError("duration_seconds must be positive")
        tid = str(uuid.uuid4())
        started_at = _utcnow()
        ends_at = started_at + _dt.timedelta(seconds=int(duration_seconds))
        row = {
            "id": tid,
            "label": (label or "Timer").strip(),
            "duration_seconds": int(duration_seconds),
            "started_at": started_at.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "ends_at": ends_at.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "status": "running",
            "source": "aria",
        }
        with _lock:
            conn = get_conn()
            conn.execute(
                "INSERT INTO timers (id, label, duration_seconds, started_at, ends_at, status, source) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    row["id"],
                    row["label"],
                    row["duration_seconds"],
                    row["started_at"],
                    row["ends_at"],
                    row["status"],
                    row["source"],
                ),
            )
            conn.commit()
        return self._enrich(row)

    def list_timers(self, status: str | None = None) -> list[dict[str, Any]]:
        with _lock:
            conn = get_conn()
            if status:
                rows = conn.execute(
                    "SELECT * FROM timers WHERE status = ? ORDER BY ends_at ASC",
                    (status,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM timers ORDER BY ends_at ASC"
                ).fetchall()
            return [self._enrich(dict(r)) for r in rows]

    def cancel_timer(self, timer_id: str) -> dict[str, Any]:
        with _lock:
            conn = get_conn()
            cur = conn.execute(
                "UPDATE timers SET status = 'cancelled' WHERE id = ? AND status = 'running'",
                (timer_id,),
            )
            conn.commit()
            cancelled = cur.rowcount > 0
        return {
            "id": timer_id,
            "cancelled": cancelled,
            "message": "Timer cancelled." if cancelled else "Timer not running.",
        }

    def tick(self, at: _dt.datetime | None = None) -> list[dict[str, Any]]:
        """Mark and return newly-due running timers."""
        at = at or _utcnow()
        cutoff = at.strftime("%Y-%m-%dT%H:%M:%SZ")
        fired: list[dict[str, Any]] = []
        with _lock:
            conn = get_conn()
            rows = conn.execute(
                "SELECT * FROM timers WHERE status = 'running' AND ends_at <= ? ORDER BY ends_at ASC",
                (cutoff,),
            ).fetchall()
            for r in rows:
                conn.execute(
                    "UPDATE timers SET status = 'done' WHERE id = ?",
                    (r["id"],),
                )
                fired.append(self._enrich(dict(r), status_override="done"))
            conn.commit()
        return fired

    @staticmethod
    def _enrich(row: dict[str, Any], status_override: str | None = None) -> dict[str, Any]:
        out = dict(row)
        if status_override:
            out["status"] = status_override
        out.setdefault("source_engine", "timers")
        out.setdefault("truth", "real")

        # remaining_seconds for running timers
        if out.get("status") == "running":
            try:
                ends = _dt.datetime.strptime(out["ends_at"], "%Y-%m-%dT%H:%M:%SZ")
                remaining = (ends - _utcnow()).total_seconds()
                out["remaining_seconds"] = max(0, int(remaining))
            except Exception:
                out["remaining_seconds"] = 0
        else:
            out["remaining_seconds"] = 0
        return out
