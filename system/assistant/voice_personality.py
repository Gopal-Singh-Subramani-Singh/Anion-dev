#!/usr/bin/env python3
"""
assistant/voice_personality.py — Phase JΩ: Voice Dynamics & Emotional Modulation

Controls the personality, pacing, and emotional tone of Anion's voice output.
The voice must feel: alive, human, emotionally natural — never robotic.

Implements:
- VoiceDynamics: pacing variation, breathing pauses, keyword emphasis
- Emotional modulation based on context (error, success, focus, etc.)
- Natural conversational rhythm
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum
from typing import Any, Dict, List, Optional, Tuple


class EmotionalTone(Enum):
    """Emotional modulation states for voice output."""
    NEUTRAL = "neutral"
    FOCUSED = "focused"        # Error explanation — calm and precise
    WARM = "warm"              # Resume flow — warm continuity
    SERIOUS = "serious"        # Resource warning — concise/serious
    SATISFIED = "satisfied"    # Success — understated satisfaction
    QUIET = "quiet"            # Deep focus detected — quieter/slower
    CAREFUL = "careful"        # Restore operations — cautious
    SUBTLE = "subtle"          # Suggestions — gentle nudge
    GREETING = "greeting"      # Session start — warm continuity


# Context → Emotional Tone mapping
CONTEXT_TONE_MAP = {
    "error": EmotionalTone.FOCUSED,
    "error_explanation": EmotionalTone.FOCUSED,
    "resume": EmotionalTone.WARM,
    "continue": EmotionalTone.WARM,
    "resource_warning": EmotionalTone.SERIOUS,
    "resource_alert": EmotionalTone.SERIOUS,
    "success": EmotionalTone.SATISFIED,
    "completion": EmotionalTone.SATISFIED,
    "deep_focus": EmotionalTone.QUIET,
    "restore": EmotionalTone.CAREFUL,
    "cleanup": EmotionalTone.CAREFUL,
    "suggestion": EmotionalTone.SUBTLE,
    "thinking": EmotionalTone.QUIET,
    "greeting": EmotionalTone.GREETING,
}


@dataclass
class VoiceConfig:
    """Voice configuration for TTS rendering."""
    speed: float = 1.0          # 0.8 = slower, 1.2 = faster
    pitch: float = 1.0          # pitch adjustment
    energy: float = 0.7         # 0.0 = whisper, 1.0 = full
    pause_factor: float = 1.0   # multiplier for pause lengths
    emphasis_words: List[str] = None

    def __post_init__(self):
        if self.emphasis_words is None:
            self.emphasis_words = []

    def to_dict(self) -> Dict[str, Any]:
        return {
            "speed": self.speed,
            "pitch": self.pitch,
            "energy": self.energy,
            "pause_factor": self.pause_factor,
            "emphasis_words": self.emphasis_words,
        }


# Tone → Voice Config presets
TONE_CONFIGS = {
    EmotionalTone.NEUTRAL: VoiceConfig(speed=1.0, pitch=1.0, energy=0.7, pause_factor=1.0),
    EmotionalTone.FOCUSED: VoiceConfig(speed=0.95, pitch=0.98, energy=0.8, pause_factor=1.1),
    EmotionalTone.WARM: VoiceConfig(speed=0.95, pitch=1.02, energy=0.65, pause_factor=1.15),
    EmotionalTone.SERIOUS: VoiceConfig(speed=1.05, pitch=0.96, energy=0.85, pause_factor=0.9),
    EmotionalTone.SATISFIED: VoiceConfig(speed=0.98, pitch=1.01, energy=0.6, pause_factor=1.1),
    EmotionalTone.QUIET: VoiceConfig(speed=0.88, pitch=0.97, energy=0.5, pause_factor=1.3),
    EmotionalTone.CAREFUL: VoiceConfig(speed=0.92, pitch=0.99, energy=0.65, pause_factor=1.2),
    EmotionalTone.SUBTLE: VoiceConfig(speed=0.96, pitch=1.0, energy=0.55, pause_factor=1.15),
    EmotionalTone.GREETING: VoiceConfig(speed=0.94, pitch=1.03, energy=0.7, pause_factor=1.1),
}


class VoiceDynamics:
    """
    Processes text for natural-sounding voice output.
    
    Applies:
    - Natural pause insertion (breathing pauses, sentence rhythm)
    - Pacing variation based on intent type
    - Keyword emphasis detection
    - Emotional modulation
    """

    # Patterns where natural pauses should be inserted
    _PAUSE_PATTERNS = [
        # After "You were working on X" — add contemplative pause
        (re.compile(r"(You were working on .+?)\.\s"), r"\1… "),
        # Before "earlier today" / "yesterday"
        (re.compile(r"(\w+)\s+(earlier today|yesterday|last night|this morning)"), r"\1… \2"),
        # After lists or enumerations
        (re.compile(r"(First|Second|Third|Also|Additionally),"), r"\1, "),
        # Before contrasts
        (re.compile(r"\.\s+(But|However|Instead|Although)"), r". … \1"),
        # After thread/file names
        (re.compile(r"(semantic[- ]filesystem|assistant[- ]grounding|neural[- ]atlas|model[- ]hub)"),
         r"\1"),
    ]

    # Words that should receive emphasis in certain contexts
    _EMPHASIS_KEYWORDS = {
        "error", "failing", "failed", "broken", "crash",
        "success", "complete", "finished", "ready",
        "warning", "critical", "high",
        "snapshot", "restore", "backup",
        "thread", "goal", "blocker",
    }

    def apply_emotion(self, text: str, context: Dict[str, Any]) -> Tuple[str, VoiceConfig]:
        """
        Apply emotional modulation to text based on context.
        
        Returns the processed text and voice configuration.
        """
        # Determine emotional tone from context
        intent = context.get("intent", "")
        situation = context.get("situation", "")
        tone_key = intent or situation

        tone = CONTEXT_TONE_MAP.get(tone_key, EmotionalTone.NEUTRAL)
        config = VoiceConfig(**TONE_CONFIGS[tone].__dict__)

        # Apply text processing
        processed = self.insert_natural_pauses(text)
        config.emphasis_words = self.detect_emphasis_words(text, context)

        return processed, config

    def insert_natural_pauses(self, text: str) -> str:
        """
        Insert natural breathing pauses into text.
        
        Uses ellipsis (…) as pause markers for TTS engines.
        """
        result = text

        for pattern, replacement in self._PAUSE_PATTERNS:
            result = pattern.sub(replacement, result)

        # Add slight pause after long clauses (>40 chars before a comma)
        result = re.sub(
            r"(\w{40,}),\s",
            r"\1, … ",
            result
        )

        return result

    def adjust_pacing(self, text: str, intent_type: str) -> Tuple[str, float]:
        """
        Adjust pacing based on the type of content being spoken.
        
        Returns the text and a speed multiplier.
        """
        speed = 1.0

        if intent_type in ("error", "error_explanation"):
            speed = 0.92  # Slow down for errors — let user absorb
        elif intent_type in ("suggestion", "nudge"):
            speed = 0.96  # Slightly slower for suggestions
        elif intent_type in ("greeting", "resume"):
            speed = 0.94  # Warm, unhurried
        elif intent_type in ("status", "info"):
            speed = 1.02  # Slightly faster for routine info
        elif intent_type in ("thinking", "processing"):
            speed = 0.85  # Thoughtful pace
        elif intent_type == "completion":
            speed = 1.0   # Normal — understated

        return text, speed

    def detect_emphasis_words(self, text: str, context: Dict[str, Any]) -> List[str]:
        """Detect words that should receive vocal emphasis."""
        words = text.lower().split()
        emphasis = []

        for word in words:
            clean = re.sub(r"[^\w]", "", word)
            if clean in self._EMPHASIS_KEYWORDS:
                emphasis.append(clean)

        # Also emphasize thread/goal names from context
        active_thread = context.get("active_thread", "")
        if active_thread and active_thread.lower() in text.lower():
            emphasis.append(active_thread)

        return emphasis[:5]  # Max 5 emphasis points

    def format_for_speech(self, text: str, context: Dict[str, Any]) -> Dict[str, Any]:
        """
        Full voice processing pipeline.
        
        Returns a dict with:
        - processed_text: text with natural pauses
        - voice_config: emotional/pacing configuration
        - ssml_hints: optional SSML markup for compatible TTS engines
        """
        processed, config = self.apply_emotion(text, context)
        _, speed = self.adjust_pacing(processed, context.get("intent", ""))
        config.speed = speed

        return {
            "processed_text": processed,
            "voice_config": config.to_dict(),
            "tone": CONTEXT_TONE_MAP.get(
                context.get("intent", ""), EmotionalTone.NEUTRAL
            ).value,
        }
