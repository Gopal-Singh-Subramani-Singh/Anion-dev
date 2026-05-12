#!/usr/bin/env python3
"""
assistant/policy.py — Phase H++: Behavior Policy Engine

Decides:
  - When to speak
  - When to stay silent
  - How strongly to surface

Output Levels:
  0 — silence
  1 — suggestion chip
  2 — ambient preview
  3 — nudge
  4 — assistant message

Decision Inputs:
  - confidence
  - interruption cost
  - past success rate (from feedback loop)
  - user activity state
"""

import logging
import time
from dataclasses import dataclass
from typing import Any, Dict, Optional

logger = logging.getLogger("anion-policy")


@dataclass
class PolicyDecision:
    """A behavior policy decision."""
    level: int              # 0-4
    level_name: str         # silence, chip, preview, nudge, message
    confidence: float       # input confidence
    interruption_cost: float
    reason: str
    content_type: str = ""  # suggestion, anticipation, nudge, insight
    suppress: bool = False  # whether to actively suppress

    def to_dict(self) -> Dict[str, Any]:
        return {
            "level": self.level,
            "level_name": self.level_name,
            "confidence": self.confidence,
            "interruption_cost": self.interruption_cost,
            "reason": self.reason,
            "content_type": self.content_type,
            "suppress": self.suppress,
        }


LEVEL_NAMES = {
    0: "silence",
    1: "chip",
    2: "preview",
    3: "nudge",
    4: "message",
}

# Thresholds for each level
LEVEL_THRESHOLDS = {
    1: 0.5,   # suggestion chip
    2: 0.6,   # ambient preview
    3: 0.7,   # nudge
    4: 0.85,  # assistant message
}


class BehaviorPolicyEngine:
    """Determines when and how strongly Anion should surface content.

    Takes into account:
      - Content confidence
      - Current user activity
      - Interruption cost
      - Past success rate (from FeedbackEngine)
    """

    def __init__(self):
        self._success_rates: Dict[str, float] = {}  # content_type → rate
        self._last_surface_time: float = 0.0
        self._surface_cooldown: float = 30.0  # minimum 30s between surfaces

    def decide(
        self,
        confidence: float,
        content_type: str = "suggestion",
        user_activity: str = "active",
        is_typing: bool = False,
        is_streaming: bool = False,
        flow_state: str = "active",
        success_rate: Optional[float] = None,
    ) -> PolicyDecision:
        """Make a behavior policy decision.

        Args:
            confidence: The content's confidence score (0.0-1.0)
            content_type: Type of content (suggestion, anticipation, nudge, insight)
            user_activity: Current user activity state
            is_typing: Whether user is actively typing
            is_streaming: Whether assistant is streaming a response
            flow_state: Current flow/focus state
            success_rate: Past acceptance rate for this content type (0.0-1.0)

        Returns:
            PolicyDecision with level 0-4
        """
        now = time.time()

        # Hard suppress during streaming
        if is_streaming:
            return PolicyDecision(
                level=0, level_name="silence",
                confidence=confidence,
                interruption_cost=1.0,
                reason="assistant_streaming",
                content_type=content_type,
                suppress=True,
            )

        # Hard suppress during active typing (unless very high confidence)
        if is_typing and confidence < 0.9:
            return PolicyDecision(
                level=0, level_name="silence",
                confidence=confidence,
                interruption_cost=0.8,
                reason="user_typing",
                content_type=content_type,
                suppress=True,
            )

        # Calculate interruption cost
        cost = self._interruption_cost(user_activity, flow_state, is_typing)

        # Apply success rate adjustment
        adjusted_confidence = confidence
        rate = success_rate if success_rate is not None else self._success_rates.get(content_type)
        if rate is not None:
            if rate < 0.3:
                adjusted_confidence *= 0.7  # heavily penalize low-success types
            elif rate < 0.5:
                adjusted_confidence *= 0.85
            elif rate > 0.7:
                adjusted_confidence *= 1.1  # boost high-success types

        adjusted_confidence = min(1.0, max(0.0, adjusted_confidence))

        # Cooldown check
        if (now - self._last_surface_time) < self._surface_cooldown and adjusted_confidence < 0.8:
            return PolicyDecision(
                level=0, level_name="silence",
                confidence=adjusted_confidence,
                interruption_cost=cost,
                reason="cooldown",
                content_type=content_type,
                suppress=True,
            )

        # Determine level based on adjusted confidence vs cost
        effective = adjusted_confidence - cost * 0.5
        level = self._determine_level(effective, content_type)

        if level > 0:
            self._last_surface_time = now

        return PolicyDecision(
            level=level,
            level_name=LEVEL_NAMES.get(level, "silence"),
            confidence=adjusted_confidence,
            interruption_cost=cost,
            reason=self._explain_decision(level, adjusted_confidence, cost, content_type),
            content_type=content_type,
            suppress=(level == 0),
        )

    def update_success_rate(self, content_type: str, rate: float):
        """Update the success rate for a content type."""
        self._success_rates[content_type] = min(1.0, max(0.0, rate))

    def _interruption_cost(
        self,
        user_activity: str,
        flow_state: str,
        is_typing: bool,
    ) -> float:
        """Calculate how disruptive interrupting would be."""
        costs = {
            "focused": 0.8,
            "active": 0.4,
            "interruptible": 0.2,
            "idle": 0.0,
        }
        cost = costs.get(user_activity, 0.3)

        # Flow state adjustment
        if flow_state == "focused":
            cost = max(cost, 0.7)
        elif flow_state == "strong":
            cost = max(cost, 0.9)

        if is_typing:
            cost = max(cost, 0.6)

        return min(1.0, cost)

    def _determine_level(self, effective_score: float, content_type: str) -> int:
        """Determine the output level from effective score."""
        if effective_score < LEVEL_THRESHOLDS[1]:
            return 0

        # Content type affects maximum level
        max_levels = {
            "suggestion": 1,
            "anticipation": 2,
            "nudge": 3,
            "insight": 3,
            "first_experience": 4,
            "error": 4,
        }
        max_level = max_levels.get(content_type, 2)

        level = 0
        for lv in sorted(LEVEL_THRESHOLDS.keys()):
            if effective_score >= LEVEL_THRESHOLDS[lv] and lv <= max_level:
                level = lv

        return level

    def _explain_decision(
        self,
        level: int,
        confidence: float,
        cost: float,
        content_type: str,
    ) -> str:
        """Generate a human-readable explanation of the policy decision."""
        if level == 0:
            if cost > 0.7:
                return f"Suppressed: high interruption cost ({cost:.1f})"
            return f"Suppressed: low confidence ({confidence:.2f})"

        level_name = LEVEL_NAMES.get(level, "unknown")
        return f"{content_type} at {level_name} level (confidence={confidence:.2f}, cost={cost:.1f})"
