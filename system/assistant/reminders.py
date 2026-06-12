#!/usr/bin/env python3
"""
assistant/reminders.py — Phase ARIA-ACTION: Reminders engine

Lightweight, persistent reminder engine backed by SQLite (via aria_db).

Public API
----------
ReminderEngine.create_reminder(text, when, source="aria") -> dict
ReminderEngine.list_reminders(status=None) -> list[dict]
ReminderEngine.cancel_reminder(reminder_id) -> dict
ReminderEngine.due_reminders(at=None) -> list[dict]
ReminderEngine.mark_fired(reminder_id) -> dict
ReminderEngine.parse_natural(text, now=None) -> tuple[str, datetime]
"""

from __future__ import annotations

import datetime as _dt
import re
import uuid
from typing import Any

from assistant.aria_db import _lock, _utc_now, get_conn

# ── Natural-language parsing ───────────────────────────────────────────

_DURATION_WORDS = {
    "second": 1,
    "seconds": 1,
    "sec": 1,
    "secs": 1,
    "s": 1,
    "minute": 60,
    "minutes": 60,
    "min": 60,
    "mins": 60,
    "m": 60,
    "hour": 3600,
    "hours": 3600,
    "hr": 3600,
    "hrs": 3600,
    "h": 3600,
    "day": 86400,
    "days": 86400,
    "d": 86400,
    "week": 604800,
    "weeks": 604800,
}

_REL_TIME_RE = re.compile(
    r"in\s+(\d+(?:\.\d+)?)\s+(seconds?|secs?|s|minutes?|mins?|m|hours?|hrs?|h|days?|d|weeks?)\b",
    re.I,
)
_AT_TIME_RE = re.compile(
    r"\bat\s+(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\b",
    re.I,
)
_TOMORROW_RE = re.compile(r"\btomorrow\b", re.I)
_TODAY_RE = re.compile(r"\btoday\b", re.I)
_TONIGHT_RE = re.compile(r"\btonight\b", re.I)
_MORNING_RE = re.compile(r"\b(morning|noon|afternoon|evening|night)\b", re.I)


_PART_OF_DAY_HOURS = {
    "morning": 9,
    "noon": 12,
    "afternoon": 14,
    "evening": 18,
    "night": 21,
    "tonight": 21,
}


def parse_natural_when(text: str, now: _dt.datetime | None = None) -> _dt.datetime | None:
    """Parse a natural-language phrase into a datetime, or None."""
    now = now or _dt.datetime.now()
    t = text.strip().lower()

    m = _REL_TIME_RE.search(t)
    if m:
        amount = float(m.group(1))
        unit = m.group(2).lower()
        secs = amount * _DURATION_WORDS.get(unit, 60)
        return now + _dt.timedelta(seconds=secs)

    m = _AT_TIME_RE.search(t)
    if m:
        hour = int(m.group(1))
        minute = int(m.group(2)) if m.group(2) else 0
        ampm = m.group(3)
        if ampm == "pm" and hour < 12:
            hour += 12
        if ampm == "am" and hour == 12:
            hour = 0
        target = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if _TOMORROW_RE.search(t):
            target = target + _dt.timedelta(days=1)
        elif target <= now:
            target = target + _dt.timedelta(days=1)
        return target

    if _TOMORROW_RE.search(t):
        m2 = _MORNING_RE.search(t)
        hour = _PART_OF_DAY_HOURS.get(m2.group(1).lower(), 9) if m2 else 9
        target = (now + _dt.timedelta(days=1)).replace(
            hour=hour, minute=0, second=0, microsecond=0
        )
        return target

    if _TONIGHT_RE.search(t):
        target = now.replace(hour=21, minute=0, second=0, microsecond=0)
        if target <= now:
            target = target + _dt.timedelta(days=1)
        return target

    if _TODAY_RE.search(t):
        m2 = _MORNING_RE.search(t)
        hour = _PART_OF_DAY_HOURS.get(m2.group(1).lower(), now.hour + 1) if m2 else now.hour + 1
        target = now.replace(hour=hour % 24, minute=0, second=0, microsecond=0)
        if target <= now:
            target = target + _dt.timedelta(hours=1)
        return target

    return None


