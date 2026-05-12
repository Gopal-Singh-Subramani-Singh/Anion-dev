#!/usr/bin/env python3
"""
assistant/interruption.py — Phase F: Behavior Timing / Interruption Control

Controls when Anion should surface insights, nudges, or silence based
on focus state, user activity, and context.

Extends the existing nudge/suggestion engines with:
  - should_surface_now(): gate for any proactive content
  - surface_confidence(): weighted score for surfacing
  - interruption_cost(): how disruptive surfacing would be

Rules:
  - Suppress weak nudges during active typing
  - Suppress during strong focus / flow pattern
  - Suppress if another nudge fired recently
  - Allow after user returns from idle
  - Allow for strong resume or anomaly insights
  - Escalate only when confidence is high
"""

import logging
import time
from typing import Any, Dict, Optional

logger = logging.getLogger("anion-interruption")


# Timing thresholds
TYPING_SUPPRESS_SEC = 30        # suppress nudges within 30s of typing
NUDGE_COOLDOWN_SEC = 300        # 5 min between any nudge
FOCUS_SUPPRESS_PENALTY = 0.4    # reduce surface confidence during focus
IDLE_RECOVERY_BOOST = 0.2       # boost confidence after idle recovery
MIN_SURFACE_CONFIDENCE = 0.5    # minimum confidence to surface anything
STRONG_INSIGHT_THRESHOLD = 0.7  # insights above this bypass some suppression


class InterruptionTimer:
    """Controls the timing and appropriateness of proactive assistant behavior.

    Works alongside the existing InterruptionController from anion_behavior.py
    to add Phase F timing awareness (insights, flow suppression, idle boosting).
    """

    def __init__(self, event_logger=None):
        self._event_logger = event_logger
        self._last_user_input_time: float = 0.0
        self._last_nudge_time: float = 0.0
        self._last_assistant_interaction: float = 0.0
        self._assistant_streaming: bool = False

    def on_user_input(self) -> None:
        """Signal that user is actively typing/interacting."""
        self._last_user_input_time = time.time()

    def on_nudge_fired(self) -> None:
        """Signal that a nudge was just shown."""
        self._last_nudge_time = time.time()

    def on_assistant_interaction(self) -> None:
        """Signal that the assistant is currently busy."""
        self._last_assistant_interaction = time.time()

    def set_assistant_streaming(self, streaming: bool) -> None:
        """Track whether the assistant is currently streaming a response."""
        self._assistant_streaming = streaming

    def should_surface_now(
        self,
        insight=None,
        nudge=None,
        focus_state: str = "active",
        idle_recovery: bool = False,
    ) -> bool:
        """Determine if now is an appropriate time to surface proactive content.

        Args:
            insight: Optional Insight object from InsightEngine
            nudge: Optional NudgeEvent from NudgeEngine
            focus_state: Current focus state from FocusDetector
            idle_recovery: Whether user just returned from idle

        Returns:
            True if it's appropriate to surface content now.
        """
        confidence = self.surface_confidence(insight, nudge, focus_state, idle_recovery)
        cost = self.interruption_cost(focus_state)

        # High-confidence strong insights bypass normal cost check
        if insight and hasattr(insight, "confidence"):
            if insight.confidence >= STRONG_INSIGHT_THRESHOLD and confidence >= 0.6:
                return True

        # Normal gating: confidence must exceed cost
        return confidence > cost and confidence >= MIN_SURFACE_CONFIDENCE

    def surface_confidence(
        self,
        insight=None,
        nudge=None,
        focus_state: str = "active",
        idle_recovery: bool = False,
    ) -> float:
        """Calculate a weighted confidence score for surfacing content.

        Returns 0.0 - 1.0 indicating how confident we are that surfacing
        is appropriate right now.
        """
        now = time.time()
        confidence = 0.0

        # Base confidence from content
        if insight and hasattr(insight, "confidence"):
            confidence = max(confidence, insight.confidence)
        if nudge and hasattr(nudge, "confidence"):
            confidence = max(confidence, nudge.confidence)

        # Penalty: Recent typing
        typing_gap = now - self._last_user_input_time
        if self._last_user_input_time > 0 and typing_gap < TYPING_SUPPRESS_SEC:
            confidence -= 0.3 * (1.0 - typing_gap / TYPING_SUPPRESS_SEC)

        # Penalty: Recent nudge
        nudge_gap = now - self._last_nudge_time
        if self._last_nudge_time > 0 and nudge_gap < NUDGE_COOLDOWN_SEC:
            confidence -= 0.2 * (1.0 - nudge_gap / NUDGE_COOLDOWN_SEC)

        # Penalty: Focus state
        if focus_state == "focused":
            confidence -= FOCUS_SUPPRESS_PENALTY
        elif focus_state == "active":
            confidence -= 0.1

        # Penalty: Assistant is streaming
        if self._assistant_streaming:
            confidence -= 0.3

        # Boost: Idle recovery
        if idle_recovery:
            confidence += IDLE_RECOVERY_BOOST

        # Boost: Flow-suppressing insight should itself not be surfaced
        if insight and hasattr(insight, "suppress_nudges") and insight.suppress_nudges:
            confidence -= 0.5  # flow state = stay quiet

        return max(0.0, min(1.0, confidence))

    def interruption_cost(self, focus_state: str) -> float:
        """Calculate how disruptive interrupting would be right now.

        Returns 0.0 - 1.0 where 1.0 = extremely disruptive.
        """
        costs = {
            "focused": 0.8,
            "active": 0.4,
            "interruptible": 0.2,
            "idle": 0.0,
        }
        base_cost = costs.get(focus_state, 0.3)

        # Additional cost if assistant was very recently used
        now = time.time()
        if self._last_assistant_interaction > 0:
            gap = now - self._last_assistant_interaction
            if gap < 60:  # within last minute
                base_cost += 0.1

        return min(1.0, base_cost)
