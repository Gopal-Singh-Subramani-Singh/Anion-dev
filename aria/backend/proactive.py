"""ARIA proactive engine.

Periodically inspects local state (tasks, conversation recency, time-of-day)
and emits ``proactive`` events over the WebSocket. Designed like
``work_mode.py``: callers register sinks, the engine broadcasts events.

Default checks:
    1. **Overdue tasks** — fires once per task as it crosses its due date.
    2. **Time-of-day greeting** — at most one greeting per 4-hour window if a
       client has been connected and idle.

The engine is privacy-respecting: no network calls, no logs of memory
content, no triggering on data outside the user's own SQLite.

ARIA's voice loop continues to drive the WebSocket; proactive events are
*additional* messages, not a parallel stream.
"""
from __future__ import annotations

import asyncio
import datetime as _dt
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from . import memory as memory_mod

log = logging.getLogger("aria.proactive")


ProactiveSink = Callable[[dict[str, Any]], Awaitable[None]]


# Severity levels: drive UI styling on the frontend.
SEVERITY_INFO = "info"
SEVERITY_NUDGE = "nudge"
SEVERITY_ALERT = "alert"


@dataclass
class ProactiveEvent:
    message: str
    suggestion: str = ""
    severity: str = SEVERITY_INFO
    source: str = "proactive"
    data: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "type": "proactive",
            "message": self.message,
            "severity": self.severity,
            "source": self.source,
        }
        if self.suggestion:
            out["suggestion"] = self.suggestion
        if self.data:
            out["data"] = self.data
        return out


def _parse_due(due: str) -> float:
    """Best-effort parse of a task ``due_date`` string into a unix ts.

    Accepts ISO datetimes (``2025-09-14T17:00``) and plain dates
    (``2025-09-14``). Plain dates count as end-of-day local time.
    Returns ``inf`` on parse failure (treats as not overdue).
    """
    s = (due or "").strip()
    if not s:
        return float("inf")
    try:
        dt = _dt.datetime.fromisoformat(s)
    except ValueError:
        try:
            d = _dt.datetime.strptime(s, "%Y-%m-%d")
            # End-of-day local time so a "due 2025-09-14" task isn't
            # reported overdue at 00:01 the same day.
            dt = d.replace(hour=23, minute=59, second=59)
        except ValueError:
            return float("inf")
    if dt.tzinfo is None:
        dt = dt.astimezone()
    return dt.timestamp()


