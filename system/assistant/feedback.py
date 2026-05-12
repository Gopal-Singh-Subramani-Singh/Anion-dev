#!/usr/bin/env python3
"""
assistant/feedback.py — Phase H++: Feedback + Self-Tuning Loop

Tracks outcomes for every suggestion and adjusts system behavior.

For every suggestion:
  shown → clicked → ignored → executed

Adjust System:
  if suggestion_type_acceptance < threshold → lower_priority()
  if repeated_success → boost_confidence()

HARD RULE: System must improve from usage, not manual tuning only.
"""

import json
import logging
import os
import time
import threading
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

logger = logging.getLogger("anion-feedback")


@dataclass
class FeedbackEvent:
    """A single feedback event for a suggestion or nudge."""
    content_type: str          # suggestion, nudge, anticipation, first_experience
    content_label: str         # the label/id of the content
    source: str = ""           # what engine produced it
    shown: bool = True
    clicked: bool = False
    ignored: bool = False
    executed: bool = False
    timestamp: float = 0.0
    duration_shown_sec: float = 0.0  # how long it was visible

    def to_dict(self) -> Dict[str, Any]:
        return {
            "content_type": self.content_type,
            "content_label": self.content_label,
            "source": self.source,
            "shown": self.shown,
            "clicked": self.clicked,
            "ignored": self.ignored,
            "executed": self.executed,
            "timestamp": self.timestamp,
            "duration_shown_sec": self.duration_shown_sec,
        }


@dataclass
class TypeStats:
    """Aggregated stats for a content type."""
    total_shown: int = 0
    total_clicked: int = 0
    total_ignored: int = 0
    total_executed: int = 0
    acceptance_rate: float = 0.0
    priority_modifier: float = 1.0  # 1.0 = normal, <1.0 = lowered, >1.0 = boosted

    def to_dict(self) -> Dict[str, Any]:
        return {
            "total_shown": self.total_shown,
            "total_clicked": self.total_clicked,
            "total_ignored": self.total_ignored,
            "total_executed": self.total_executed,
            "acceptance_rate": self.acceptance_rate,
            "priority_modifier": self.priority_modifier,
        }


# Tuning constants
LOWER_PRIORITY_THRESHOLD = 0.3     # acceptance below 30% → lower priority
BOOST_PRIORITY_THRESHOLD = 0.7     # acceptance above 70% → boost
MIN_SAMPLES_FOR_TUNING = 5         # need at least 5 samples before adjusting
PRIORITY_LOWER_FACTOR = 0.85       # how much to lower priority
PRIORITY_BOOST_FACTOR = 1.10       # how much to boost priority
MIN_PRIORITY = 0.5                 # minimum priority modifier
MAX_PRIORITY = 1.5                 # maximum priority modifier


