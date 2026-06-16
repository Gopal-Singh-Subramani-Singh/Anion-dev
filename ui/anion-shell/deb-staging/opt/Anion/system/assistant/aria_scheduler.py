#!/usr/bin/env python3
"""
assistant/aria_scheduler.py — Phase ARIA-ACTION: Scheduler loop

Lightweight background thread that polls reminders and timers and dispatches
fired-events to one or more callbacks. Persistence is handled by the
underlying SQLite engines, so Anion restarts pick up where they left off.

Public API
----------
AriaScheduler(reminders, timers, on_event=None, interval_seconds=2.0)
    .start()
    .stop()
    .running -> bool
    .step()    # one tick — returns events emitted; useful for tests
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from typing import Any

from assistant.reminders import ReminderEngine
from assistant.timers import TimerEngine

logger = logging.getLogger("anion.aria_scheduler")

EventCallback = Callable[[dict[str, Any]], None]


class AriaScheduler:
    """Polls reminders/timers and emits 'reminder_due' / 'timer_done' events."""

    def __init__(
        self,
        reminders: ReminderEngine | None = None,
        timers: TimerEngine | None = None,
        on_event: EventCallback | None = None,
        interval_seconds: float = 2.0,
    ):
        self.reminders = reminders or ReminderEngine()
        self.timers = timers or TimerEngine()
        self._on_event = on_event
        self._interval = max(0.2, float(interval_seconds))
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()

    @property
    def running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    # ── Public ──

    def start(self) -> None:
        if self.running:
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._loop, name="aria-scheduler", daemon=True
        )
        self._thread.start()
        logger.info("AriaScheduler started (interval=%ss)", self._interval)

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        t = self._thread
        self._thread = None
        if t and t.is_alive():
            t.join(timeout=timeout)

    def step(self) -> list[dict[str, Any]]:
        """Single tick — used by tests to deterministically fire events."""
        events: list[dict[str, Any]] = []
        try:
            for r in self.reminders.due_reminders():
                self.reminders.mark_fired(r["id"])
                ev = {
                    "type": "reminder_due",
                    "reminder": r,
                    "message": r.get("text", "Reminder"),
                    "source_engine": "reminders",
                    "truth": "real",
                }
                events.append(ev)
                self._dispatch(ev)
        except Exception as exc:
            logger.exception("reminder check failed: %s", exc)

        try:
            for t in self.timers.tick():
                ev = {
                    "type": "timer_done",
                    "timer": t,
                    "message": f"{t.get('label', 'Timer')} done.",
                    "source_engine": "timers",
                    "truth": "real",
                }
                events.append(ev)
                self._dispatch(ev)
        except Exception as exc:
            logger.exception("timer check failed: %s", exc)

        return events

    def add_callback(self, cb: EventCallback) -> None:
        """Replace or set the event callback."""
        self._on_event = cb

    # ── Internals ──

    def _loop(self) -> None:
        while not self._stop.wait(self._interval):
            try:
                self.step()
            except Exception as exc:
                logger.exception("scheduler tick failed: %s", exc)

    def _dispatch(self, event: dict[str, Any]) -> None:
        if not self._on_event:
            return
        try:
            self._on_event(event)
        except Exception as exc:
            logger.exception("scheduler callback raised: %s", exc)
