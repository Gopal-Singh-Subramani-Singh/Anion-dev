#!/usr/bin/env python3
"""
assistant/context_visibility.py — Phase K: Deep Context Visibility

Provides compressed deep context for:
  - Prompt builder injection
  - UI context panel display
  - Grounded handler support (e.g. "what is this error?")
"""

import logging
from typing import Any, Dict, Optional

logger = logging.getLogger("anion-context-visibility")


class ContextVisibilityEngine:
    """Makes deep context available to the assistant and UI."""

    def __init__(self, deep_context_engine=None):
        self._deep_context = deep_context_engine

    def get_context_panel(self) -> Dict[str, Any]:
        """Get friendly context panel data for UI display.

        Returns:
          {
            "what_anion_sees": [...],
            "active_thread": "...",
            "deep_context_available": bool,
          }
        """
        panel = {
            "what_anion_sees": [],
            "active_thread": "",
            "deep_context_available": False,
        }

        if not self._deep_context:
            return panel

        card = self._deep_context.build_context_card()

        if card.get("deep_context_available"):
            panel["deep_context_available"] = True

            if card.get("visible_task"):
                panel["what_anion_sees"].append(card["visible_task"])
            if card.get("app"):
                panel["what_anion_sees"].append(f"App: {card['app']}")
            if card.get("selected_text"):
                panel["what_anion_sees"].append(f"Selected: {card['selected_text'][:60]}")

        return panel

    def get_prompt_deep_context(self) -> str:
        """Get deep context formatted for prompt builder.

        Returns a clean prompt block or empty string.
        """
        if not self._deep_context:
            return ""
        return self._deep_context.get_prompt_context()

    def get_ambient_context_status(self) -> Optional[str]:
        """Get a compact status for the ambient bar."""
        if not self._deep_context:
            return None

        card = self._deep_context.build_context_card()
        if card.get("deep_context_available") and card.get("visible_task"):
            return "Deep context available"
        return None