class FeedbackEngine:
    """Tracks suggestion/nudge outcomes and self-tunes the system.

    Maintains per-type statistics and adjusts priority modifiers
    based on real usage data.
    """

    def __init__(self, persist_path: Optional[str] = None):
        self._events: List[FeedbackEvent] = []
        self._type_stats: Dict[str, TypeStats] = {}
        self._source_stats: Dict[str, TypeStats] = {}
        self._lock = threading.Lock()
        self._persist_path = persist_path

        # Load persisted state if available
        if persist_path:
            self._load_state()

    def record_shown(
        self,
        content_type: str,
        content_label: str,
        source: str = "",
    ) -> str:
        """Record that a suggestion/nudge was shown.

        Returns an event_id that can be used to record click/ignore/execute.
        """
        event = FeedbackEvent(
            content_type=content_type,
            content_label=content_label,
            source=source,
            shown=True,
            timestamp=time.time(),
        )

        with self._lock:
            self._events.append(event)
            event_id = str(len(self._events) - 1)

            # Update type stats
            stats = self._get_or_create_stats(content_type)
            stats.total_shown += 1

            # Update source stats
            if source:
                src_stats = self._get_or_create_source_stats(source)
                src_stats.total_shown += 1

        return event_id

    def record_clicked(self, event_id: str):
        """Record that a shown suggestion was clicked."""
        with self._lock:
            event = self._get_event(event_id)
            if event and not event.clicked:
                event.clicked = True
                event.duration_shown_sec = time.time() - event.timestamp

                stats = self._get_or_create_stats(event.content_type)
                stats.total_clicked += 1

                if event.source:
                    src_stats = self._get_or_create_source_stats(event.source)
                    src_stats.total_clicked += 1

                self._recalculate_rates(event.content_type)
                self._auto_tune(event.content_type)

    def record_ignored(self, event_id: str):
        """Record that a shown suggestion was ignored."""
        with self._lock:
            event = self._get_event(event_id)
            if event and not event.ignored and not event.clicked:
                event.ignored = True
                event.duration_shown_sec = time.time() - event.timestamp

                stats = self._get_or_create_stats(event.content_type)
                stats.total_ignored += 1

                if event.source:
                    src_stats = self._get_or_create_source_stats(event.source)
                    src_stats.total_ignored += 1

                self._recalculate_rates(event.content_type)
                self._auto_tune(event.content_type)

    def record_executed(self, event_id: str):
        """Record that a clicked suggestion was actually executed."""
        with self._lock:
            event = self._get_event(event_id)
            if event:
                event.executed = True
                stats = self._get_or_create_stats(event.content_type)
                stats.total_executed += 1

                if event.source:
                    src_stats = self._get_or_create_source_stats(event.source)
                    src_stats.total_executed += 1

    def get_priority_modifier(self, content_type: str) -> float:
        """Get the current priority modifier for a content type.

        Returns a float:
          < 1.0 = lowered priority (poor acceptance)
          1.0   = normal
          > 1.0 = boosted priority (high acceptance)
        """
        stats = self._type_stats.get(content_type)
        if stats:
            return stats.priority_modifier
        return 1.0

    def get_acceptance_rate(self, content_type: str) -> float:
        """Get the acceptance rate for a content type."""
        stats = self._type_stats.get(content_type)
        if stats:
            return stats.acceptance_rate
        return 0.5  # default neutral

    def get_stats(self) -> Dict[str, Any]:
        """Get all feedback statistics."""
        result = {
            "total_events": len(self._events),
            "type_stats": {},
            "source_stats": {},
        }
        for ctype, stats in self._type_stats.items():
            result["type_stats"][ctype] = stats.to_dict()
        for source, stats in self._source_stats.items():
            result["source_stats"][source] = stats.to_dict()
        return result

    def get_validation_metrics(self) -> Dict[str, Any]:
        """Get metrics specifically for validation requirements.

        Must log:
          - prediction accuracy
          - suggestion acceptance rate
          - nudge usefulness
          - fallback usage
        """
        metrics = {
            "prediction_accuracy": 0.0,
            "suggestion_acceptance_rate": 0.0,
            "nudge_usefulness": 0.0,
            "fallback_usage": 0.0,
        }

        # Suggestion acceptance
        sugg_stats = self._type_stats.get("suggestion")
        if sugg_stats and sugg_stats.total_shown > 0:
            metrics["suggestion_acceptance_rate"] = sugg_stats.acceptance_rate

        # Anticipation accuracy (predictions that were clicked)
        antic_stats = self._type_stats.get("anticipation")
        if antic_stats and antic_stats.total_shown > 0:
            metrics["prediction_accuracy"] = antic_stats.acceptance_rate

        # Nudge usefulness (nudges that led to execution)
        nudge_stats = self._type_stats.get("nudge")
        if nudge_stats and nudge_stats.total_shown > 0:
            metrics["nudge_usefulness"] = (
                nudge_stats.total_executed / nudge_stats.total_shown
            )

        return metrics

    # ── Internal Methods ────────────────────────────────────────────────────

    def _get_event(self, event_id: str) -> Optional[FeedbackEvent]:
        """Get event by ID (index)."""
        try:
            idx = int(event_id)
            if 0 <= idx < len(self._events):
                return self._events[idx]
        except (ValueError, IndexError):
            pass
        return None

    def _get_or_create_stats(self, content_type: str) -> TypeStats:
        if content_type not in self._type_stats:
            self._type_stats[content_type] = TypeStats()
        return self._type_stats[content_type]

    def _get_or_create_source_stats(self, source: str) -> TypeStats:
        if source not in self._source_stats:
            self._source_stats[source] = TypeStats()
        return self._source_stats[source]

    def _recalculate_rates(self, content_type: str):
        """Recalculate acceptance rate for a content type."""
        stats = self._type_stats.get(content_type)
        if not stats or stats.total_shown == 0:
            return
        stats.acceptance_rate = stats.total_clicked / stats.total_shown

    def _auto_tune(self, content_type: str):
        """Self-tune priority modifier based on acceptance rate.

        If acceptance < threshold → lower_priority()
        If repeated_success → boost_confidence()
        """
        stats = self._type_stats.get(content_type)
        if not stats:
            return

        if stats.total_shown < MIN_SAMPLES_FOR_TUNING:
            return  # Not enough data to tune

        if stats.acceptance_rate < LOWER_PRIORITY_THRESHOLD:
            # Lower priority
            stats.priority_modifier = max(
                MIN_PRIORITY,
                stats.priority_modifier * PRIORITY_LOWER_FACTOR,
            )
            logger.info(
                "FEEDBACK auto-tune: lowered %s priority to %.2f (rate=%.2f)",
                content_type, stats.priority_modifier, stats.acceptance_rate,
            )

        elif stats.acceptance_rate > BOOST_PRIORITY_THRESHOLD:
            # Boost priority
            stats.priority_modifier = min(
                MAX_PRIORITY,
                stats.priority_modifier * PRIORITY_BOOST_FACTOR,
            )
            logger.info(
                "FEEDBACK auto-tune: boosted %s priority to %.2f (rate=%.2f)",
                content_type, stats.priority_modifier, stats.acceptance_rate,
            )

        self._persist_state()

    def _persist_state(self):
        """Persist stats to disk if path is configured."""
        if not self._persist_path:
            return
        try:
            data = {
                "type_stats": {k: v.to_dict() for k, v in self._type_stats.items()},
                "source_stats": {k: v.to_dict() for k, v in self._source_stats.items()},
            }
            os.makedirs(os.path.dirname(self._persist_path), exist_ok=True)
            with open(self._persist_path, "w") as f:
                json.dump(data, f, indent=2)
        except Exception as e:
            logger.warning("Failed to persist feedback state: %s", e)

    def _load_state(self):
        """Load persisted stats from disk."""
        if not self._persist_path or not os.path.exists(self._persist_path):
            return
        try:
            with open(self._persist_path) as f:
                data = json.load(f)
            for ctype, stats_dict in data.get("type_stats", {}).items():
                stats = TypeStats()
                stats.total_shown = stats_dict.get("total_shown", 0)
                stats.total_clicked = stats_dict.get("total_clicked", 0)
                stats.total_ignored = stats_dict.get("total_ignored", 0)
                stats.total_executed = stats_dict.get("total_executed", 0)
                stats.acceptance_rate = stats_dict.get("acceptance_rate", 0.0)
                stats.priority_modifier = stats_dict.get("priority_modifier", 1.0)
                self._type_stats[ctype] = stats
            for source, stats_dict in data.get("source_stats", {}).items():
                stats = TypeStats()
                stats.total_shown = stats_dict.get("total_shown", 0)
                stats.total_clicked = stats_dict.get("total_clicked", 0)
                stats.total_ignored = stats_dict.get("total_ignored", 0)
                stats.total_executed = stats_dict.get("total_executed", 0)
                stats.acceptance_rate = stats_dict.get("acceptance_rate", 0.0)
                stats.priority_modifier = stats_dict.get("priority_modifier", 1.0)
                self._source_stats[source] = stats
            logger.info("Loaded feedback state from %s", self._persist_path)
        except Exception as e:
            logger.warning("Failed to load feedback state: %s", e)
