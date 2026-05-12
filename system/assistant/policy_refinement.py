#!/usr/bin/env python3
"""
assistant/policy_refinement.py — Phase R: Policy Refinement Engine

PURPOSE: Adjust system behavior automatically based on validation metrics.

Rules:
  - If suggestion_acceptance < 0.4 → suppress that suggestion type
  - If repeated_ignore → increase threshold
  - If wow_success → boost that pattern
  - If trust_breaks > threshold → reduce aggressiveness globally

Integrates with:
  - ValidationEngine (reads metrics)
  - BehaviorPolicyEngine (writes threshold adjustments)
  - FeedbackEngine (reads per-type stats)
  - SuggestionEngineV2 (adjusts cooldowns and scoring)

RULE: System must become smarter over time without manual tuning.
"""

import logging
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

logger = logging.getLogger("anion-policy-refinement")


@dataclass
class RefinementAction:
    """A policy refinement action taken."""
    action_type: str       # suppress, boost, increase_threshold, reduce_aggression
    target: str            # what was affected (e.g. "suggestion:resume", "nudge:global")
    reason: str            # why the action was taken
    old_value: float = 0.0
    new_value: float = 0.0
    timestamp: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "action_type": self.action_type,
            "target": self.target,
            "reason": self.reason,
            "old_value": self.old_value,
            "new_value": self.new_value,
            "timestamp": self.timestamp,
        }


# Refinement thresholds
SUPPRESS_ACCEPTANCE_THRESHOLD = 0.4
BOOST_ACCEPTANCE_THRESHOLD = 0.7
TRUST_BREAK_ALARM_THRESHOLD = 3
MIN_SAMPLES_FOR_REFINEMENT = 5
REFINEMENT_COOLDOWN_SEC = 300  # 5 minutes between refinement cycles

# Adjustment factors
SUPPRESS_FACTOR = 0.80
BOOST_FACTOR = 1.15
AGGRESSION_REDUCE_FACTOR = 0.85
MIN_THRESHOLD = 0.3
MAX_THRESHOLD = 0.95


