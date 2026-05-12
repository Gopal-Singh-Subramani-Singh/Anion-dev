#!/usr/bin/env python3
"""
assistant/session_metrics.py — Phase H++: Real-Usage Session Metrics

Tracks the 4 metrics that decide whether Anion survives real users:

  1. suggestion_acceptance_rate — % of suggestions clicked vs shown
  2. suggestion_ignore_rate    — % of suggestions ignored (shown > 5s, no click)
  3. nudge_usefulness           — % of nudges that led to action within 60s
  4. first_session_engagement   — did user interact within first 60s of session?

Also tracks per-persona adaptive signals:
  - hacker_friction_score      — latency of suggestion delivery
  - wow_moment_delivered       — did at least 1 surprising insight land this session?
  - trust_events               — count of grounded vs vague responses

HARD RULE: Every session must produce these metrics.
           If metrics are empty → system is not learning.
"""

import json
import logging
import os
import time
import threading
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

logger = logging.getLogger("anion-session-metrics")


@dataclass
class SessionSnapshot:
    """Metrics snapshot for a single session."""
    session_id: str = ""
    session_start: float = 0.0
    session_duration_sec: float = 0.0

    # Core 4 metrics
    suggestions_shown: int = 0
    suggestions_clicked: int = 0
    suggestions_ignored: int = 0
    suggestion_acceptance_rate: float = 0.0
    suggestion_ignore_rate: float = 0.0

    nudges_shown: int = 0
    nudges_actioned: int = 0
    nudge_usefulness: float = 0.0

    first_interaction_sec: float = -1.0  # -1 = no interaction yet
    first_session_engaged: bool = False   # True if interaction within 60s

    # Quality signals
    wow_moment_delivered: bool = False
    wow_moment_type: str = ""
    wow_moment_time: float = 0.0

    # Trust signals
    grounded_responses: int = 0
    vague_responses: int = 0
    uncertainty_admissions: int = 0
    trust_score: float = 1.0  # starts at 1.0, degrades on bad events

    # Performance signals
    suggestion_latencies_ms: List[float] = field(default_factory=list)
    avg_suggestion_latency_ms: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "session_id": self.session_id,
            "session_start": self.session_start,
            "session_duration_sec": self.session_duration_sec,
            # Core 4
            "suggestions_shown": self.suggestions_shown,
            "suggestions_clicked": self.suggestions_clicked,
            "suggestions_ignored": self.suggestions_ignored,
            "suggestion_acceptance_rate": round(self.suggestion_acceptance_rate, 3),
            "suggestion_ignore_rate": round(self.suggestion_ignore_rate, 3),
            "nudges_shown": self.nudges_shown,
            "nudges_actioned": self.nudges_actioned,
            "nudge_usefulness": round(self.nudge_usefulness, 3),
            "first_interaction_sec": round(self.first_interaction_sec, 1),
            "first_session_engaged": self.first_session_engaged,
            # Quality
            "wow_moment_delivered": self.wow_moment_delivered,
            "wow_moment_type": self.wow_moment_type,
            "trust_score": round(self.trust_score, 3),
            "grounded_responses": self.grounded_responses,
            "vague_responses": self.vague_responses,
            "uncertainty_admissions": self.uncertainty_admissions,
            # Performance
            "avg_suggestion_latency_ms": round(self.avg_suggestion_latency_ms, 1),
        }


# Thresholds from user simulation analysis
FIRST_IMPRESSION_WINDOW_SEC = 60.0     # First 60 seconds decide everything
SUGGESTION_IGNORE_THRESHOLD_SEC = 5.0  # Shown > 5s with no click = ignored
NUDGE_ACTION_WINDOW_SEC = 60.0         # Nudge → action within 60s = useful
TRUST_DECAY_PER_VAGUE = 0.15           # Trust drops 15% per vague response
TRUST_DECAY_PER_HALLUCINATION = 0.35   # Trust drops 35% per hallucination
TRUST_RECOVERY_PER_GROUNDED = 0.05     # Trust recovers 5% per grounded response


