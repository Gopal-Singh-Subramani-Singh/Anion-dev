"""Apple Mail access (AppleScript stubs).

ARIA can draft emails locally even without macOS automation. Sending an email
always requires both ALLOW_SYSTEM_AUTOMATION=true AND a confirmation from the
SafetyGate (see backend/safety.py). On non-macOS hosts we return a clearly-
labelled stub so the rest of ARIA keeps working.
"""
from __future__ import annotations

import asyncio
import datetime as _dt
import logging
import platform
import shutil
import subprocess
from dataclasses import dataclass
from typing import Any

from .config import Settings, get_settings

log = logging.getLogger("aria.mail")


@dataclass
class MailResult:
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


async def draft_email(recipient: str, subject: str, purpose: str,
                      settings: Settings | None = None) -> MailResult:
    """Generate a structured draft locally. Never sends mail.

    The actual prose is produced by the LLM in server.py — this function just
    packages whatever was produced into a draft envelope.
    """
    settings = settings or get_settings()
    recipient = (recipient or "").strip()
    subject = (subject or "").strip() or "(no subject)"
    purpose = (purpose or "").strip()
    body = (
        f"Hi,\n\n"
        f"{purpose}\n\n"
        f"Best,\n"
        f"{settings.user_name or 'Me'}\n"
    )
    return MailResult(
        ok=True,
        message=f"Drafted email to {recipient or '(no recipient)'} — \"{subject}\".",
        data={
            "recipient": recipient,
            "subject": subject,
            "purpose": purpose,
            "body": body,
            "drafted_at": _dt.datetime.now().astimezone().isoformat(timespec="seconds"),
        },
    )


async def send_email(recipient: str, subject: str, body: str,
                     settings: Settings | None = None) -> MailResult:
    """Send via Apple Mail. Requires ALLOW_SYSTEM_AUTOMATION=true."""
    settings = settings or get_settings()
    recipient = (recipient or "").strip()
    subject = (subject or "").strip()
    body = body or ""
    if not recipient:
        return MailResult(ok=False, message="Refusing to send: no recipient.")

    if not settings.allow_system_automation:
        return MailResult(
            ok=False,
            message=(
                "Sending email is disabled. Set ALLOW_SYSTEM_AUTOMATION=true to enable. "
                "Draft has been preserved."
            ),
            data={"recipient": recipient, "subject": subject, "body": body},
        )
    if not _osascript_available():
        return MailResult(
            ok=False,
            message=(
                f"Sending email requires macOS Mail. Drafted locally for {recipient}."
            ),
            data={"recipient": recipient, "subject": subject, "body": body},
        )

    safe_to = recipient.replace('"', "'")
    safe_subject = subject.replace('"', "'")
    safe_body = body.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
    script = (
        f'tell application "Mail"\n'
        f'    set theMessage to make new outgoing message with properties '
        f'{{subject:"{safe_subject}", content:"{safe_body}", visible:false}}\n'
        f'    tell theMessage\n'
        f'        make new to recipient at end of to recipients with properties '
        f'{{address:"{safe_to}"}}\n'
        f'        send\n'
        f'    end tell\n'
        f'end tell\n'
        f'return "ok"'
    )
    ok, out = await _run_osascript(script, timeout=15.0)
    if not ok:
        return MailResult(ok=False, message=out, data={"recipient": recipient})
    return MailResult(
        ok=True,
        message=f"Email sent to {recipient}.",
        data={"recipient": recipient, "subject": subject},
    )


async def read_unread_count(settings: Settings | None = None) -> MailResult:
    settings = settings or get_settings()
    if not settings.allow_system_automation:
        return MailResult(
            ok=False,
            message="Mail automation is disabled. Set ALLOW_SYSTEM_AUTOMATION=true.",
            data={"unread": 0},
        )
    if not _osascript_available():
        return MailResult(
            ok=False,
            message="Reading mail counts requires macOS Mail.",
            data={"unread": 0},
        )
    script = 'tell application "Mail" to return unread count of inbox'
    ok, out = await _run_osascript(script, timeout=5.0)
    if not ok:
        return MailResult(ok=False, message=out, data={"unread": 0})
    try:
        n = int(out.strip() or "0")
    except ValueError:
        n = 0
    return MailResult(ok=True, message=f"You have {n} unread message(s).",
                      data={"unread": n})


async def recent_messages(limit: int = 5,
                          settings: Settings | None = None) -> MailResult:
    settings = settings or get_settings()
    limit = max(1, min(int(limit or 5), 50))
    if not settings.allow_system_automation or not _osascript_available():
        return MailResult(
            ok=False,
            message="Listing recent mail requires macOS Mail with automation enabled.",
            data={"messages": []},
        )
    script = (
        'tell application "Mail"\n'
        '    set out to ""\n'
        '    set msgs to messages of inbox\n'
        f'    set n to {limit}\n'
        '    if (count of msgs) < n then set n to count of msgs\n'
        '    repeat with i from 1 to n\n'
        '        set m to item i of msgs\n'
        '        set out to out & (subject of m) & " | " & (sender of m) & linefeed\n'
        '    end repeat\n'
        '    return out\n'
        'end tell'
    )
    ok, out = await _run_osascript(script, timeout=10.0)
    if not ok:
        return MailResult(ok=False, message=out, data={"messages": []})
    msgs = [line.strip() for line in out.splitlines() if line.strip()]
    return MailResult(
        ok=True,
        message=f"Loaded {len(msgs)} recent message(s).",
        data={"messages": msgs},
    )