class ProactiveEngine:
    """Background engine that emits proactive nudges to all sinks.

    A single instance per process is sufficient. Sinks are typically WebSocket
    connections; the work_mode pattern is intentionally mirrored here.
    """

    def __init__(self, *, interval_sec: float = 300.0,
                 startup_delay: float = 8.0) -> None:
        self._interval = float(interval_sec)
        self._startup_delay = float(startup_delay)
        self._sinks: list[ProactiveSink] = []
        self._task: asyncio.Task[None] | None = None
        self._stop_event = asyncio.Event()
        self._seen_overdue: set[int] = set()
        self._last_greeting_window: tuple[str, int] | None = None  # (date, window)
        self._enabled = True

    # ── sinks ─────────────────────────────────────────────────────────────

    def add_sink(self, sink: ProactiveSink) -> None:
        self._sinks.append(sink)

    def remove_sink(self, sink: ProactiveSink) -> None:
        try:
            self._sinks.remove(sink)
        except ValueError:
            pass

    def has_sinks(self) -> bool:
        return bool(self._sinks)

    async def _broadcast(self, event: ProactiveEvent) -> None:
        if not self._sinks:
            return
        payload = event.to_dict()
        for sink in list(self._sinks):
            try:
                await sink(payload)
            except Exception as err:  # pragma: no cover - defensive
                log.warning("proactive sink failed: %s", err)

    # ── lifecycle ─────────────────────────────────────────────────────────

    def start(self) -> None:
        if self._task is not None and not self._task.done():
            return
        self._stop_event.clear()
        self._task = asyncio.create_task(self._loop(), name="aria-proactive")

    async def stop(self) -> None:
        self._stop_event.set()
        if self._task is not None and not self._task.done():
            try:
                await asyncio.wait_for(self._task, timeout=2.0)
            except asyncio.TimeoutError:
                self._task.cancel()
                try:
                    await self._task
                except (asyncio.CancelledError, Exception):
                    pass
        self._task = None

    # ── loop ──────────────────────────────────────────────────────────────

    async def _loop(self) -> None:
        # Small startup delay so the rest of the server can initialize.
        try:
            await asyncio.wait_for(self._stop_event.wait(),
                                   timeout=self._startup_delay)
            return  # stop signaled before first tick
        except asyncio.TimeoutError:
            pass

        while not self._stop_event.is_set():
            try:
                await self._tick()
            except Exception:
                log.exception("proactive tick failed")
            try:
                await asyncio.wait_for(self._stop_event.wait(),
                                       timeout=self._interval)
                return
            except asyncio.TimeoutError:
                continue

    async def _tick(self) -> None:
        """Run all checks once. Each check is independent and fail-safe."""
        if not self._enabled or not self._sinks:
            return
        await self._check_overdue_tasks()
        await self._check_time_of_day_greeting()

    # ── checks ────────────────────────────────────────────────────────────

    async def _check_overdue_tasks(self) -> None:
        try:
            tasks = memory_mod.list_tasks("active")
        except Exception as err:
            log.warning("proactive: list_tasks failed: %s", err)
            return
        now_ts = time.time()
        new_overdue: list[dict[str, Any]] = []
        for t in tasks or []:
            tid = t.get("id")
            if tid is None or tid in self._seen_overdue:
                continue
            due_ts = _parse_due(t.get("due_date") or "")
            if due_ts == float("inf"):
                continue
            if due_ts < now_ts:
                self._seen_overdue.add(int(tid))
                new_overdue.append(t)
        if not new_overdue:
            return
        titles = ", ".join(
            (t.get("title") or "").strip() or f"task #{t.get('id')}"
            for t in new_overdue[:3]
        )
        n = len(new_overdue)
        message = (
            f"You have {n} overdue task{'s' if n != 1 else ''}: {titles}."
        )
        suggestion = "Want me to list them all?"
        await self._broadcast(
            ProactiveEvent(
                message=message,
                suggestion=suggestion,
                severity=SEVERITY_NUDGE,
                source="overdue_tasks",
                data={"count": n, "ids": [t.get("id") for t in new_overdue]},
            )
        )

    async def _check_time_of_day_greeting(self) -> None:
        """Greet once per morning/afternoon/evening window if connected."""
        now = _dt.datetime.now().astimezone()
        # Three windows: 5-11 = morning, 11-17 = afternoon, 17-22 = evening.
        if 5 <= now.hour < 11:
            window, label = 0, "Good morning"
        elif 11 <= now.hour < 17:
            window, label = 1, "Good afternoon"
        elif 17 <= now.hour < 22:
            window, label = 2, "Good evening"
        else:
            return
        key = (now.date().isoformat(), window)
        if self._last_greeting_window == key:
            return
        self._last_greeting_window = key
        await self._broadcast(
            ProactiveEvent(
                message=f"{label}. Want a quick briefing for the day?",
                suggestion="Say 'briefing' for a summary.",
                severity=SEVERITY_INFO,
                source="time_of_day",
                data={"window": window, "hour": now.hour},
            )
        )

    # ── manual ──────────────────────────────────────────────────────────

    async def emit(self, event: ProactiveEvent) -> None:
        """Public hook so other modules can inject proactive events."""
        await self._broadcast(event)


_engine: ProactiveEngine | None = None


def get_proactive_engine() -> ProactiveEngine:
    global _engine
    if _engine is None:
        _engine = ProactiveEngine()
    return _engine


async def shutdown_proactive() -> None:
    global _engine
    if _engine is not None:
        await _engine.stop()
        _engine = None