class SessionMetrics:
    """Real-usage session metrics tracker.

    Tracks the exact metrics that determine whether each of the 5 user
    types (Hacker, Curious, Normal, Skeptic, Busy) would retain.

    Usage:
        metrics = SessionMetrics(persist_dir="~/.anion/metrics/")
        metrics.on_session_start()
        metrics.on_suggestion_shown(label, latency_ms)
        metrics.on_suggestion_clicked(label)
        ...
        snapshot = metrics.get_snapshot()
    """

    def __init__(self, persist_dir: Optional[str] = None):
        self._lock = threading.Lock()
        self._persist_dir = os.path.expanduser(persist_dir) if persist_dir else None
        self._current = SessionSnapshot()
        self._session_active = False

        # Tracking state for pending suggestions/nudges
        self._pending_suggestions: Dict[str, float] = {}  # label → shown_time
        self._pending_nudges: Dict[str, float] = {}  # nudge_type → shown_time

        # Historical snapshots (last N sessions)
        self._history: List[SessionSnapshot] = []
        self._max_history = 50

        if self._persist_dir:
            self._load_history()

    def on_session_start(self, session_id: str = ""):
        """Called when a new session begins."""
        with self._lock:
            if self._session_active and self._current.session_start > 0:
                # Auto-close previous session
                self._close_session()

            self._current = SessionSnapshot(
                session_id=session_id or f"s_{int(time.time())}",
                session_start=time.time(),
            )
            self._pending_suggestions.clear()
            self._pending_nudges.clear()
            self._session_active = True

    def on_first_interaction(self):
        """Called on the user's first interaction in this session."""
        with self._lock:
            if self._current.first_interaction_sec < 0 and self._current.session_start > 0:
                elapsed = time.time() - self._current.session_start
                self._current.first_interaction_sec = elapsed
                self._current.first_session_engaged = (elapsed <= FIRST_IMPRESSION_WINDOW_SEC)
                logger.info(
                    "METRICS first_interaction: %.1fs (engaged=%s)",
                    elapsed, self._current.first_session_engaged,
                )

    # ── Suggestion Tracking ─────────────────────────────────────────────────

    def on_suggestion_shown(self, label: str, latency_ms: float = 0.0):
        """Record that a suggestion was shown to the user."""
        with self._lock:
            self._current.suggestions_shown += 1
            self._pending_suggestions[label] = time.time()
            if latency_ms > 0:
                self._current.suggestion_latencies_ms.append(latency_ms)
                self._recalculate_latency()
            self._recalculate_suggestion_rates()

    def on_suggestion_clicked(self, label: str):
        """Record that a suggestion was clicked."""
        with self._lock:
            self._current.suggestions_clicked += 1
            self._pending_suggestions.pop(label, None)
            self._recalculate_suggestion_rates()

            # Check if this is first interaction
            if self._current.first_interaction_sec < 0 and self._current.session_start > 0:
                elapsed = time.time() - self._current.session_start
                self._current.first_interaction_sec = elapsed
                self._current.first_session_engaged = (elapsed <= FIRST_IMPRESSION_WINDOW_SEC)

    def on_suggestion_ignored(self, label: str):
        """Record that a suggestion was ignored (shown > threshold without click)."""
        with self._lock:
            shown_time = self._pending_suggestions.pop(label, 0)
            if shown_time and (time.time() - shown_time) >= SUGGESTION_IGNORE_THRESHOLD_SEC:
                self._current.suggestions_ignored += 1
            self._recalculate_suggestion_rates()

    def check_stale_suggestions(self):
        """Check for suggestions that have gone stale (auto-ignore)."""
        with self._lock:
            now = time.time()
            stale = [
                label for label, shown_time in self._pending_suggestions.items()
                if (now - shown_time) >= SUGGESTION_IGNORE_THRESHOLD_SEC
            ]
            for label in stale:
                self._pending_suggestions.pop(label, None)
                self._current.suggestions_ignored += 1
            if stale:
                self._recalculate_suggestion_rates()

    # ── Nudge Tracking ───────────────────────────────────────────────────────

    def on_nudge_shown(self, nudge_type: str):
        """Record that a nudge was shown."""
        with self._lock:
            self._current.nudges_shown += 1
            self._pending_nudges[nudge_type] = time.time()
            self._recalculate_nudge_rate()

    def on_nudge_actioned(self, nudge_type: str):
        """Record that a nudge was acted upon."""
        with self._lock:
            shown_time = self._pending_nudges.pop(nudge_type, 0)
            if shown_time and (time.time() - shown_time) <= NUDGE_ACTION_WINDOW_SEC:
                self._current.nudges_actioned += 1
            self._recalculate_nudge_rate()

    # ── Wow Moment Tracking ──────────────────────────────────────────────────

    def on_wow_moment(self, wow_type: str):
        """Record that a wow moment was delivered this session.

        wow_type: "first_experience", "perfect_prediction", "unexpected_insight"
        """
        with self._lock:
            if not self._current.wow_moment_delivered:
                self._current.wow_moment_delivered = True
                self._current.wow_moment_type = wow_type
                self._current.wow_moment_time = time.time()
                logger.info("METRICS wow_moment: type=%s", wow_type)

    # ── Trust Tracking ───────────────────────────────────────────────────────

    def on_grounded_response(self):
        """Record a grounded (evidence-based) response."""
        with self._lock:
            self._current.grounded_responses += 1
            self._current.trust_score = min(
                1.0, self._current.trust_score + TRUST_RECOVERY_PER_GROUNDED
            )

    def on_vague_response(self):
        """Record a vague/generic response. Trust drops."""
        with self._lock:
            self._current.vague_responses += 1
            self._current.trust_score = max(
                0.0, self._current.trust_score - TRUST_DECAY_PER_VAGUE
            )
            logger.warning(
                "METRICS trust_decay: vague response (trust=%.2f)",
                self._current.trust_score,
            )

    def on_uncertainty_admission(self):
        """Record that the system admitted uncertainty (this is GOOD for trust)."""
        with self._lock:
            self._current.uncertainty_admissions += 1
            # Admitting uncertainty is actually trust-positive
            self._current.trust_score = min(
                1.0, self._current.trust_score + TRUST_RECOVERY_PER_GROUNDED
            )

    def on_hallucination_detected(self):
        """Record a hallucination. Trust drops HARD."""
        with self._lock:
            self._current.trust_score = max(
                0.0, self._current.trust_score - TRUST_DECAY_PER_HALLUCINATION
            )
            logger.error(
                "METRICS trust_decay: HALLUCINATION (trust=%.2f)",
                self._current.trust_score,
            )

    # ── Session Lifecycle ────────────────────────────────────────────────────

    def on_session_end(self):
        """Called when the session ends. Persists metrics."""
        with self._lock:
            if self._session_active:
                self._close_session()

    def get_snapshot(self) -> Dict[str, Any]:
        """Get current session metrics snapshot."""
        with self._lock:
            if self._current.session_start > 0:
                self._current.session_duration_sec = time.time() - self._current.session_start
            return self._current.to_dict()

    def get_history(self, limit: int = 10) -> List[Dict[str, Any]]:
        """Get historical session metrics."""
        with self._lock:
            return [s.to_dict() for s in self._history[-limit:]]

    def get_aggregate_health(self) -> Dict[str, Any]:
        """Get aggregate health metrics across recent sessions.

        This is the "Would I click this suggestion right now?" metric.
        """
        with self._lock:
            recent = self._history[-10:] if self._history else []
            if not recent:
                return {
                    "sessions_tracked": 0,
                    "overall_acceptance_rate": 0.0,
                    "overall_ignore_rate": 0.0,
                    "overall_nudge_usefulness": 0.0,
                    "first_session_engagement_rate": 0.0,
                    "wow_delivery_rate": 0.0,
                    "avg_trust_score": 1.0,
                    "health_grade": "N/A",
                }

            total_shown = sum(s.suggestions_shown for s in recent)
            total_clicked = sum(s.suggestions_clicked for s in recent)
            total_ignored = sum(s.suggestions_ignored for s in recent)
            total_nudges = sum(s.nudges_shown for s in recent)
            total_actioned = sum(s.nudges_actioned for s in recent)
            engaged = sum(1 for s in recent if s.first_session_engaged)
            wow = sum(1 for s in recent if s.wow_moment_delivered)
            avg_trust = sum(s.trust_score for s in recent) / len(recent)

            acceptance = total_clicked / total_shown if total_shown > 0 else 0.0
            ignore = total_ignored / total_shown if total_shown > 0 else 0.0
            usefulness = total_actioned / total_nudges if total_nudges > 0 else 0.0
            engage_rate = engaged / len(recent)
            wow_rate = wow / len(recent)

            # Health grade based on user simulation thresholds
            score = (
                acceptance * 0.30 +
                (1.0 - ignore) * 0.20 +
                usefulness * 0.15 +
                engage_rate * 0.20 +
                wow_rate * 0.15
            )

            if score >= 0.75:
                grade = "A"  # Exceptional
            elif score >= 0.60:
                grade = "B"  # Good
            elif score >= 0.45:
                grade = "C"  # Needs improvement
            elif score >= 0.30:
                grade = "D"  # At risk
            else:
                grade = "F"  # Failing

            return {
                "sessions_tracked": len(recent),
                "overall_acceptance_rate": round(acceptance, 3),
                "overall_ignore_rate": round(ignore, 3),
                "overall_nudge_usefulness": round(usefulness, 3),
                "first_session_engagement_rate": round(engage_rate, 3),
                "wow_delivery_rate": round(wow_rate, 3),
                "avg_trust_score": round(avg_trust, 3),
                "health_grade": grade,
            }

    # ── Persona-Specific Risk Assessment ──────────────────────────────────────

    def get_persona_risks(self) -> Dict[str, Any]:
        """Assess risk for each of the 5 user personas.

        Returns per-persona retention risk based on current metrics.
        """
        snap = self._current
        health = self.get_aggregate_health()

        risks = {
            "hacker_power_dev": {
                "risk": "high" if snap.avg_suggestion_latency_ms > 200 else (
                    "medium" if snap.suggestions_ignored > snap.suggestions_clicked else "low"
                ),
                "reasons": [],
            },
            "curious_engineer": {
                "risk": "medium" if not snap.wow_moment_delivered else "low",
                "reasons": [],
            },
            "normal_dev": {
                "risk": "high" if snap.suggestion_ignore_rate > 0.6 else (
                    "medium" if not snap.first_session_engaged else "low"
                ),
                "reasons": [],
            },
            "skeptic": {
                "risk": "high" if snap.trust_score < 0.5 else (
                    "medium" if snap.vague_responses > 0 else "low"
                ),
                "reasons": [],
            },
            "busy_human": {
                "risk": "high" if snap.suggestions_shown > 5 and snap.suggestion_acceptance_rate < 0.2 else "low",
                "reasons": [],
            },
        }

        # Add specific reasons
        if snap.avg_suggestion_latency_ms > 200:
            risks["hacker_power_dev"]["reasons"].append(
                f"High suggestion latency: {snap.avg_suggestion_latency_ms:.0f}ms"
            )
        if snap.suggestions_ignored > snap.suggestions_clicked:
            risks["hacker_power_dev"]["reasons"].append("More suggestions ignored than clicked")

        if not snap.wow_moment_delivered:
            risks["curious_engineer"]["reasons"].append("No wow moment delivered yet")
        if snap.vague_responses > 0:
            risks["curious_engineer"]["reasons"].append(f"{snap.vague_responses} vague responses erode trust")

        if snap.suggestion_ignore_rate > 0.6:
            risks["normal_dev"]["reasons"].append(
                f"Ignore rate too high: {snap.suggestion_ignore_rate:.0%}"
            )
        if not snap.first_session_engaged:
            risks["normal_dev"]["reasons"].append("No engagement in first 60 seconds")

        if snap.trust_score < 0.5:
            risks["skeptic"]["reasons"].append(f"Trust score critically low: {snap.trust_score:.2f}")
        if snap.vague_responses > 0:
            risks["skeptic"]["reasons"].append(f"{snap.vague_responses} vague responses")

        if snap.suggestions_shown > 5 and snap.suggestion_acceptance_rate < 0.2:
            risks["busy_human"]["reasons"].append("Too many suggestions shown with low acceptance")

        return risks

    # ── Internal Methods ─────────────────────────────────────────────────────

    def _recalculate_suggestion_rates(self):
        """Recalculate suggestion acceptance and ignore rates."""
        shown = self._current.suggestions_shown
        if shown > 0:
            self._current.suggestion_acceptance_rate = self._current.suggestions_clicked / shown
            self._current.suggestion_ignore_rate = self._current.suggestions_ignored / shown
        else:
            self._current.suggestion_acceptance_rate = 0.0
            self._current.suggestion_ignore_rate = 0.0

    def _recalculate_nudge_rate(self):
        """Recalculate nudge usefulness rate."""
        shown = self._current.nudges_shown
        if shown > 0:
            self._current.nudge_usefulness = self._current.nudges_actioned / shown
        else:
            self._current.nudge_usefulness = 0.0

    def _recalculate_latency(self):
        """Recalculate average suggestion latency."""
        lats = self._current.suggestion_latencies_ms
        if lats:
            self._current.avg_suggestion_latency_ms = sum(lats) / len(lats)
        else:
            self._current.avg_suggestion_latency_ms = 0.0

    def _close_session(self):
        """Close the current session and persist."""
        self._current.session_duration_sec = time.time() - self._current.session_start
        self._history.append(self._current)
        if len(self._history) > self._max_history:
            self._history = self._history[-self._max_history:]
        self._persist_session(self._current)
        self._session_active = False
        logger.info(
            "METRICS session_closed: id=%s duration=%.0fs acceptance=%.2f ignore=%.2f wow=%s trust=%.2f",
            self._current.session_id,
            self._current.session_duration_sec,
            self._current.suggestion_acceptance_rate,
            self._current.suggestion_ignore_rate,
            self._current.wow_moment_delivered,
            self._current.trust_score,
        )

    def _persist_session(self, snap: SessionSnapshot):
        """Persist session snapshot to disk."""
        if not self._persist_dir:
            return
        try:
            os.makedirs(self._persist_dir, exist_ok=True)
            path = os.path.join(self._persist_dir, f"{snap.session_id}.json")
            with open(path, "w") as f:
                json.dump(snap.to_dict(), f, indent=2)
        except Exception as e:
            logger.warning("Failed to persist session metrics: %s", e)

    def _load_history(self):
        """Load historical sessions from disk."""
        if not self._persist_dir or not os.path.isdir(self._persist_dir):
            return
        try:
            files = sorted(
                [f for f in os.listdir(self._persist_dir) if f.endswith(".json")],
            )
            for fname in files[-self._max_history:]:
                try:
                    with open(os.path.join(self._persist_dir, fname)) as f:
                        data = json.load(f)
                    snap = SessionSnapshot(
                        session_id=data.get("session_id", ""),
                        session_start=data.get("session_start", 0),
                        session_duration_sec=data.get("session_duration_sec", 0),
                        suggestions_shown=data.get("suggestions_shown", 0),
                        suggestions_clicked=data.get("suggestions_clicked", 0),
                        suggestions_ignored=data.get("suggestions_ignored", 0),
                        suggestion_acceptance_rate=data.get("suggestion_acceptance_rate", 0),
                        suggestion_ignore_rate=data.get("suggestion_ignore_rate", 0),
                        nudges_shown=data.get("nudges_shown", 0),
                        nudges_actioned=data.get("nudges_actioned", 0),
                        nudge_usefulness=data.get("nudge_usefulness", 0),
                        first_interaction_sec=data.get("first_interaction_sec", -1),
                        first_session_engaged=data.get("first_session_engaged", False),
                        wow_moment_delivered=data.get("wow_moment_delivered", False),
                        wow_moment_type=data.get("wow_moment_type", ""),
                        trust_score=data.get("trust_score", 1.0),
                        grounded_responses=data.get("grounded_responses", 0),
                        vague_responses=data.get("vague_responses", 0),
                        uncertainty_admissions=data.get("uncertainty_admissions", 0),
                        avg_suggestion_latency_ms=data.get("avg_suggestion_latency_ms", 0),
                    )
                    self._history.append(snap)
                except Exception:
                    pass
            logger.info("Loaded %d historical session metrics", len(self._history))
        except Exception as e:
            logger.warning("Failed to load session metrics history: %s", e)
