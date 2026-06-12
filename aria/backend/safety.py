"""ARIA safety / confirmation layer.

Some actions are destructive, irreversible, or reach out to external systems
(email, calendar, file deletion, shell commands). These must not run until the
user has explicitly confirmed. This module implements:

- A whitelist of action names that ALWAYS require confirmation.
- A small in-memory store of pending actions keyed by conversation id.
- Heuristics for detecting affirmative / negative confirmation in free text.
"""
from __future__ import annotations

import re
import time
import uuid
from dataclasses import dataclass, field
from threading import RLock
from typing import Any

from .actions import ParsedAction
from .config import Settings, get_settings

# Actions that must always be confirmed before execution, regardless of
# REQUIRE_CONFIRMATION (which defaults to True).
ALWAYS_CONFIRM: frozenset[str] = frozenset(
    {
        "SEND_EMAIL",
        "DELETE_NOTE",
        "DELETE_EVENT",
        "CREATE_EVENT",        # external calendar write
        "OPEN_APP",            # touches the OS
        "PLAY_MUSIC",          # touches Music.app
        "STOP_MUSIC",
    }
)


# Actions that SHOULD be auto-allowed even when REQUIRE_CONFIRMATION=true.
# These are read-only or local-only and never destructive.
AUTO_ALLOW: frozenset[str] = frozenset(
    {
        "REMEMBER",
        "RECALL",
        "ADD_TASK",
        "COMPLETE_TASK",
        "LIST_TASKS",
        "CREATE_NOTE",
        "READ_NOTE",
        "BRIEFING",
        "LIST_EVENTS",
        "DRAFT_EMAIL",
        "RESEARCH",
        "BROWSE",
        "RUN_SKILL",
        "VISION_SCREEN",
        "DISPATCH",
    }
)


_AFFIRM_RE = re.compile(
    r"\b(yes|yep|yeah|yup|sure|please|ok(?:ay)?|do it|go ahead|confirm(?:ed)?|"
    r"that's right|correct|sounds good|proceed|approved|send it|do that)\b",
    re.IGNORECASE,
)
_DENY_RE = re.compile(
    r"\b(no|nope|don'?t|do not|cancel|stop|abort|nevermind|never mind|"
    r"hold on|wait|not now)\b",
    re.IGNORECASE,
)


@dataclass
class PendingAction:
    id: str
    action: ParsedAction
    conversation_id: str
    reason: str
    created_at: float = field(default_factory=time.time)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "action": self.action.to_dict(),
            "conversation_id": self.conversation_id,
            "reason": self.reason,
            "created_at": self.created_at,
        }


class SafetyGate:
    """Decides whether an action runs immediately or needs confirmation."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self._lock = RLock()
        self._pending: dict[str, PendingAction] = {}  # by conversation_id

    # ── decision ────────────────────────────────────────────────────────────

    def needs_confirmation(self, action: ParsedAction) -> tuple[bool, str]:
        """Return (needs_confirmation, reason)."""
        name = action.name.upper()

        if name in ALWAYS_CONFIRM:
            return True, f"{name} is destructive or external."

        if name == "RUN_SKILL" and not self.settings.allow_shell_commands:
            # Skills are gated separately (skills.py), but flag them as
            # confirm-required when shell commands are disabled and the skill
            # name suggests system mutation.
            brief = (action.arg(1) or "").lower()
            if any(w in brief for w in ("delete", "remove", "uninstall", "drop")):
                return True, "Skill brief mentions destructive intent."

        if not self.settings.require_confirmation:
            return False, "REQUIRE_CONFIRMATION=false in settings."

        if name in AUTO_ALLOW:
            return False, "Read-only or local-only action."

        # Unknown/new action: be conservative.
        return True, "Action is not in the auto-allow list."

    # ── pending store ───────────────────────────────────────────────────────

    def remember(self, action: ParsedAction, conversation_id: str,
                 reason: str = "") -> PendingAction:
        pending = PendingAction(
            id=uuid.uuid4().hex[:12],
            action=action,
            conversation_id=conversation_id or "default",
            reason=reason or "confirmation required",
        )
        with self._lock:
            self._pending[pending.conversation_id] = pending
        return pending

    def get_pending(self, conversation_id: str) -> PendingAction | None:
        with self._lock:
            return self._pending.get(conversation_id or "default")

    def clear_pending(self, conversation_id: str) -> PendingAction | None:
        with self._lock:
            return self._pending.pop(conversation_id or "default", None)

    # ── confirmation parsing ───────────────────────────────────────────────

    @staticmethod
    def is_affirmation(text: str) -> bool:
        if not text:
            return False
        return bool(_AFFIRM_RE.search(text))

    @staticmethod
    def is_denial(text: str) -> bool:
        if not text:
            return False
        return bool(_DENY_RE.search(text))

    @staticmethod
    def confirmation_prompt(action: ParsedAction) -> str:
        """Human-readable confirmation question for an action."""
        name = action.name.upper()
        if name == "SEND_EMAIL":
            recipient = action.arg(0, "(no recipient)")
            subject = action.arg(1, "(no subject)")
            return (
                f"You're about to send an email to {recipient} with subject "
                f"\"{subject}\". Should I send it?"
            )
        if name == "DELETE_NOTE":
            return (
                f"You're about to delete the note \"{action.arg(0, '(unknown)')}\". "
                "Confirm?"
            )
        if name == "DELETE_EVENT":
            return (
                f"You're about to delete the calendar event \"{action.arg(0, '(unknown)')}\". "
                "Confirm?"
            )
        if name == "CREATE_EVENT":
            title = action.arg(0, "(untitled)")
            date = action.arg(1, "(no date)")
            return f"Create a calendar event \"{title}\" on {date}?"
        if name == "OPEN_APP":
            return f"Open the app \"{action.arg(0, '(unknown)')}\"?"
        if name == "PLAY_MUSIC":
            q = action.arg(0, "")
            return f"Play music{(' for ' + q) if q else ''}?"
        if name == "STOP_MUSIC":
            return "Stop the music?"
        return f"Run {name}?"


# Module-level singleton.
_GATE: SafetyGate | None = None


def get_safety_gate() -> SafetyGate:
    global _GATE
    if _GATE is None:
        _GATE = SafetyGate()
    return _GATE


def reset_safety_gate() -> None:
    """Test helper: clear cached gate."""
    global _GATE
    _GATE = None
