"""Apple Calendar access (AppleScript stubs).

This module exposes a small surface (``list_events``, ``create_event``,
``delete_event``) and uses ``osascript`` on macOS to drive Calendar.app. On
non-macOS hosts, or when AppleScript fails, it returns clearly-labelled stub
results so the rest of ARIA keeps working.

All write operations are gated by :class:`backend.safety.SafetyGate`. This
module never bypasses confirmation — that decision lives in the server.
"""
from __future__ import annotations

import asyncio
import logging
import platform
import shutil
import subprocess
from dataclasses import dataclass
from typing import Any

from .config import Settings, get_settings

log = logging.getLogger("aria.calendar")


@dataclass
class CalendarResult:
    ok: bool
    message: str
    data: Any = None

    def to_dict(self) -> dict[str, Any]:
        return {"ok": self.ok, "message": self.message, "data": self.data}


def _is_macos() -> bool:
    return platform.system() == "Darwin"


def _osascript_available() -> bool:
    return _is_macos() and shutil.which("osascript") is not None


async def _run_osascript(script: str, timeout: float = 8.0) -> tuple[bool, str]:
    """Run an AppleScript snippet, return (ok, stdout_or_error)."""
    if not _osascript_available():
        return False, "AppleScript is unavailable on this host."
    try:
        proc = await asyncio.create_subprocess_exec(
            "osascript", "-e", script,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        try:
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        except asyncio.TimeoutError:
            proc.kill()
            return False, f"osascript timed out after {timeout:.1f}s"
        if proc.returncode != 0:
            return False, (stderr or b"").decode("utf-8", "replace").strip() or "osascript failed"
        return True, (stdout or b"").decode("utf-8", "replace").strip()
    except FileNotFoundError:
        return False, "osascript not installed"
    except Exception as err:  # pragma: no cover - defensive
        return False, f"osascript error: {err.__class__.__name__}: {err}"


# ── public API ──────────────────────────────────────────────────────────────


async def list_events(date_or_range: str = "today",
                      settings: Settings | None = None) -> CalendarResult:
    settings = settings or get_settings()
    if not settings.allow_system_automation:
        return CalendarResult(
            ok=False,
            message="Calendar automation is disabled. Set ALLOW_SYSTEM_AUTOMATION=true.",
            data={"events": [], "range": date_or_range},
        )
    if not _osascript_available():
        return CalendarResult(
            ok=False,
            message=(
                f"Listing calendar events is only supported on macOS with osascript. "
                f"Requested range: {date_or_range}."
            ),
            data={"events": [], "range": date_or_range},
        )

    # Minimal AppleScript: get today's events from the default calendar.
    script = (
        'tell application "Calendar"\n'
        '    set theStart to current date\n'
        '    set hours of theStart to 0\n'
        '    set minutes of theStart to 0\n'
        '    set seconds of theStart to 0\n'
        '    set theEnd to theStart + (1 * days)\n'
        '    set out to ""\n'
        '    repeat with cal in calendars\n'
        '        try\n'
        '            set theEvents to (every event of cal whose start date is greater '
        'than or equal to theStart and start date is less than theEnd)\n'
        '            repeat with e in theEvents\n'
        '                set out to out & (summary of e) & " | " & '
        '(start date of e as string) & linefeed\n'
        '            end repeat\n'
        '        on error\n'
        '        end try\n'
        '    end repeat\n'
        '    return out\n'
        'end tell'
    )
    ok, out = await _run_osascript(script, timeout=12.0)
    if not ok:
        return CalendarResult(ok=False, message=out, data={"range": date_or_range})
    events = [line.strip() for line in out.splitlines() if line.strip()]
    return CalendarResult(
        ok=True,
        message=f"Found {len(events)} event(s) in range {date_or_range}.",
        data={"events": events, "range": date_or_range},
    )


async def create_event(
    title: str,
    date: str,
    start_time: str = "",
    end_time: str = "",
    description: str = "",
    settings: Settings | None = None,
) -> CalendarResult:
    settings = settings or get_settings()
    if not settings.allow_system_automation:
        return CalendarResult(
            ok=False,
            message="Calendar automation is disabled. Set ALLOW_SYSTEM_AUTOMATION=true.",
            data={"title": title, "date": date},
        )
    if not _osascript_available():
        return CalendarResult(
            ok=False,
            message=(
                f"Creating events requires macOS Calendar. Drafted locally: "
                f"\"{title}\" on {date} {start_time}–{end_time}."
            ),
            data={
                "title": title,
                "date": date,
                "start_time": start_time,
                "end_time": end_time,
                "description": description,
            },
        )

    # We don't try to be clever about time parsing — the model has already
    # produced a date and start/end times. Fall back to a best-effort script.
    safe_title = title.replace('"', "'")
    safe_desc = description.replace('"', "'")
    when = f"{date} {start_time}".strip()
    end_when = f"{date} {end_time}".strip() or when
    script = (
        f'set theStart to date "{when}"\n'
        f'set theEnd to date "{end_when}"\n'
        f'tell application "Calendar"\n'
        f'    tell calendar 1\n'
        f'        make new event with properties {{summary:"{safe_title}", '
        f'start date:theStart, end date:theEnd, description:"{safe_desc}"}}\n'
        f'    end tell\n'
        f'end tell\n'
        f'return "ok"'
    )
    ok, out = await _run_osascript(script, timeout=10.0)
    if not ok:
        return CalendarResult(ok=False, message=out, data={"title": title})
    return CalendarResult(
        ok=True,
        message=f"Created calendar event \"{title}\" on {date}.",
        data={"title": title, "date": date},
    )


async def delete_event(title_or_id: str,
                       settings: Settings | None = None) -> CalendarResult:
    settings = settings or get_settings()
    if not settings.allow_system_automation:
        return CalendarResult(
            ok=False,
            message="Calendar automation is disabled. Set ALLOW_SYSTEM_AUTOMATION=true.",
            data={"target": title_or_id},
        )
    if not _osascript_available():
        return CalendarResult(
            ok=False,
            message=(
                f"Deleting events requires macOS Calendar. Cannot delete "
                f"\"{title_or_id}\" on this host."
            ),
            data={"target": title_or_id},
        )

    safe = title_or_id.replace('"', "'")
    script = (
        f'tell application "Calendar"\n'
        f'    set deleted to 0\n'
        f'    repeat with cal in calendars\n'
        f'        try\n'
        f'            set ev to (first event of cal whose summary is "{safe}")\n'
        f'            delete ev\n'
        f'            set deleted to deleted + 1\n'
        f'        on error\n'
        f'        end try\n'
        f'    end repeat\n'
        f'    return (deleted as text)\n'
        f'end tell'
    )
    ok, out = await _run_osascript(script, timeout=10.0)
    if not ok:
        return CalendarResult(ok=False, message=out, data={"target": title_or_id})
    try:
        n = int(out.strip())
    except Exception:
        n = 0
    if n <= 0:
        return CalendarResult(
            ok=False,
            message=f"No event matched \"{title_or_id}\".",
            data={"target": title_or_id, "deleted": 0},
        )
    return CalendarResult(
        ok=True,
        message=f"Deleted {n} event(s) titled \"{title_or_id}\".",
        data={"target": title_or_id, "deleted": n},
    )
