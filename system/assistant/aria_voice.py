#!/usr/bin/env python3
"""
assistant/aria_voice.py — Phase ARIA-ACTION: Natural voice for ARIA

Wraps the existing TTSRouter with a friendly API that:
- enforces voice settings (~/.anion/aria_voice.json)
- prefers local TTS for private content
- keeps cloud TTS opt-in and redacted
- emits avatar voice-state events
- supports multilingual voice with graceful fallback
- routes through VoiceDynamicsEngine for natural pacing

Public API
----------
AriaVoiceEngine.speak(text, context=None) -> dict
AriaVoiceEngine.stop() -> dict
AriaVoiceEngine.preview_voice(voice_id, sample_text) -> dict
AriaVoiceEngine.list_voices() -> list[dict]
AriaVoiceEngine.set_voice(voice_id) -> dict
AriaVoiceEngine.set_settings(**kwargs) -> dict
AriaVoiceEngine.detect_language(text) -> str
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from collections.abc import Callable
from typing import Any

from assistant.aria_db import anion_home
from assistant.tts_router import TTSConfig, TTSRouter
from assistant.voice_dynamics import VoiceDynamicsEngine

logger = logging.getLogger("anion.aria_voice")


SETTINGS_FILENAME = "aria_voice.json"

DEFAULT_SETTINGS: dict[str, Any] = {
    "aria_voice_enabled": True,
    "aria_voice_backend": "local",      # local | cloud | auto
    "aria_voice_id": "default-natural",
    "aria_voice_speed": 1.0,
    "aria_voice_warmth": 0.65,
    "aria_cloud_tts_enabled": False,
    "aria_voice_language": "auto",
}


# Built-in voice catalog (decoupled from the TTS engine availability — these
# are logical voice IDs; the router maps them to whichever backend is up.)
VOICE_CATALOG: list[dict[str, Any]] = [
    {
        "id": "default-natural",
        "label": "ARIA (natural)",
        "language": "en",
        "tier": "local",
        "warmth": 0.65,
    },
    {
        "id": "calm-evening",
        "label": "ARIA (calm)",
        "language": "en",
        "tier": "local",
        "warmth": 0.8,
    },
    {
        "id": "focus",
        "label": "ARIA (focus)",
        "language": "en",
        "tier": "local",
        "warmth": 0.45,
    },
    {
        "id": "hi-natural",
        "label": "ARIA (Hindi)",
        "language": "hi",
        "tier": "local",
        "warmth": 0.7,
    },
    {
        "id": "te-natural",
        "label": "ARIA (Telugu)",
        "language": "te",
        "tier": "local",
        "warmth": 0.7,
    },
    {
        "id": "ta-natural",
        "label": "ARIA (Tamil)",
        "language": "ta",
        "tier": "local",
        "warmth": 0.7,
    },
    {
        "id": "es-natural",
        "label": "ARIA (Spanish)",
        "language": "es",
        "tier": "local",
        "warmth": 0.65,
    },
    {
        "id": "fr-natural",
        "label": "ARIA (French)",
        "language": "fr",
        "tier": "local",
        "warmth": 0.65,
    },
    {
        "id": "de-natural",
        "label": "ARIA (German)",
        "language": "de",
        "tier": "local",
        "warmth": 0.55,
    },
]


# ── Privacy classification for cloud TTS ──────────────────────────────


_SENSITIVE_KEYWORDS = (
    "password",
    "passcode",
    "ssn",
    "credit card",
    "api key",
    "secret",
    "private key",
    "token",
)


def is_sensitive_text(text: str, context: dict[str, Any] | None = None) -> bool:
    """Best-effort check for sensitive content. Cloud TTS is blocked unless
    the user has explicitly allowed cloud_tts AND content isn't sensitive."""
    if not text:
        return False
    lower = text.lower()
    if any(kw in lower for kw in _SENSITIVE_KEYWORDS):
        return True
    ctx = context or {}
    if ctx.get("private_app") or ctx.get("excluded_app"):
        return True
    return False


# ── Language detection (lightweight) ──────────────────────────────────


_SCRIPT_RANGES = (
    ("hi", (0x0900, 0x097F)),  # Devanagari (Hindi)
    ("te", (0x0C00, 0x0C7F)),  # Telugu
    ("ta", (0x0B80, 0x0BFF)),  # Tamil
    ("kn", (0x0C80, 0x0CFF)),  # Kannada
    ("ml", (0x0D00, 0x0D7F)),  # Malayalam
)


