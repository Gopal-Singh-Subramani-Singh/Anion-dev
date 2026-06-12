#!/usr/bin/env python3
"""
assistant/aria_notifier.py — Phase ARIA-ACTION: Visible-alert side-effect

This is the missing surface that turns ARIA's reminder/timer events into
something the user actually perceives. It is the canonical
``on_event`` callback for :class:`assistant.aria_scheduler.AriaScheduler`.

Responsibilities (all best-effort, never raises):

1. Desktop notification via ``notify-send`` (same channel
   ``anion_ct.py`` / ``anion_agentd.py`` already use).
2. Audible chime via ``canberra-gtk-play`` /
   ``paplay`` / terminal bell, in that order.
3. Voice announcement via :class:`assistant.aria_voice.AriaVoiceEngine`
   when available.
4. A bounded in-memory queue of recent events that the HTTP bridge /
   UI aggregator can poll and clear, so the Ambient Bar and Companion
   surfaces can light up.
5. Persistence into ``action_history`` so the Brain page sees the
   pulse.

Public API
----------
AriaNotifier(voice=None, max_events=50, suppress_audio=False)
    .__call__(event)              # AriaScheduler-compatible callback
    .recent_events(limit=20)      # snapshot for UI
    .pop_events(limit=20)         # poll-and-clear for UI
    .clear()                      # reset queue
    .stats                        # dict of cumulative counts

The notifier is intentionally dependency-light so it works even when
``notify-send`` or any audio backend is missing — every external command
is wrapped in a try/except and missing tools just turn that surface into
a no-op.
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import threading
import time
from collections import deque
from collections.abc import Callable
from typing import Any

logger = logging.getLogger("anion.aria_notifier")


# ── Constants ─────────────────────────────────────────────────────────


# Freedesktop sound theme IDs (canberra-gtk-play -i ...). We pick a
# friendly tone for "done" events and a softer one for reminders.
_SOUND_TIMER_DONE = "complete"
_SOUND_REMINDER = "message-new-instant"

# notify-send urgency; "normal" surfaces for ~5s on most DEs.
_URGENCY = "normal"

# Display name shown in the notification.
_APP_NAME = "AnionOS — ARIA"


# ── Helpers ───────────────────────────────────────────────────────────


def _have(cmd: str) -> bool:
    """Return True if ``cmd`` is on PATH."""
    return shutil.which(cmd) is not None


def _run_quiet(argv: list[str], timeout: float = 3.0) -> bool:
    """Best-effort fire-and-forget exec. Returns True on success."""
    try:
        # We DO want to wait briefly so the notification daemon has the
        # message before we return — the timeout caps that wait.
        proc = subprocess.Popen(
            argv,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            proc.wait(timeout=timeout)
            return proc.returncode == 0
        except subprocess.TimeoutExpired:
            # Don't leave it hanging — but a slow dbus daemon shouldn't
            # be considered a hard failure.
            try:
                proc.kill()
            except Exception:
                pass
            return True
    except Exception as exc:  # pragma: no cover — defensive
        logger.debug("notifier exec failed: %s -> %s", argv, exc)
        return False


def _format_event(event: dict[str, Any]) -> dict[str, str]:
    """Build (title, body, sound_id, voice_text) for a scheduler event."""
    kind = event.get("type", "")
    if kind == "timer_done":
        timer = event.get("timer") or {}
        label = timer.get("label", "Timer") or "Timer"
        body = f"{label} done." if label.lower() != "timer" else "Timer done."
        title = "Timer"
        voice_text = body
        sound = _SOUND_TIMER_DONE
    elif kind == "reminder_due":
        rem = event.get("reminder") or {}
        text = (rem.get("text") or "Reminder").strip()
        # Voice should be terse ("Laundry."), not preachy.
        voice_text = f"{text}." if not text.endswith(".") else text
        title = "Reminder"
        body = text
        sound = _SOUND_REMINDER
    else:
        title = "ARIA"
        body = event.get("message") or ""
        voice_text = body
        sound = _SOUND_REMINDER
    return {
        "title": title,
        "body": body,
        "voice_text": voice_text,
        "sound": sound,
    }


# ── Notifier ──────────────────────────────────────────────────────────


class AriaNotifier:
    """Render ARIA scheduler events as desktop notifications + sound + voice.

    Instances are callable (``notifier(event)``) so they can be used
    directly as :class:`assistant.aria_scheduler.AriaScheduler`'s
    ``on_event`` argument.
    """

    def __init__(
        self,
        voice: Any = None,
        max_events: int = 50,
        suppress_audio: bool = False,
        notify_cmd: Callable[[list[str]], bool] | None = None,
    ):
        self.voice = voice
        self._max_events = max(1, int(max_events))
        self._suppress_audio = bool(suppress_audio) or os.environ.get(
            "ANION_ARIA_SILENT"
        ) == "1"
        # Allow tests to inject a fake exec without touching subprocess.
        self._exec = notify_cmd or _run_quiet
        self._lock = threading.RLock()
        self._events: deque[dict[str, Any]] = deque(maxlen=self._max_events)
        self._stats: dict[str, int] = {
            "events_total": 0,
            "timer_done": 0,
            "reminder_due": 0,
            "notify_send_ok": 0,
            "notify_send_fail": 0,
            "sound_ok": 0,
            "sound_fail": 0,
            "voice_ok": 0,
            "voice_fail": 0,
        }

    # ── Public surface ──

    def __call__(self, event: dict[str, Any]) -> dict[str, Any]:
        """AriaScheduler callback. Always returns a payload, never raises."""
        try:
            return self.handle(event)
        except Exception as exc:  # pragma: no cover — defensive
            logger.exception("aria_notifier handle failed: %s", exc)
            return {"ok": False, "error": str(exc)}

    def handle(self, event: dict[str, Any]) -> dict[str, Any]:
        """Render a single event."""
        if not isinstance(event, dict):
            return {"ok": False, "error": "event must be a dict"}

        formatted = _format_event(event)
        rendered = {
            "title": formatted["title"],
            "body": formatted["body"],
            "voice_text": formatted["voice_text"],
            "type": event.get("type", ""),
            "fired_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "raw": event,
            "channels": {
                "notify_send": False,
                "sound": False,
                "voice": False,
            },
        }

        with self._lock:
            self._stats["events_total"] += 1
            if event.get("type") == "timer_done":
                self._stats["timer_done"] += 1
            elif event.get("type") == "reminder_due":
                self._stats["reminder_due"] += 1

        # 1. Desktop notification
        rendered["channels"]["notify_send"] = self._notify_send(
            formatted["title"], formatted["body"]
        )
        # 2. Sound chime (skipped under suppress_audio / no DISPLAY)
        if not self._suppress_audio:
            rendered["channels"]["sound"] = self._play_sound(formatted["sound"])
        # 3. Voice announcement
        rendered["channels"]["voice"] = self._speak(formatted["voice_text"])
        # 4. Action-history pulse (best-effort; reuses the aria_db log)
        self._log_history(event, rendered)
        # 5. Append to in-memory queue for UI polling
        with self._lock:
            self._events.append(rendered)
        return rendered

    def recent_events(self, limit: int = 20) -> list[dict[str, Any]]:
        """Return up to ``limit`` most-recent events without consuming."""
        limit = max(1, min(int(limit), self._max_events))
        with self._lock:
            return list(self._events)[-limit:]

    def pop_events(self, limit: int = 20) -> list[dict[str, Any]]:
        """Return events and remove them from the queue (UI poll)."""
        limit = max(1, min(int(limit), self._max_events))
        with self._lock:
            n = min(limit, len(self._events))
            out = [self._events.popleft() for _ in range(n)]
        return out

    def clear(self) -> None:
        with self._lock:
            self._events.clear()

    @property
    def stats(self) -> dict[str, int]:
        with self._lock:
            return dict(self._stats)

    # ── Channels ──

    def _notify_send(self, title: str, body: str) -> bool:
        if not _have("notify-send"):
            return False
        argv = [
            "notify-send",
            f"--app-name={_APP_NAME}",
            f"--urgency={_URGENCY}",
            "--icon=alarm-symbolic",
            title,
            body,
        ]
        ok = bool(self._exec(argv))
        with self._lock:
            self._stats["notify_send_ok" if ok else "notify_send_fail"] += 1
        return ok

    def _play_sound(self, sound_id: str) -> bool:
        # Prefer canberra-gtk-play (FDO sound theme), then paplay with the
        # bundled freedesktop sample, then terminal bell as a last resort.
        attempts: list[list[str]] = []
        if _have("canberra-gtk-play"):
            attempts.append(["canberra-gtk-play", "-i", sound_id])
        # Common location of FDO sound theme samples on Debian/Ubuntu.
        wav = (
            f"/usr/share/sounds/freedesktop/stereo/{sound_id}.oga"
            if sound_id
            else None
        )
        if wav and os.path.exists(wav) and _have("paplay"):
            attempts.append(["paplay", wav])
        for argv in attempts:
            if self._exec(argv, timeout=2.0):  # type: ignore[call-arg]
                with self._lock:
                    self._stats["sound_ok"] += 1
                return True
        # Terminal bell — works in many TTYs / terminals.
        try:
            print("\a", end="", flush=True)
        except Exception:
            pass
        with self._lock:
            self._stats["sound_fail"] += 1
        return False

    def _speak(self, text: str) -> bool:
        if not text or not self.voice:
            return False
        try:
            res = self.voice.speak(text, context={"intent_type": "alert"})
        except Exception as exc:
            logger.debug("aria voice speak failed: %s", exc)
            with self._lock:
                self._stats["voice_fail"] += 1
            return False
        ok = bool(res.get("ok") if isinstance(res, dict) else res)
        with self._lock:
            self._stats["voice_ok" if ok else "voice_fail"] += 1
        return ok

    def _log_history(self, event: dict[str, Any], rendered: dict[str, Any]) -> None:
        try:
            from assistant.aria_db import log_action

            log_action(
                action_type="reminder" if event.get("type") == "reminder_due" else "timer",
                risk="low",
                ok=True,
                message=rendered["body"][:500],
                metadata={
                    "event_type": event.get("type", ""),
                    "channels": rendered["channels"],
                },
            )
        except Exception as exc:  # pragma: no cover — defensive
            logger.debug("aria_notifier history log failed: %s", exc)


# Convenience factory used by the orchestrator (keeps wiring testable).
def build_default_notifier(voice: Any = None) -> AriaNotifier:
    """Create a notifier with the standard production wiring."""
    suppress = os.environ.get("ANION_ARIA_SILENT") == "1"
    return AriaNotifier(voice=voice, suppress_audio=suppress)
