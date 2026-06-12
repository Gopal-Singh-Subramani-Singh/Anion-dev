#!/usr/bin/env python3
"""
assistant/avatar_integration.py — Phase AVATAR: Integration Layer

Connects the new Phase AVATAR engines to the existing Live Companion
(Phase JΩ) orchestrator.
"""

from __future__ import annotations

import logging
from typing import Any

from .avatar_state import AvatarState, AvatarStateEngine
from .language_engine import LanguageEngine
from .mini_games import MiniGameEngine
from .smart_hub import SmartHubEngine

logger = logging.getLogger("anion.avatar_integration")


class AvatarIntegration:
    """
    Integration layer that hooks the Avatar modules into the
    Anion Live Companion system.
    """

    def __init__(self):
        self.state_engine = AvatarStateEngine()
        self.language_engine = LanguageEngine()
        self.games_engine = MiniGameEngine()
        self.smart_hub = SmartHubEngine()

    def get_full_state(self, base_state: dict[str, Any]) -> dict[str, Any]:
        """
        Inject avatar-specific data into the full companion state payload.
        """
        base_state["avatar"] = self.state_engine.get_visual_payload()
        base_state["language"] = self.language_engine.get_state()
        base_state["games"] = {
            "active_session": self.games_engine.get_session(),
            "available": self.games_engine.list_games(),
        }
        base_state["smart_hub"] = self.smart_hub.get_state()
        return base_state

    def process_avatar_command(self, text: str, context: dict[str, Any]) -> dict[str, Any]:
        """
        Intercept commands meant for the avatar layer (language switch, game commands).
        """
        text_lower = text.lower()

        # Check for language commands
        lang_detection = self.language_engine.detect_language(text)
        if lang_detection["method"] == "explicit_switch":
            self.language_engine.set_user_language(lang_detection["detected_code"])
            self.state_engine.set_state(AvatarState.SUCCESS.value, "Language switched")
            return {
                "handled": True,
                "response": f"I'll speak in {lang_detection['detected_name']} now.",
                "action": "language_switched"
            }

        # Check for game commands
        game_cmds = ["play a game", "start a game", "mini game", "minigame"]
        if any(cmd in text_lower for cmd in game_cmds):
            return {
                "handled": True,
                "response": "Here are the games we can play.",
                "action": "show_games"
            }

        # Check for Smart Hub commands
        hub_cmds = ["show news", "smart hub", "my feed", "what's new"]
        if any(cmd in text_lower for cmd in hub_cmds):
            return {
                "handled": True,
                "response": "Opening your Smart Hub.",
                "action": "open_smart_hub"
            }

        return {"handled": False}
