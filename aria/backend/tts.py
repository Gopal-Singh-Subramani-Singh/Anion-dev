"""ARIA TTS layer.

Three providers, selected by ``TTS_PROVIDER``:

- ``browser`` (default): backend just returns text; frontend speaks via
  ``window.speechSynthesis``.
- ``elevenlabs``: backend calls ElevenLabs and returns base64 audio.
- ``say``: macOS ``/usr/bin/say`` fallback; runs in a background thread so the
  WebSocket loop is never blocked.
"""
from __future__ import annotations

import asyncio
import base64
import logging
import platform
import shutil
import subprocess
from dataclasses import dataclass
from typing import Any

import httpx

from .config import Settings, get_settings

log = logging.getLogger("aria.tts")


@dataclass
class TTSResult:
    """Result of synthesizing speech.

    ``mode`` indicates how the frontend should play the audio:

    - ``"browser"``: do nothing, just speak ``text`` with speechSynthesis.
    - ``"audio_b64"``: play the base64 audio in ``audio_b64`` (mp3 by default).
    - ``"local"``: backend already played the audio locally (macOS ``say``).
    """

    mode: str
    text: str
    audio_b64: str | None = None
    mime_type: str | None = None
    note: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "text": self.text,
            "audio_b64": self.audio_b64,
            "mime_type": self.mime_type,
            "note": self.note,
        }


# ── public API ─────────────────────────────────────────────────────────────


async def synthesize(text: str,
                     settings: Settings | None = None) -> TTSResult:
    """Pick a TTS path based on settings and return a :class:`TTSResult`."""
    settings = settings or get_settings()
    text = (text or "").strip()
    if not text:
        return TTSResult(mode="browser", text="")

    provider = (settings.tts_provider or "browser").lower()

    if provider == "elevenlabs":
        if not settings.elevenlabs_api_key:
            log.info("tts elevenlabs: no API key, falling back to browser")
            return TTSResult(mode="browser", text=text,
                             note="ElevenLabs key missing; using browser TTS.")
        try:
            audio_b64, mime = await _elevenlabs_tts(text, settings)
            return TTSResult(mode="audio_b64", text=text,
                             audio_b64=audio_b64, mime_type=mime)
        except Exception as err:
            log.warning("elevenlabs tts failed: %s", err)
            return TTSResult(mode="browser", text=text,
                             note=f"ElevenLabs failed ({err.__class__.__name__}); "
                             f"using browser TTS.")

    if provider == "say":
        if platform.system() != "Darwin" or not shutil.which("say"):
            return TTSResult(mode="browser", text=text,
                             note="`say` is unavailable; using browser TTS.")
        # Fire-and-forget: don't block the WebSocket pipeline.
        asyncio.create_task(_say_local(text))
        return TTSResult(mode="local", text=text,
                         note="Speaking via macOS `say` in the background.")

    # Default: browser
    return TTSResult(mode="browser", text=text)


# ── ElevenLabs ─────────────────────────────────────────────────────────────


async def _elevenlabs_tts(text: str, settings: Settings) -> tuple[str, str]:
    voice_id = settings.elevenlabs_voice_id or "21m00Tcm4TlvDq8ikWAM"  # Rachel default
    url = f"https://api.elevenlabs.io/v1/text-to-speech/{voice_id}"
    headers = {
        "xi-api-key": settings.elevenlabs_api_key,
        "Accept": "audio/mpeg",
        "Content-Type": "application/json",
    }
    payload = {
        "text": text,
        "model_id": "eleven_turbo_v2",
        "voice_settings": {"stability": 0.5, "similarity_boost": 0.75},
    }
    async with httpx.AsyncClient(timeout=httpx.Timeout(30.0)) as client:
        resp = await client.post(url, headers=headers, json=payload)
        resp.raise_for_status()
        audio = resp.content
    return base64.b64encode(audio).decode("ascii"), "audio/mpeg"


# ── macOS `say` ────────────────────────────────────────────────────────────


async def _say_local(text: str) -> None:
    """Run macOS ``say`` without blocking the event loop."""
    try:
        proc = await asyncio.create_subprocess_exec(
            "say", text,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        await proc.wait()
    except Exception as err:  # pragma: no cover - defensive
        log.warning("say failed: %s", err)
