#!/usr/bin/env python3
"""
assistant/validation.py — Phase R: Validation Engine

PURPOSE: Check if system behavior is actually good.

Tracks every suggestion, nudge, and activation to measure:
  - suggestion_acceptance_rate: % of shown suggestions that were clicked
  - nudge_effectiveness: % of nudges that led to action
  - wow_rate: % of sessions with a "wow" moment
  - trust_breaks: count of times system was wrong/annoying
  - activation_accuracy: % of activations that were useful

Metrics feed into the Policy Refinement Engine to auto-adjust behavior.

RULE: System must improve from usage, not manual tuning only.
"""

import json
import logging
import os
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

logger = logging.getLogger("anion-validation")


@dataclass
class ValidationEvent:
    """A tracked behavior event for validation."""
    event_type: str        # suggestion, nudge, activation, wow, trust_break
    label: str             # identifier
    shown: bool = True
    clicked: bool = False
    ignored: bool = False
    useful: bool = False   # user confirmed it was useful
    timestamp: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "event_type": self.event_type,
            "label": self.label,
            "shown": self.shown,
            "clicked": self.clicked,
            "ignored": self.ignored,
            "useful": self.useful,
            "timestamp": self.timestamp,
        }


@dataclass
class ValidationMetrics:
    """Aggregated validation metrics."""
    suggestion_acceptance_rate: float = 0.0
    nudge_effectiveness: float = 0.0
    wow_rate: float = 0.0
    trust_breaks: int = 0
    activation_accuracy: float = 0.0
    total_suggestions_shown: int = 0
    total_suggestions_clicked: int = 0
    total_nudges_shown: int = 0
    total_nudges_useful: int = 0
    total_activations: int = 0
    total_activations_useful: int = 0
    total_sessions: int = 0
    total_wow_sessions: int = 0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "suggestion_acceptance_rate": round(self.suggestion_acceptance_rate, 3),
            "nudge_effectiveness": round(self.nudge_effectiveness, 3),
            "wow_rate": round(self.wow_rate, 3),
            "trust_breaks": self.trust_breaks,
            "activation_accuracy": round(self.activation_accuracy, 3),
            "total_suggestions_shown": self.total_suggestions_shown,
            "total_suggestions_clicked": self.total_suggestions_clicked,
            "total_nudges_shown": self.total_nudges_shown,
            "total_nudges_useful": self.total_nudges_useful,
            "total_activations": self.total_activations,
            "total_activations_useful": self.total_activations_useful,
            "total_sessions": self.total_sessions,
            "total_wow_sessions": self.total_wow_sessions,
        }


class ValidationEngine:
    """Tracks system behavior outcomes and computes quality metrics.

    Integration:
      - Receives events from HTTP bridge (shown/clicked/ignored)
      - Computes metrics for Policy Refinement Engine
      - Persists state to disk for cross-session tracking
    """

    def __init__(self, persist_path: Optional[str] = None):
        self._events: List[ValidationEvent] = []
        self._metrics = ValidationMetrics()
        self._lock = threading.Lock()
        self._persist_path = persist_path

        if persist_path:
            self._load_state()

    def record_suggestion_shown(self, label: str) -> str:
        """Record a suggestion was shown. Returns event_id."""
        with self._lock:
            event = ValidationEvent(
                event_type="suggestion", label=label,
                shown=True, timestamp=time.time())
            self._events.append(event)
            self._metrics.total_suggestions_shown += 1
            self._recalculate()
            return str(len(self._events) - 1)

    def record_suggestion_clicked(self, event_id: str):
        """Record a suggestion was clicked."""
        with self._lock:
            ev = self._get_event(event_id)
            if ev and ev.event_type == "suggestion" and not ev.clicked:
                ev.clicked = True
                self._metrics.total_suggestions_clicked += 1
                self._recalculate()

    def record_suggestion_ignored(self, event_id: str):
        """Record a suggestion was ignored."""
        with self._lock:
            ev = self._get_event(event_id)
            if ev and ev.event_type == "suggestion" and not ev.ignored:
                ev.ignored = True
                self._recalculate()

    def record_nudge_shown(self, label: str) -> str:
        with self._lock:
            event = ValidationEvent(
                event_type="nudge", label=label,
                shown=True, timestamp=time.time())
            self._events.append(event)
            self._metrics.total_nudges_shown += 1
            self._recalculate()
            return str(len(self._events) - 1)

    def record_nudge_useful(self, event_id: str):
        with self._lock:
            ev = self._get_event(event_id)
            if ev and ev.event_type == "nudge" and not ev.useful:
                ev.useful = True
                self._metrics.total_nudges_useful += 1
                self._recalculate()

    def record_activation(self, feature: str, was_useful: bool = False) -> str:
        with self._lock:
            event = ValidationEvent(
                event_type="activation", label=feature,
                shown=True, useful=was_useful, timestamp=time.time())
            self._events.append(event)
            self._metrics.total_activations += 1
            if was_useful:
                self._metrics.total_activations_useful += 1
            self._recalculate()
            return str(len(self._events) - 1)

    def record_activation_useful(self, event_id: str):
        with self._lock:
            ev = self._get_event(event_id)
            if ev and ev.event_type == "activation" and not ev.useful:
                ev.useful = True
                self._metrics.total_activations_useful += 1
                self._recalculate()

    def record_wow_moment(self):
        with self._lock:
            self._metrics.total_wow_sessions += 1
            self._recalculate()

    def record_trust_break(self, reason: str = ""):
        with self._lock:
            self._metrics.trust_breaks += 1
            event = ValidationEvent(
                event_type="trust_break", label=reason,
                timestamp=time.time())
            self._events.append(event)
            self._recalculate()
            logger.warning("TRUST_BREAK recorded: %s", reason)

    def record_session_start(self):
        with self._lock:
            self._metrics.total_sessions += 1
            self._recalculate()

    def get_metrics(self) -> ValidationMetrics:
        with self._lock:
            return ValidationMetrics(**self._metrics.to_dict())

    def get_metrics_dict(self) -> Dict[str, Any]:
        with self._lock:
            return self._metrics.to_dict()

    def _get_event(self, event_id: str) -> Optional[ValidationEvent]:
        try:
            idx = int(event_id)
            if 0 <= idx < len(self._events):
                return self._events[idx]
        except (ValueError, IndexError):
            pass
        return None

    def _recalculate(self):
        m = self._metrics
        if m.total_suggestions_shown > 0:
            m.suggestion_acceptance_rate = m.total_suggestions_clicked / m.total_suggestions_shown
        if m.total_nudges_shown > 0:
            m.nudge_effectiveness = m.total_nudges_useful / m.total_nudges_shown
        if m.total_sessions > 0:
            m.wow_rate = m.total_wow_sessions / m.total_sessions
        if m.total_activations > 0:
            m.activation_accuracy = m.total_activations_useful / m.total_activations
        self._persist_state()

    def _persist_state(self):
        if not self._persist_path:
            return
        try:
            os.makedirs(os.path.dirname(self._persist_path), exist_ok=True)
            with open(self._persist_path, "w") as f:
                json.dump(self._metrics.to_dict(), f, indent=2)
        except Exception as e:
            logger.warning("Failed to persist validation state: %s", e)

    def _load_state(self):
        if not self._persist_path or not os.path.exists(self._persist_path):
            return
        try:
            with open(self._persist_path) as f:
                data = json.load(f)
            for key, value in data.items():
                if hasattr(self._metrics, key):
                    setattr(self._metrics, key, value)
            logger.info("Loaded validation state from %s", self._persist_path)
        except Exception as e:
            logger.warning("Failed to load validation state: %s", e)
