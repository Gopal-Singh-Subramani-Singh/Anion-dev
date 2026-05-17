#!/usr/bin/env python3
"""
assistant/live_voice.py — Phase JΩ: Live Voice System

The primary voice interaction layer for Anion's Live Companion.
Manages wake/summon, voice mode, dictation, and interrupt flows.

Hotkeys:
  Super+Space       → summon assistant (text mode)
  Super+Shift+Space → voice mode
  Esc               → interrupt/cancel

The voice system feels: alive, aware, calm, intelligent.
It is NOT a chatbot — it is the voice and consciousness of Anion.
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Dict, List, Optional

from .voice_pipeline import VoicePipeline, VoiceMode
from .voice_personality import VoiceDynamics, EmotionalTone
from .tts_router import TTSRouter

logger = logging.getLogger("anion.live_voice")


class CompanionMode(Enum):
    """The assistant's current interaction mode."""
    DORMANT = "dormant"        # Not active — waiting for summon
    LISTENING = "listening"     # Listening for voice input
    THINKING = "thinking"       # Processing user request
    SPEAKING = "speaking"       # Delivering response via TTS
    DICTATING = "dictating"     # Continuous dictation mode
    AMBIENT = "ambient"         # Background awareness — no active interaction


@dataclass
class LiveVoiceState:
    """Full state of the live voice system."""
    mode: CompanionMode = CompanionMode.DORMANT
    is_active: bool = False
    last_interaction: float = 0.0
    conversation_turns: int = 0
    current_utterance: str = ""
    voice_available: bool = False
    tts_engines: List[str] = field(default_factory=list)
    emotional_tone: str = "neutral"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "mode": self.mode.value,
            "is_active": self.is_active,
            "last_interaction": self.last_interaction,
            "conversation_turns": self.conversation_turns,
            "current_utterance": self.current_utterance,
            "voice_available": self.voice_available,
            "tts_engines": self.tts_engines,
            "emotional_tone": self.emotional_tone,
        }


class LiveVoiceSystem:
    """
    The Live Voice interaction system for Anion.
    
    This is the experiential layer — the moment the user hears Anion,
    they should feel they are interacting with an intelligent presence.
    
    Features:
    - Push-to-talk and hotkey summon
    - Voice interruption at any point
    - Emotional modulation based on context
    - Dictation with preview and rewrite
    - Ambient awareness (background bulletins)
    """

    def __init__(self):
        self.pipeline = VoicePipeline()
        self.dynamics = VoiceDynamics()
        self.state = LiveVoiceState()
        self._lock = threading.Lock()
        self._interrupt_event = threading.Event()

        # Check voice availability
        self.state.tts_engines = self.pipeline.tts.get_available_engines()
        self.state.voice_available = len(self.state.tts_engines) > 0

    def summon(self, mode: str = "text") -> Dict[str, Any]:
        """
        Summon the assistant.
        
        mode:
          "text" → text interaction (Super+Space)
          "voice" → voice mode (Super+Shift+Space)
        """
        with self._lock:
            if mode == "voice" and self.state.voice_available:
                self.state.mode = CompanionMode.LISTENING
                self.state.is_active = True
                self.pipeline.start_listening()
            else:
                self.state.mode = CompanionMode.AMBIENT
                self.state.is_active = True

            self.state.last_interaction = time.time()

        return self.state.to_dict()

    def dismiss(self) -> Dict[str, Any]:
        """Dismiss the assistant back to dormant/ambient."""
        with self._lock:
            self.state.mode = CompanionMode.DORMANT
            self.state.is_active = False
            self.state.current_utterance = ""
        self.pipeline.interrupt()
        return self.state.to_dict()

    def interrupt(self) -> Dict[str, Any]:
        """
        Immediately interrupt all activity.
        
        - Stops speaking
        - Stops listening
        - Cancels processing
        """
        self._interrupt_event.set()
        self.pipeline.interrupt()

        with self._lock:
            self.state.mode = CompanionMode.AMBIENT
            self.state.current_utterance = ""

        return self.state.to_dict()

    def speak_response(self, text: str, context: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """
        Speak a response to the user with emotional modulation.
        
        The response is processed through voice dynamics for natural pacing
        before being synthesized.
        """
        context = context or {}
        self._interrupt_event.clear()

        with self._lock:
            self.state.mode = CompanionMode.SPEAKING
            self.state.current_utterance = text
            self.state.conversation_turns += 1
            self.state.last_interaction = time.time()

        # Determine emotional tone
        intent = context.get("intent", "")
        voice_data = self.dynamics.format_for_speech(text, context)
        self.state.emotional_tone = voice_data.get("tone", "neutral")

        # Synthesize and play
        result = self.pipeline.speak(text, context)

        with self._lock:
            self.state.mode = CompanionMode.AMBIENT
            self.state.current_utterance = ""

        return {
            "state": self.state.to_dict(),
            "tts_result": result.to_dict(),
            "voice_data": voice_data,
        }

    def start_dictation(self) -> Dict[str, Any]:
        """Start continuous dictation mode."""
        with self._lock:
            self.state.mode = CompanionMode.DICTATING
            self.state.is_active = True
        self.pipeline.start_dictation()
        return self.state.to_dict()

    def stop_dictation(self) -> Dict[str, Any]:
        """Stop dictation and return captured text."""
        text = self.pipeline.stop_dictation()
        with self._lock:
            self.state.mode = CompanionMode.AMBIENT
        return {
            "state": self.state.to_dict(),
            "dictated_text": text,
        }

    def get_state(self) -> Dict[str, Any]:
        """Get full live voice state."""
        return self.state.to_dict()
