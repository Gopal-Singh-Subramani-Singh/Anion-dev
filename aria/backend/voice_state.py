"""Backend-side voice state tracking.

The frontend orb is the source of truth for visual state, but the backend
keeps a parallel record so it can:
- emit ``{"type": "state", "state": "thinking"}`` messages,
- avoid double-speaking,
- expose state via ``/health``.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from time import time
from typing import Any, Literal

VoiceState = Literal["idle", "listening", "thinking", "speaking", "error"]
_VALID: tuple[VoiceState, ...] = ("idle", "listening", "thinking", "speaking", "error")


@dataclass
class VoiceStateStore:
    state: VoiceState = "idle"
    since: float = field(default_factory=time)
    last_user_text: str = ""
    last_assistant_text: str = ""
    last_error: str | None = None
    _lock: asyncio.Lock = field(default_factory=asyncio.Lock, repr=False)

    async def set(self, state: VoiceState, *,
                  user_text: str | None = None,
                  assistant_text: str | None = None,
                  error: str | None = None) -> None:
        if state not in _VALID:
            raise ValueError(f"invalid voice state: {state!r}")
        async with self._lock:
            self.state = state
            self.since = time()
            if user_text is not None:
                self.last_user_text = user_text
            if assistant_text is not None:
                self.last_assistant_text = assistant_text
            if state == "error":
                self.last_error = error or "(unknown)"
            else:
                self.last_error = None

    def snapshot(self) -> dict[str, Any]:
        return {
            "state": self.state,
            "since": self.since,
            "last_user_text": self.last_user_text,
            "last_assistant_text": self.last_assistant_text,
            "last_error": self.last_error,
        }


_STORE: VoiceStateStore | None = None


def get_voice_state() -> VoiceStateStore:
    global _STORE
    if _STORE is None:
        _STORE = VoiceStateStore()
    return _STORE