_REMIND_PREFIX_RE = re.compile(
    r"^\s*remind\s+me\s+(?:to\s+|about\s+)?",
    re.I,
)


def parse_natural(text: str, now: _dt.datetime | None = None) -> tuple[str, _dt.datetime | None]:
    """Parse a 'remind me ... in ...' phrase into (text, when)."""
    raw = text.strip()
    body = _REMIND_PREFIX_RE.sub("", raw)
    when = parse_natural_when(body, now=now) or parse_natural_when(raw, now=now)

    body_clean = body
    for pattern in (_REL_TIME_RE, _AT_TIME_RE, _TOMORROW_RE, _TODAY_RE, _TONIGHT_RE, _MORNING_RE):
        body_clean = pattern.sub("", body_clean)
    body_clean = re.sub(r"\b(in|at|on)\b", "", body_clean, flags=re.I)
    body_clean = re.sub(r"\s+", " ", body_clean).strip(" ,.;:")

    return body_clean or "Reminder", when


# ── Engine ─────────────────────────────────────────────────────────────


class ReminderEngine:
    """SQLite-backed reminder engine. Methods are thread-safe."""

    def create_reminder(
        self,
        text: str,
        when: _dt.datetime,
        source: str = "aria",
    ) -> dict[str, Any]:
        rid = str(uuid.uuid4())
        text = (text or "Reminder").strip()
        when_iso = when.astimezone(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") \
            if when.tzinfo else when.strftime("%Y-%m-%dT%H:%M:%S")
        with _lock:
            conn = get_conn()
            conn.execute(
                "INSERT INTO reminders (id, text, due_at, created_at, status, source) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (rid, text, when_iso, _utc_now(), "pending", source),
            )
            conn.commit()
        return self._row_to_dict({
            "id": rid,
            "text": text,
            "due_at": when_iso,
            "created_at": _utc_now(),
            "status": "pending",
            "source": source,
        })

    def list_reminders(self, status: str | None = None) -> list[dict[str, Any]]:
        with _lock:
            conn = get_conn()
            if status:
                rows = conn.execute(
                    "SELECT * FROM reminders WHERE status = ? ORDER BY due_at ASC",
                    (status,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM reminders ORDER BY due_at ASC"
                ).fetchall()
            return [self._row_to_dict(dict(r)) for r in rows]

    def cancel_reminder(self, reminder_id: str) -> dict[str, Any]:
        with _lock:
            conn = get_conn()
            cur = conn.execute(
                "UPDATE reminders SET status = 'cancelled' WHERE id = ? AND status = 'pending'",
                (reminder_id,),
            )
            conn.commit()
            cancelled = cur.rowcount > 0
        return {
            "id": reminder_id,
            "cancelled": cancelled,
            "message": "Reminder cancelled." if cancelled else "Reminder not found or already fired.",
        }

    def due_reminders(self, at: _dt.datetime | None = None) -> list[dict[str, Any]]:
        at = at or _dt.datetime.now()
        cutoff = at.strftime("%Y-%m-%dT%H:%M:%SZ") if at.tzinfo else at.strftime("%Y-%m-%dT%H:%M:%S")
        with _lock:
            conn = get_conn()
            rows = conn.execute(
                "SELECT * FROM reminders "
                "WHERE status = 'pending' AND due_at <= ? "
                "ORDER BY due_at ASC",
                (cutoff,),
            ).fetchall()
            return [self._row_to_dict(dict(r)) for r in rows]

    def mark_fired(self, reminder_id: str) -> dict[str, Any]:
        with _lock:
            conn = get_conn()
            cur = conn.execute(
                "UPDATE reminders SET status = 'fired' WHERE id = ? AND status = 'pending'",
                (reminder_id,),
            )
            conn.commit()
            return {"id": reminder_id, "fired": cur.rowcount > 0}

    @staticmethod
    def _row_to_dict(r: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": r["id"],
            "text": r["text"],
            "due_at": r["due_at"],
            "created_at": r["created_at"],
            "status": r["status"],
            "source": r["source"],
            "source_engine": "reminders",
            "truth": "real",
        }
