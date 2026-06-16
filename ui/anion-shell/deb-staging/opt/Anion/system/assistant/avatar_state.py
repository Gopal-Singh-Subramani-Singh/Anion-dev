#!/usr/bin/env python3
"""
assistant/avatar_state.py — Phase AVATAR: Avatar State Engine

Manages the visual state of Anion's companion avatar.
The avatar reflects REAL assistant state — not fake pulses.

Supported states:
  idle, listening, thinking, speaking, processing,
  executing, success, error, offline, privacy_blocked

Each state drives distinct but subtle frontend animations.
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from dataclasses import dataclass
from enum import Enum
from typing import Any

logger = logging.getLogger("anion.avatar_state")


class AvatarState(Enum):
    """Visual states for the companion avatar."""
    IDLE = "idle"
    LISTENING = "listening"
    THINKING = "thinking"
    SPEAKING = "speaking"
    PROCESSING = "processing"
    EXECUTING = "executing"
    SUCCESS = "success"
    ERROR = "error"
    OFFLINE = "offline"
    PRIVACY_BLOCKED = "privacy_blocked"


# State → Status text mapping
STATE_TEXT = {
    AvatarState.IDLE: "",
    AvatarState.LISTENING: "Listening",
    AvatarState.THINKING: "Thinking",
    AvatarState.SPEAKING: "Speaking",
    AvatarState.PROCESSING: "Working on it",
    AvatarState.EXECUTING: "Executing approved plan",
    AvatarState.SUCCESS: "Done",
    AvatarState.ERROR: "Something went wrong",
    AvatarState.OFFLINE: "Offline",
    AvatarState.PRIVACY_BLOCKED: "Private context protected",
}


@dataclass
class AvatarIdentity:
    """Configurable assistant identity."""
    assistant_name: str = "ARIA"
    assistant_full_name: str = "Anion Reactive Intelligent Assistant"
    assistant_voice: str = "default"
    assistant_language: str = "auto"
    assistant_personality: str = "calm_observant"

    def to_dict(self) -> dict[str, Any]:
        return {
            "assistant_name": self.assistant_name,
            "assistant_full_name": self.assistant_full_name,
            "assistant_voice": self.assistant_voice,
            "assistant_language": self.assistant_language,
            "assistant_personality": self.assistant_personality,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> AvatarIdentity:
        return cls(
            assistant_name=data.get("assistant_name", "ARIA"),
            assistant_full_name=data.get("assistant_full_name", "Anion Reactive Intelligent Assistant"),
            assistant_voice=data.get("assistant_voice", "default"),
            assistant_language=data.get("assistant_language", "auto"),
            assistant_personality=data.get("assistant_personality", "calm_observant"),
        )


class AvatarStateEngine:
    """
    Manages the real-time avatar state for the companion UI.
    
    All state changes must be driven by real events:
    - Voice input levels from microphone
    - TTS output levels
    - Assistant streaming/processing state
    - Model routing state
    - Tool/plan execution state
    - Error events
    - Brain/neural activity
    
    Does NOT animate randomly in production.
    Idle breathing is the only ambient animation allowed.
    """

    def __init__(self, config_path: str | None = None):
        self._config_path = config_path or os.path.expanduser("~/.anion/avatar_config.json")
        self._lock = threading.Lock()

        # Identity
        self.identity = self._load_identity()

        # State
        self._state = AvatarState.IDLE
        self._status_text = ""
        self._reason = ""
        self._metadata: dict[str, Any] = {}

        # Real-time levels
        self._voice_level: float = 0.0      # Microphone input amplitude
        self._tts_level: float = 0.0        # TTS output amplitude
        self._voice_level_ts: float = 0.0
        self._tts_level_ts: float = 0.0

        # Context from real systems
        self._current_thread: str = ""
        self._current_goal: str = ""
        self._current_model: str = ""
        self._language: str = "en"
        self._privacy: str = "safe"

        # Event history (last N events for UI display)
        self._event_log: list[dict[str, Any]] = []
        self._last_event: str = ""

        # Success/error state auto-clear timer
        self._state_clear_timer: threading.Timer | None = None

    def _load_identity(self) -> AvatarIdentity:
        """Load identity configuration from disk."""
        if os.path.exists(self._config_path):
            try:
                with open(self._config_path) as f:
                    data = json.load(f)
                return AvatarIdentity.from_dict(data.get("identity", {}))
            except Exception as e:
                logger.warning(f"Failed to load avatar config: {e}")
        return AvatarIdentity()

    def _save_identity(self):
        """Persist identity configuration to disk."""
        os.makedirs(os.path.dirname(self._config_path), exist_ok=True)
        try:
            data = {}
            if os.path.exists(self._config_path):
                with open(self._config_path) as f:
                    data = json.load(f)
            data["identity"] = self.identity.to_dict()
            with open(self._config_path, "w") as f:
                json.dump(data, f, indent=2)
        except Exception as e:
            logger.error(f"Failed to save avatar config: {e}")

    def get_state(self) -> dict:
        """Get current avatar state."""
        with self._lock:
            return {
                "state": self._state.value,
                "status_text": self._status_text or STATE_TEXT.get(self._state, ""),
                "reason": self._reason,
                "metadata": self._metadata,
            }

    def set_state(self, state: str, reason: str = "",
                  metadata: dict[str, Any] | None = None) -> None:
        """
        Set avatar state from a real system event.
        
        Args:
            state: One of the AvatarState enum values
            reason: Human-readable reason for state change
            metadata: Optional additional data
        """
        with self._lock:
            try:
                new_state = AvatarState(state)
            except ValueError:
                logger.warning(f"Invalid avatar state: {state}")
                return

            self._state = new_state
            self._reason = reason
            self._metadata = metadata or {}
            self._status_text = metadata.get("status_text", "") if metadata else ""
            self._last_event = f"{state}:{reason}"

            self._event_log.append({
                "state": state,
                "reason": reason,
                "timestamp": time.time(),
            })
            # Keep last 20 events
            self._event_log = self._event_log[-20:]

            # Auto-clear success/error after 3 seconds
            if new_state in (AvatarState.SUCCESS, AvatarState.ERROR):
                if self._state_clear_timer:
                    self._state_clear_timer.cancel()
                self._state_clear_timer = threading.Timer(3.0, self._auto_clear)
                self._state_clear_timer.daemon = True
                self._state_clear_timer.start()

    def _auto_clear(self):
        """Return to idle after transient states."""
        with self._lock:
            if self._state in (AvatarState.SUCCESS, AvatarState.ERROR):
                self._state = AvatarState.IDLE
                self._reason = ""
                self._metadata = {}
                self._status_text = ""

    def on_voice_input_level(self, level: float) -> None:
        """Update from microphone input amplitude (0.0-1.0)."""
        with self._lock:
            self._voice_level = max(0.0, min(1.0, level))
            self._voice_level_ts = time.time()

    def on_tts_output_level(self, level: float) -> None:
        """Update from TTS output amplitude (0.0-1.0)."""
        with self._lock:
            self._tts_level = max(0.0, min(1.0, level))
            self._tts_level_ts = time.time()

    def on_assistant_event(self, event: dict) -> None:
        """
        React to assistant pipeline events.
        
        Maps real events to avatar states:
        - voice_input_started → listening
        - processing_started → thinking
        - streaming_started → thinking (still processing)
        - speaking_started → speaking
        - execution_started → executing
        - tool_executed → processing
        - plan_approved → executing
        - response_complete → idle or success
        - error → error
        - privacy_blocked → privacy_blocked
        """
        event_type = event.get("type", "")
        detail = event.get("detail", "")

        mapping = {
            "voice_input_started": (AvatarState.LISTENING, "Voice input active"),
            "voice_input_ended": (AvatarState.THINKING, "Processing voice input"),
            "processing_started": (AvatarState.THINKING, "Processing request"),
            "streaming_started": (AvatarState.THINKING, "Generating response"),
            "speaking_started": (AvatarState.SPEAKING, "Speaking response"),
            "speaking_ended": (AvatarState.IDLE, ""),
            "execution_started": (AvatarState.EXECUTING, "Executing approved plan"),
            "execution_complete": (AvatarState.SUCCESS, "Execution complete"),
            "tool_executed": (AvatarState.PROCESSING, f"Executed: {detail}"),
            "plan_approved": (AvatarState.EXECUTING, "Plan approved"),
            "response_complete": (AvatarState.IDLE, ""),
            "error": (AvatarState.ERROR, detail or "An error occurred"),
            "privacy_blocked": (AvatarState.PRIVACY_BLOCKED, "Private context protected"),
            "model_loading": (AvatarState.PROCESSING, f"Loading model: {detail}"),
            "model_switched": (AvatarState.SUCCESS, f"Switched to: {detail}"),
        }

        if event_type in mapping:
            new_state, reason = mapping[event_type]
            self.set_state(new_state.value, reason, event)
        else:
            self._last_event = event_type

    def update_context(self, context: dict[str, Any]) -> None:
        """Update avatar context from real system state."""
        with self._lock:
            self._current_thread = context.get("active_thread", self._current_thread)
            self._current_goal = context.get("active_goal", self._current_goal)
            self._current_model = context.get("model", self._current_model)
            self._language = context.get("language", self._language)
            self._privacy = context.get("privacy", self._privacy)

    def update_identity(self, updates: dict[str, Any]) -> dict[str, Any]:
        """Update assistant identity settings."""
        with self._lock:
            if "assistant_name" in updates:
                self.identity.assistant_name = updates["assistant_name"]
            if "assistant_full_name" in updates:
                self.identity.assistant_full_name = updates["assistant_full_name"]
            if "assistant_voice" in updates:
                self.identity.assistant_voice = updates["assistant_voice"]
            if "assistant_language" in updates:
                self.identity.assistant_language = updates["assistant_language"]
            if "assistant_personality" in updates:
                self.identity.assistant_personality = updates["assistant_personality"]

        self._save_identity()
        return self.identity.to_dict()

    def get_visual_payload(self) -> dict:
        """
        Get the full visual payload for the frontend avatar rendering.
        
        This is the primary endpoint consumed by the Companion UI
        to drive all avatar animations.
        """
        now = time.time()
        with self._lock:
            # Decay voice/tts levels if stale (>500ms old)
            voice_level = self._voice_level if (now - self._voice_level_ts) < 0.5 else 0.0
            tts_level = self._tts_level if (now - self._tts_level_ts) < 0.5 else 0.0

            return {
                "assistant_name": self.identity.assistant_name,
                "assistant_full_name": self.identity.assistant_full_name,
                "state": self._state.value,
                "status_text": self._status_text or STATE_TEXT.get(self._state, ""),
                "current_thread": self._current_thread,
                "current_goal": self._current_goal,
                "voice_level": round(voice_level, 3),
                "tts_level": round(tts_level, 3),
                "language": self._language,
                "model": self._current_model,
                "privacy": self._privacy,
                "last_event": self._last_event,
                "personality": self.identity.assistant_personality,
                "event_count": len(self._event_log),
                "timestamp": now,
            }

    def get_event_log(self, limit: int = 10) -> list[dict[str, Any]]:
        """Get recent event log."""
        with self._lock:
            return list(self._event_log[-limit:])