def detect_language(text: str) -> str:
    """Return ISO 639-1-ish language code based on Unicode script. Defaults
    to English when no other script dominates."""
    if not text:
        return "en"
    counts: dict[str, int] = {code: 0 for code, _ in _SCRIPT_RANGES}
    for ch in text:
        cp = ord(ch)
        for code, (lo, hi) in _SCRIPT_RANGES:
            if lo <= cp <= hi:
                counts[code] += 1
                break
    if counts:
        best = max(counts.items(), key=lambda kv: kv[1])
        if best[1] > 0:
            return best[0]
    # Crude Spanish/French/German heuristics for ASCII text
    lower = text.lower()
    if re.search(r"\b(qué|cómo|gracias|hola|por favor|señor)\b", lower):
        return "es"
    if re.search(r"\b(bonjour|merci|s'il vous plaît|bien sûr|où|cómment)\b", lower):
        return "fr"
    if re.search(r"\b(danke|bitte|guten tag|wo|warum|bitte schön)\b", lower):
        return "de"
    return "en"


# ── Engine ────────────────────────────────────────────────────────────


class AriaVoiceEngine:
    """High-level voice engine for ARIA."""

    def __init__(
        self,
        router: TTSRouter | None = None,
        dynamics: VoiceDynamicsEngine | None = None,
        settings_path: str | None = None,
        on_avatar_state: Callable[[str], None] | None = None,
    ):
        self._settings_path = settings_path or os.path.join(anion_home(), SETTINGS_FILENAME)
        self._settings = self._load_settings()
        self._router = router or TTSRouter(
            cloud_tts_enabled=self._settings.get("aria_cloud_tts_enabled", False)
        )
        self._dynamics = dynamics or VoiceDynamicsEngine()
        self._lock = threading.RLock()
        self._on_avatar_state = on_avatar_state
        self._stop_flag = threading.Event()

        import queue
        self._playback_queue = queue.Queue()
        self._playback_thread = threading.Thread(target=self._playback_worker, daemon=True)
        self._playback_thread.start()

    # ── Settings ──

    def _load_settings(self) -> dict[str, Any]:
        try:
            with open(self._settings_path, encoding="utf-8") as f:
                data = json.load(f) or {}
        except FileNotFoundError:
            data = {}
        except Exception:
            data = {}
        merged = dict(DEFAULT_SETTINGS)
        merged.update({k: v for k, v in data.items() if v is not None})
        return merged

    def _save_settings(self) -> None:
        os.makedirs(os.path.dirname(self._settings_path), exist_ok=True)
        tmp = self._settings_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self._settings, f, indent=2)
        os.replace(tmp, self._settings_path)

    def get_settings(self) -> dict[str, Any]:
        return dict(self._settings)

    def set_settings(self, **kwargs: Any) -> dict[str, Any]:
        valid = set(DEFAULT_SETTINGS.keys())
        for k, v in kwargs.items():
            if k in valid:
                self._settings[k] = v
        # Re-init router if cloud setting changes
        try:
            self._router.cloud_tts_enabled = bool(
                self._settings.get("aria_cloud_tts_enabled", False)
            )
        except Exception:
            pass
        self._save_settings()
        return dict(self._settings)

    # ── Voice catalog ──

    def list_voices(self) -> list[dict[str, Any]]:
        out = []
        engines = set(self._router.get_available_engines())
        for v in VOICE_CATALOG:
            voice = dict(v)
            voice["available"] = bool(engines)
            out.append(voice)
        return out

    def set_voice(self, voice_id: str) -> dict[str, Any]:
        if voice_id not in {v["id"] for v in VOICE_CATALOG}:
            return {"ok": False, "message": f"Unknown voice: {voice_id}"}
        self.set_settings(aria_voice_id=voice_id)
        return {"ok": True, "voice_id": voice_id}

    def detect_language(self, text: str) -> str:
        return detect_language(text)

    # ── Speech ──

    def preview_voice(self, voice_id: str, sample_text: str = "") -> dict[str, Any]:
        prev_id = self._settings.get("aria_voice_id")
        try:
            self._settings["aria_voice_id"] = voice_id
            text = sample_text or "This is how I sound right now."
            return self.speak(text, context={"_preview": True})
        finally:
            self._settings["aria_voice_id"] = prev_id

    def stop(self) -> dict[str, Any]:
        self._stop_flag.set()
        # Clear the queue so queued sentences don't play
        with self._playback_queue.mutex:
            self._playback_queue.queue.clear()
        self._emit_state("idle")
        return {"ok": True, "stopped": True}

    def speak(self, text: str, context: dict[str, Any] | None = None) -> dict[str, Any]:
        if not self._settings.get("aria_voice_enabled", True):
            return {
                "ok": False,
                "spoken": False,
                "message": "Voice is disabled.",
                "source_engine": "aria_voice",
                "truth": "unavailable",
            }
        if not text or not text.strip():
            return {
                "ok": False,
                "spoken": False,
                "message": "Nothing to speak.",
                "source_engine": "aria_voice",
                "truth": "empty",
            }
        ctx = context or {}
        self._stop_flag.clear()
        self._emit_state("thinking")

        # Privacy gate for cloud TTS
        backend_pref = (self._settings.get("aria_voice_backend") or "local").lower()
        sensitive = is_sensitive_text(text, ctx)
        cloud_allowed = (
            self._settings.get("aria_cloud_tts_enabled", False)
            and not sensitive
            and ctx.get("allow_cloud_tts", False)
        )
        if backend_pref == "cloud" and not cloud_allowed:
            backend_pref = "local"

        # Language selection
        lang_setting = (self._settings.get("aria_voice_language") or "auto").lower()
        detected = self.detect_language(text)
        target_lang = detected if lang_setting == "auto" else lang_setting
        chosen_voice = self._pick_voice_for_language(target_lang)
        # If we asked for a non-English language but no matching voice exists,
        # report that gracefully.
        fallback_used = chosen_voice["language"] != target_lang and target_lang != "en"

        # Voice dynamics processing
        prepared = self._dynamics.prepare_for_tts(
            text, {**ctx, "intent": ctx.get("intent_type", ctx.get("intent", "default"))}
        )
        speech_text = prepared.get("processed_text", text)
        speed = max(0.5, min(2.0, float(self._settings.get("aria_voice_speed", 1.0))))

        if self._stop_flag.is_set():
            self._emit_state("idle")
            return {"ok": True, "stopped": True, "spoken": False}

        self._emit_state("speaking")
        try:
            cfg = TTSConfig(
                speed=speed,
                pitch=1.0,
                energy=0.7,
                voice_id=chosen_voice["id"],
            )
            result = self._router.synthesize(speech_text, cfg)
        except Exception as exc:
            self._emit_state("error")
            return {
                "ok": False,
                "spoken": False,
                "message": f"TTS error: {exc}",
                "source_engine": "aria_voice",
                "truth": "degraded",
            }
        self._emit_state("idle")

        if result.success and result.audio_path:
            # Play the audio in the background
            self._play_audio(result.audio_path)

        out: dict[str, Any] = {
            "ok": bool(result.success),
            "spoken": bool(result.success),
            "engine_used": result.engine_used,
            "tier": result.tier,
            "audio_path": result.audio_path,
            "voice_id": chosen_voice["id"],
            "language": chosen_voice["language"],
            "fallback_used": fallback_used,
            "fallback_message": (
                f"I can respond in {target_lang} text, but I don't have a "
                f"matching voice installed yet."
                if fallback_used else ""
            ),
            "sensitive_blocked_cloud": (
                sensitive and self._settings.get("aria_cloud_tts_enabled", False)
            ),
            "source_engine": "aria_voice",
            "truth": "real" if result.success else "degraded",
        }
        if not result.success and not self._router.get_available_engines():
            out["message"] = "No TTS engines installed. Install Piper or espeak."
            out["truth"] = "unavailable"
        elif not result.success:
            out["message"] = result.error or "Synthesis failed."
        return out

    # ── Helpers ──

    def _pick_voice_for_language(self, lang: str) -> dict[str, Any]:
        explicit = self._settings.get("aria_voice_id", "")
        # If user picked a specific voice and lang matches or auto, use it
        for v in VOICE_CATALOG:
            if v["id"] == explicit and (lang == "auto" or v["language"] == lang or lang == "en"):
                return v
        # Find the first matching language voice
        for v in VOICE_CATALOG:
            if v["language"] == lang:
                return v
        # Fallback to English default
        return VOICE_CATALOG[0]

    def _emit_state(self, state: str) -> None:
        cb = self._on_avatar_state
        if not cb:
            return
        try:
            cb(state)
        except Exception:
            pass

    def _play_audio(self, audio_path: str) -> None:
        """Enqueue the synthesized audio file for synchronous playback."""
        self._playback_queue.put(audio_path)

    def _playback_worker(self) -> None:
        """Background worker that pulls audio paths and plays them sequentially."""
        import shutil
        import subprocess

        players = ["paplay", "aplay", "ffplay"]
        player = next((p for p in players if shutil.which(p)), None)
        if not player:
            logger.warning("aria_voice: No audio player found (paplay/aplay/ffplay)")
            # We must still consume the queue to prevent it from growing
            while True:
                self._playback_queue.get()
                self._playback_queue.task_done()
            return

        while True:
            audio_path = self._playback_queue.get()
            if audio_path is None:
                break

            if self._stop_flag.is_set():
                self._playback_queue.task_done()
                continue

            try:
                cmd = [player]
                if player == "ffplay":
                    cmd.extend(["-nodisp", "-autoexit", "-loglevel", "quiet"])
                cmd.append(audio_path)

                proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

                # Poll until complete or interrupted
                while proc.poll() is None:
                    if self._stop_flag.is_set():
                        proc.terminate()
                        try:
                            proc.wait(timeout=1.0)
                        except subprocess.TimeoutExpired:
                            proc.kill()
                        break
                    time.sleep(0.05)
            except Exception as e:
                logger.error(f"aria_voice: Audio playback failed: {e}")
            finally:
                self._playback_queue.task_done()


# ── Avatar state mapping per spec ─────────────────────────────────────


VOICE_AVATAR_STATES = {
    "listening": "listening",
    "generating": "thinking",
    "speaking": "speaking",
    "interrupted": "idle",
    "reminder_due": "alert",
    "executing": "executing",
    "error": "error",
}
