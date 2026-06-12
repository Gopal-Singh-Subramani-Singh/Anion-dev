#!/usr/bin/env python3
"""
assistant/voice_dynamics.py — Phase AVATAR: Advanced Voice Dynamics

Extended voice processing for natural, alive-feeling speech output.
Builds on Phase JΩ's VoiceDynamics with:

- Context-aware voice style selection
- Dynamic pause insertion based on sentence structure
- Pace adjustment for different response types
- Emotional warmth calibration

The voice should feel:
  alive, human, emotionally natural — never robotic.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any


@dataclass
class VoiceStyle:
    """A complete voice style preswhich antigravity
command -v antigravity
ls -l /usr/bin/antigravity /usr/local/bin/antigravity 2>/dev/nullet."""
    name: str
    speed: float = 1.0
    pitch: float = 1.0
    energy: float = 0.7
    warmth: float = 0.5       # 0 = cold/clinical, 1 = warm/friendly
    pause_factor: float = 1.0
    breath_pause_ms: int = 200
    sentence_pause_ms: int = 400

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "speed": self.speed,
            "pitch": self.pitch,
            "energy": self.energy,
            "warmth": self.warmth,
            "pause_factor": self.pause_factor,
            "breath_pause_ms": self.breath_pause_ms,
            "sentence_pause_ms": self.sentence_pause_ms,
        }


# Voice style presets for different intent types
VOICE_STYLES = {
    "greeting": VoiceStyle("greeting", speed=0.94, pitch=1.03, energy=0.7, warmth=0.8, pause_factor=1.1),
    "explanation": VoiceStyle("explanation", speed=0.92, pitch=1.0, energy=0.75, warmth=0.6, pause_factor=1.15),
    "error": VoiceStyle("error", speed=0.90, pitch=0.97, energy=0.8, warmth=0.4, pause_factor=1.2),
    "success": VoiceStyle("success", speed=0.98, pitch=1.02, energy=0.65, warmth=0.7, pause_factor=1.0),
    "command": VoiceStyle("command", speed=1.05, pitch=1.0, energy=0.85, warmth=0.3, pause_factor=0.9),
    "focus": VoiceStyle("focus", speed=0.88, pitch=0.98, energy=0.5, warmth=0.5, pause_factor=1.3),
    "resume": VoiceStyle("resume", speed=0.95, pitch=1.02, energy=0.65, warmth=0.75, pause_factor=1.1),
    "thinking": VoiceStyle("thinking", speed=0.85, pitch=0.97, energy=0.5, warmth=0.5, pause_factor=1.35),
    "dictation": VoiceStyle("dictation", speed=1.0, pitch=1.0, energy=0.7, warmth=0.5, pause_factor=1.0),
    "casual": VoiceStyle("casual", speed=1.0, pitch=1.01, energy=0.6, warmth=0.7, pause_factor=1.05),
    "news": VoiceStyle("news", speed=1.02, pitch=1.0, energy=0.75, warmth=0.5, pause_factor=0.95),
    "game": VoiceStyle("game", speed=1.05, pitch=1.03, energy=0.8, warmth=0.8, pause_factor=0.9),
    "default": VoiceStyle("default", speed=1.0, pitch=1.0, energy=0.7, warmth=0.5, pause_factor=1.0),
}


class VoiceDynamicsEngine:
    """
    Advanced voice dynamics engine for Phase AVATAR.

    Prepares text for natural TTS output with:
    - Contextual voice style selection
    - Dynamic pause insertion
    - Pace adjustment based on content type
    - Emphasis markers for important words
    """

    def prepare_for_tts(self, text: str, context: dict[str, Any]) -> dict[str, Any]:
        """
        Full preparation pipeline for TTS output.

        Returns:
            dict with: processed_text, style, emphasis_words, pauses
        """
        intent = context.get("intent", context.get("intent_type", "default"))
        style = self.choose_voice_style(intent, context)
        processed = self.insert_pauses(text)
        pace_info = self.adjust_pace(processed, intent)

        return {
            "processed_text": pace_info["text"],
            "style": style.to_dict(),
            "emphasis_words": self._detect_emphasis(text),
            "speed": pace_info["speed"],
            "pauses_inserted": pace_info.get("pauses_inserted", 0),
        }

    def choose_voice_style(self, intent_type: str, context: dict[str, Any]) -> VoiceStyle:
        """
        Select voice style based on intent and context.

        Context signals:
        - focus_mode: True → quieter, slower
        - error_count > 0 → careful, measured
        - session_duration > 120min → warmer
        - is_continuation: True → resume warmth
        """
        # Direct intent match
        style = VOICE_STYLES.get(intent_type, VOICE_STYLES["default"])

        # Context adjustments
        if context.get("focus_mode"):
            style = VoiceStyle(
                f"{style.name}_focus",
                speed=style.speed * 0.92,
                pitch=style.pitch * 0.98,
                energy=style.energy * 0.7,
                warmth=style.warmth,
                pause_factor=style.pause_factor * 1.15,
            )

        if context.get("is_continuation"):
            style = VoiceStyle(
                f"{style.name}_resume",
                speed=style.speed,
                pitch=style.pitch * 1.01,
                energy=style.energy,
                warmth=min(1.0, style.warmth + 0.15),
                pause_factor=style.pause_factor,
            )

        session_minutes = context.get("session_duration_minutes", 0)
        if session_minutes > 120:
            # Late session: slightly warmer, gentler
            style = VoiceStyle(
                f"{style.name}_late",
                speed=style.speed * 0.97,
                pitch=style.pitch,
                energy=style.energy * 0.9,
                warmth=min(1.0, style.warmth + 0.1),
                pause_factor=style.pause_factor * 1.05,
            )

        return style

    def insert_pauses(self, text: str) -> str:
        """
        Insert natural breathing pauses into text.

        Uses ellipsis (…) as pause markers.
        Rules:
        - After introductory clauses
        - Before contrasts (but, however)
        - After key file/thread names
        - Natural breath points in long sentences
        """
        result = text

        # Before contrasts
        result = re.sub(
            r"\.\s+(But|However|Instead|Although|Nevertheless|Still)",
            r". … \1",
            result,
        )

        # After "You were working on X" patterns
        result = re.sub(
            r"(You were (?:working on|editing|reviewing) .+?)\.\s",
            r"\1. … ",
            result,
        )

        # After list intros
        result = re.sub(
            r"(Here(?:'s| is| are) .+?:)",
            r"\1 …",
            result,
        )

        # Before important numbers/stats
        result = re.sub(
            r"(approximately|about|roughly|around)\s+(\d+)",
            r"\1 … \2",
            result,
        )

        return result

    def adjust_pace(self, text: str, state: str) -> dict[str, Any]:
        """
        Adjust speaking pace based on content type.

        Returns dict with:
        - text: processed text
        - speed: multiplier
        - pauses_inserted: count
        """
        speed_map = {
            "error": 0.90,
            "explanation": 0.92,
            "thinking": 0.85,
            "greeting": 0.94,
            "resume": 0.95,
            "success": 1.0,
            "command": 1.05,
            "focus": 0.88,
            "news": 1.02,
            "game": 1.05,
            "default": 1.0,
        }

        speed = speed_map.get(state, 1.0)
        pauses = text.count("…")

        return {
            "text": text,
            "speed": speed,
            "pauses_inserted": pauses,
        }

    def _detect_emphasis(self, text: str) -> list[str]:
        """Detect words that should receive vocal emphasis."""
        emphasis_keywords = {
            "error", "failed", "broken", "crash", "critical",
            "success", "complete", "finished", "ready", "done",
            "warning", "important", "urgent", "blocked",
            "snapshot", "restore", "backup", "recovered",
            "thread", "goal", "focus", "new",
        }

        words = re.findall(r"\b\w+\b", text.lower())
        return [w for w in words if w in emphasis_keywords][:5]


# ── Phase ARIA-ACTION: spec-named API ──────────────────────────────────


def prepare_text_for_speech(text: str, context: dict[str, Any] | None = None) -> str:
    """Render text optimised for spoken delivery.

    - Strips markdown (`**`, `*`, `_`, backticks, list bullets).
    - Strips emoji and decorative characters.
    - Inserts breath pauses and shortens long lines.
    """
    return _Module.prepare_text_for_speech(text, context or {})


def choose_style(intent_type: str, context: dict[str, Any] | None = None) -> dict[str, Any]:
    """Spec-named alias around choose_voice_style returning a dict."""
    style = _Module.choose_voice_style(intent_type, context or {})
    return style.to_dict()


def insert_pauses(text: str) -> str:
    return _Module.insert_pauses(text)


def shorten_for_voice(text: str, max_chars: int = 240) -> str:
    """Trim long answers to a tight spoken phrase.

    Heuristic:
    - prefer the first sentence
    - drop parenthetical asides
    - cap at ``max_chars`` with a clean cut on sentence boundary
    """
    if not text:
        return ""
    s = text.strip()
    # Drop simple parentheticals
    s = re.sub(r"\([^()]*\)", "", s)
    # Split on sentence boundary
    parts = re.split(r"(?<=[.!?])\s+", s)
    if not parts:
        return s[:max_chars].strip()
    out = parts[0].strip()
    i = 1
    while i < len(parts) and len(out) + len(parts[i]) + 1 <= max_chars:
        out = out + " " + parts[i].strip()
        i += 1
    return out[:max_chars].strip()


class VoiceDynamics:
    """Spec-named class wrapping ``VoiceDynamicsEngine`` + helpers above."""

    def __init__(self, engine: VoiceDynamicsEngine | None = None):
        self._engine = engine or VoiceDynamicsEngine()

    def prepare_text_for_speech(self, text: str, context: dict[str, Any] | None = None) -> str:
        return prepare_text_for_speech(text, context)

    def choose_style(self, intent_type: str, context: dict[str, Any] | None = None) -> dict[str, Any]:
        return choose_style(intent_type, context)

    def insert_pauses(self, text: str) -> str:
        return self._engine.insert_pauses(text)

    def shorten_for_voice(self, text: str, max_chars: int = 240) -> str:
        return shorten_for_voice(text, max_chars=max_chars)


# Internal helpers shared with module-level functions
class _ModuleHelpers:
    """Module-level helpers used by both VoiceDynamics class and free fns."""

    _MARKDOWN_RE = re.compile(r"(\*\*|__|`+|[*_])")
    _EMOJI_RE = re.compile(
        "["
        "\U0001F300-\U0001FAFF"
        "\U00002600-\U000027BF"
        "\u2700-\u27BF"
        "]+",
        flags=re.UNICODE,
    )
    _BULLET_RE = re.compile(r"^[\s]*[-*•]\s+", re.MULTILINE)
    _ENGINE = VoiceDynamicsEngine()

    @classmethod
    def prepare_text_for_speech(cls, text: str, context: dict[str, Any]) -> str:
        if not text:
            return ""
        s = cls._MARKDOWN_RE.sub("", text)
        s = cls._EMOJI_RE.sub("", s)
        s = cls._BULLET_RE.sub("", s)
        # Collapse whitespace
        s = re.sub(r"\s+", " ", s).strip()
        # Insert pauses
        s = cls._ENGINE.insert_pauses(s)
        # Shorten if intent is "command" or "reminder"
        intent = context.get("intent") or context.get("intent_type") or ""
        if intent in {"reminder", "timer", "command"}:
            s = shorten_for_voice(s, max_chars=160)
        return s

    @classmethod
    def choose_voice_style(cls, intent_type: str, context: dict[str, Any]):
        return cls._ENGINE.choose_voice_style(intent_type, context)

    @classmethod
    def insert_pauses(cls, text: str) -> str:
        return cls._ENGINE.insert_pauses(text)


_Module = _ModuleHelpers
