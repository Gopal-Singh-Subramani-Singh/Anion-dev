"""Apple Notes access (AppleScript stubs).

ARIA stores notes in its own SQLite + vault mirror (see ``backend.memory``).
This module is for *Apple Notes* integration — read existing notes from the
Notes.app store, and (optionally) create new ones.

Apple Notes editing/deletion is intentionally **not** supported in v1.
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

log = logging.getLogger("aria.notes")


@dataclass
class NotesResult:
    ok: bool
    message: str
    data: Any = None

    def to_dict(self) -> dict[str, Any]:
        return {"ok": self.ok, "message": self.message, "data": self.data}


def _osascript_available() -> bool:
    return platform.system() == "Darwin" and shutil.which("osascript") is not None


async def _run_osascript(script: str, timeout: float = 8.0) -> tuple[bool, str]:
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
    except Exception as err:  # pragma: no cover
        return False, f"osascript error: {err.__class__.__name__}: {err}"


# ── public API ─────────────────────────────────────────────────────────────


async def list_notes(limit: int = 10,
                     settings: Settings | None = None) -> NotesResult:
    settings = settings or get_settings()
    limit = max(1, min(int(limit or 10), 100))
    if not settings.allow_system_automation or not _osascript_available():
        return NotesResult(
            ok=False,
            message=(
                "Listing Apple Notes requires macOS with ALLOW_SYSTEM_AUTOMATION=true."
            ),
            data={"notes": []},
        )
    script = (
        'tell application "Notes"\n'
        '    set out to ""\n'
        '    set ns to notes\n'
        f'    set n to {limit}\n'
        '    if (count of ns) < n then set n to count of ns\n'
        '    repeat with i from 1 to n\n'
        '        set note_i to item i of ns\n'
        '        set out to out & (name of note_i) & linefeed\n'
        '    end repeat\n'
        '    return out\n'
        'end tell'
    )
    ok, out = await _run_osascript(script, timeout=10.0)
    if not ok:
        return NotesResult(ok=False, message=out, data={"notes": []})
    titles = [line.strip() for line in out.splitlines() if line.strip()]
    return NotesResult(ok=True,
                       message=f"Loaded {len(titles)} Apple Notes title(s).",
                       data={"notes": titles})


async def read_note(query: str,
                    settings: Settings | None = None) -> NotesResult:
    settings = settings or get_settings()
    if not settings.allow_system_automation or not _osascript_available():
        return NotesResult(
            ok=False,
            message=(
                "Reading Apple Notes requires macOS with ALLOW_SYSTEM_AUTOMATION=true."
            ),
            data={"query": query},
        )
    safe = (query or "").replace('"', "'")
    script = (
        f'tell application "Notes"\n'
        f'    try\n'
        f'        set theNote to first note whose name is "{safe}"\n'
        f'        return (name of theNote) & linefeed & (body of theNote)\n'
        f'    on error\n'
        f'        try\n'
        f'            set ns to notes whose name contains "{safe}"\n'
        f'            if (count of ns) > 0 then\n'
        f'                set theNote to item 1 of ns\n'
        f'                return (name of theNote) & linefeed & (body of theNote)\n'
        f'            end if\n'
        f'        end try\n'
        f'        return ""\n'
        f'    end try\n'
        f'end tell'
    )
    ok, out = await _run_osascript(script, timeout=10.0)
    if not ok:
        return NotesResult(ok=False, message=out, data={"query": query})
    if not out.strip():
        return NotesResult(ok=False,
                           message=f"No Apple Note matched \"{query}\".",
                           data={"query": query})
    title, _, body = out.partition("\n")
    return NotesResult(
        ok=True,
        message=f"Read note \"{title}\".",
        data={"title": title.strip(), "body": body.strip()},
    )


async def create_note(title: str, body: str = "",
                      settings: Settings | None = None) -> NotesResult:
    """Create a new Apple Note. Requires ALLOW_SYSTEM_AUTOMATION=true.

    On other hosts, ARIA's own SQLite store still holds the note; this is only
    for syncing into Apple Notes itself.
    """
    settings = settings or get_settings()
    if not settings.allow_system_automation or not _osascript_available():
        return NotesResult(
            ok=False,
            message=(
                f"Creating an Apple Note requires macOS Notes. "
                f"\"{title}\" was kept in ARIA's local store."
            ),
            data={"title": title, "body": body},
        )
    safe_title = (title or "Untitled").replace('"', "'")
    safe_body = body.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
    script = (
        f'tell application "Notes"\n'
        f'    tell account 1\n'
        f'        make new note with properties {{name:"{safe_title}", body:"{safe_body}"}}\n'
        f'    end tell\n'
        f'end tell\n'
        f'return "ok"'
    )
    ok, out = await _run_osascript(script, timeout=10.0)
    if not ok:
        return NotesResult(ok=False, message=out, data={"title": title})
    return NotesResult(ok=True,
                       message=f"Created Apple Note \"{title}\".",
                       data={"title": title})


async def edit_note(*_args: Any, **_kwargs: Any) -> NotesResult:
    return NotesResult(
        ok=False,
        message="Editing Apple Notes is intentionally disabled in ARIA v1.",
    )


async def delete_note(*_args: Any, **_kwargs: Any) -> NotesResult:
    return NotesResult(
        ok=False,
        message="Deleting Apple Notes is intentionally disabled in ARIA v1.",
    )