class PolicyRefinementEngine:
    """Auto-adjusts system behavior based on real usage metrics.

    Reads from ValidationEngine and FeedbackEngine, writes adjustments
    to BehaviorPolicyEngine and suggestion scoring parameters.
    """

    def __init__(self):
        self._actions: List[RefinementAction] = []
        self._last_refinement_time: float = 0.0
        self._suppressed_types: Dict[str, float] = {}  # type → suppression factor
        self._boosted_types: Dict[str, float] = {}      # type → boost factor
        self._global_aggression: float = 1.0             # 1.0 = normal
        self._suggestion_threshold: float = 0.6          # minimum score to show
        self._nudge_threshold: float = 0.7

    @property
    def actions_log(self) -> List[Dict]:
        return [a.to_dict() for a in self._actions[-20:]]

    @property
    def global_aggression(self) -> float:
        return self._global_aggression

    @property
    def suggestion_threshold(self) -> float:
        return self._suggestion_threshold

    @property
    def nudge_threshold(self) -> float:
        return self._nudge_threshold

    def refine(
        self,
        validation_metrics: Dict[str, Any],
        feedback_stats: Optional[Dict[str, Any]] = None,
    ) -> List[RefinementAction]:
        """Run a refinement cycle based on current metrics.

        Args:
            validation_metrics: from ValidationEngine.get_metrics_dict()
            feedback_stats: from FeedbackEngine.get_stats()

        Returns list of actions taken.
        """
        now = time.time()
        if (now - self._last_refinement_time) < REFINEMENT_COOLDOWN_SEC:
            return []

        self._last_refinement_time = now
        actions = []

        # 1. Check suggestion acceptance
        sugg_rate = validation_metrics.get("suggestion_acceptance_rate", 0.5)
        sugg_total = validation_metrics.get("total_suggestions_shown", 0)

        if sugg_total >= MIN_SAMPLES_FOR_REFINEMENT:
            if sugg_rate < SUPPRESS_ACCEPTANCE_THRESHOLD:
                action = self._increase_suggestion_threshold(sugg_rate)
                if action:
                    actions.append(action)
            elif sugg_rate > BOOST_ACCEPTANCE_THRESHOLD:
                action = self._decrease_suggestion_threshold(sugg_rate)
                if action:
                    actions.append(action)

        # 2. Check nudge effectiveness
        nudge_rate = validation_metrics.get("nudge_effectiveness", 0.5)
        nudge_total = validation_metrics.get("total_nudges_shown", 0)

        if nudge_total >= MIN_SAMPLES_FOR_REFINEMENT:
            if nudge_rate < SUPPRESS_ACCEPTANCE_THRESHOLD:
                action = self._increase_nudge_threshold(nudge_rate)
                if action:
                    actions.append(action)

        # 3. Check trust breaks
        trust_breaks = validation_metrics.get("trust_breaks", 0)
        if trust_breaks >= TRUST_BREAK_ALARM_THRESHOLD:
            action = self._reduce_global_aggression(trust_breaks)
            if action:
                actions.append(action)

        # 4. Per-type feedback refinement
        if feedback_stats:
            type_actions = self._refine_per_type(feedback_stats)
            actions.extend(type_actions)

        self._actions.extend(actions)

        if actions:
            logger.info("REFINEMENT took %d actions: %s",
                len(actions), ", ".join(a.action_type for a in actions))

        return actions

    def get_type_modifier(self, content_type: str) -> float:
        """Get the combined modifier for a content type.

        Returns a float:
          < 1.0 = suppressed
          1.0 = normal
          > 1.0 = boosted
        """
        suppressed = self._suppressed_types.get(content_type, 1.0)
        boosted = self._boosted_types.get(content_type, 1.0)
        return suppressed * boosted * self._global_aggression

    def get_state(self) -> Dict[str, Any]:
        """Get current refinement state for inspection."""
        return {
            "global_aggression": self._global_aggression,
            "suggestion_threshold": self._suggestion_threshold,
            "nudge_threshold": self._nudge_threshold,
            "suppressed_types": dict(self._suppressed_types),
            "boosted_types": dict(self._boosted_types),
            "total_actions": len(self._actions),
            "recent_actions": self.actions_log[-5:],
        }

    # ── Internal refinement actions ──

    def _increase_suggestion_threshold(self, rate: float) -> Optional[RefinementAction]:
        old = self._suggestion_threshold
        new = min(MAX_THRESHOLD, old + 0.05)
        if new == old:
            return None
        self._suggestion_threshold = new
        return RefinementAction(
            action_type="increase_threshold",
            target="suggestion:global",
            reason=f"acceptance_rate={rate:.2f} < {SUPPRESS_ACCEPTANCE_THRESHOLD}",
            old_value=old, new_value=new, timestamp=time.time())

    def _decrease_suggestion_threshold(self, rate: float) -> Optional[RefinementAction]:
        old = self._suggestion_threshold
        new = max(MIN_THRESHOLD, old - 0.03)
        if new == old:
            return None
        self._suggestion_threshold = new
        return RefinementAction(
            action_type="decrease_threshold",
            target="suggestion:global",
            reason=f"acceptance_rate={rate:.2f} > {BOOST_ACCEPTANCE_THRESHOLD}",
            old_value=old, new_value=new, timestamp=time.time())

    def _increase_nudge_threshold(self, rate: float) -> Optional[RefinementAction]:
        old = self._nudge_threshold
        new = min(MAX_THRESHOLD, old + 0.05)
        if new == old:
            return None
        self._nudge_threshold = new
        return RefinementAction(
            action_type="increase_threshold",
            target="nudge:global",
            reason=f"effectiveness={rate:.2f} < {SUPPRESS_ACCEPTANCE_THRESHOLD}",
            old_value=old, new_value=new, timestamp=time.time())

    def _reduce_global_aggression(self, breaks: int) -> Optional[RefinementAction]:
        old = self._global_aggression
        new = max(0.5, old * AGGRESSION_REDUCE_FACTOR)
        if abs(new - old) < 0.01:
            return None
        self._global_aggression = new
        return RefinementAction(
            action_type="reduce_aggression",
            target="global",
            reason=f"trust_breaks={breaks} >= {TRUST_BREAK_ALARM_THRESHOLD}",
            old_value=old, new_value=new, timestamp=time.time())

    def _refine_per_type(self, feedback_stats: Dict) -> List[RefinementAction]:
        actions = []
        type_stats = feedback_stats.get("type_stats", {})

        for ctype, stats in type_stats.items():
            total = stats.get("total_shown", 0)
            if total < MIN_SAMPLES_FOR_REFINEMENT:
                continue

            rate = stats.get("acceptance_rate", 0.5)

            if rate < SUPPRESS_ACCEPTANCE_THRESHOLD:
                old = self._suppressed_types.get(ctype, 1.0)
                new = max(0.3, old * SUPPRESS_FACTOR)
                if abs(new - old) >= 0.01:
                    self._suppressed_types[ctype] = new
                    actions.append(RefinementAction(
                        action_type="suppress",
                        target=f"type:{ctype}",
                        reason=f"acceptance={rate:.2f} < {SUPPRESS_ACCEPTANCE_THRESHOLD}",
                        old_value=old, new_value=new, timestamp=time.time()))

            elif rate > BOOST_ACCEPTANCE_THRESHOLD:
                old = self._boosted_types.get(ctype, 1.0)
                new = min(1.5, old * BOOST_FACTOR)
                if abs(new - old) >= 0.01:
                    self._boosted_types[ctype] = new
                    actions.append(RefinementAction(
                        action_type="boost",
                        target=f"type:{ctype}",
                        reason=f"acceptance={rate:.2f} > {BOOST_ACCEPTANCE_THRESHOLD}",
                        old_value=old, new_value=new, timestamp=time.time()))

        return actions
