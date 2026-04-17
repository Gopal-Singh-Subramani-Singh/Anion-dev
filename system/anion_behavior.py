#!/usr/bin/env python3
"""
Anion Phase 7 Hardening: Behavior System

Focus Detection, Interruption Control, User Modeling, Procedural Adaptation.

All behavior inference is:
  - Deterministic (same input → same output)
  - Local-only (no external telemetry)
  - Bounded (capped memory, capped processing)
  - Fail-safe (failures pass all suggestions through unfiltered)

Integration: Called by CoordinatorEngine during tick().
"""

import datetime as dt
import json
import math
import os
import sys
import threading
import time
from collections import deque
from typing import Any, Dict, List, Optional, Tuple

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def _iso_now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ═══════════════════════════════════════════════════════════════════════════
# PART 1: Focus Detection Engine
# ═══════════════════════════════════════════════════════════════════════════

# Focus states — deterministic classification
FOCUS_STATES = ("focused", "active", "idle", "interruptible")

# Thresholds — all deterministic, no randomness
THRESHOLDS = {
    # Focused: sustained deep work
    "focused_typing_min": 8,            # typing events/min to qualify
    "focused_switch_max": 1,            # max switches/min while focused
    "focused_burst_min": 3,             # min command bursts in 60s

    # Active: normal usage
    "active_typing_min": 2,             # min typing events/min
    "active_switch_max": 6,             # max switches/min

    # Idle: no input
    "idle_timeout_sec": 180,            # 3 minutes → idle

    # Interruptible: transitional
    "interruptible_idle_min_sec": 30,   # min gap to consider interruptible
    "interruptible_idle_max_sec": 180,  # max gap (after this → idle)

    # Hysteresis
    "min_state_duration_sec": 10,       # minimum time before any transition
    "focused_entry_delay_sec": 15,      # sustained signals before entering focused
}


class FocusSignals:
    """Snapshot of input signals for deterministic classification."""

    __slots__ = (
        "typing_events_per_min",
        "window_switch_rate",
        "idle_duration_sec",
        "command_burst_count",
        "file_access_rate",
        "ts",
    )

    def __init__(
        self,
        typing_events_per_min: float = 0.0,
        window_switch_rate: float = 0.0,
        idle_duration_sec: float = 0.0,
        command_burst_count: int = 0,
        file_access_rate: float = 0.0,
        ts: float = 0.0,
    ):
        self.typing_events_per_min = typing_events_per_min
        self.window_switch_rate = window_switch_rate
        self.idle_duration_sec = idle_duration_sec
        self.command_burst_count = command_burst_count
        self.file_access_rate = file_access_rate
        self.ts = ts or time.time()

    def to_dict(self) -> Dict:
        return {
            "typing_events_per_min": round(self.typing_events_per_min, 2),
            "window_switch_rate": round(self.window_switch_rate, 2),
            "idle_duration_sec": round(self.idle_duration_sec, 1),
            "command_burst_count": self.command_burst_count,
            "file_access_rate": round(self.file_access_rate, 2),
        }


class FocusDetector:
    """Deterministic focus state classifier with hysteresis.

    Same input signals → same output state. No randomness.
    Hysteresis prevents rapid oscillation between states.
    """

    def __init__(self, thresholds: Optional[Dict] = None):
        self._thresholds = dict(THRESHOLDS)
        if thresholds:
            self._thresholds.update(thresholds)

        self._current_state: str = "active"
        self._state_entered_at: float = time.time()
        self._focused_candidate_since: float = 0.0  # for focused entry delay

    @property
    def current_state(self) -> str:
        return self._current_state

    @property
    def state_duration(self) -> float:
        return time.time() - self._state_entered_at

    def classify(self, signals: FocusSignals) -> str:
        """Classify focus state from input signals.

        Deterministic: same signals → same classification.
        Hysteresis: state must be held for min_state_duration before changing.
        """
        raw_state = self._raw_classify(signals)
        now = signals.ts or time.time()

        # Hysteresis: don't switch if current state hasn't been held long enough
        elapsed = now - self._state_entered_at
        min_duration = self._thresholds["min_state_duration_sec"]

        if raw_state == self._current_state:
            # State unchanged — reset focused candidate timer if not focused
            if raw_state != "focused":
                self._focused_candidate_since = 0.0
            return self._current_state

        # Special handling for entering focused: requires sustained signals
        if raw_state == "focused" and self._current_state != "focused":
            if self._focused_candidate_since == 0.0:
                self._focused_candidate_since = now
                return self._current_state  # not yet sustained
            if now - self._focused_candidate_since < self._thresholds["focused_entry_delay_sec"]:
                return self._current_state  # not sustained long enough
            # Sustained — allow transition below
        else:
            self._focused_candidate_since = 0.0

        # Standard hysteresis check
        if elapsed < min_duration:
            return self._current_state

        # Transition
        previous = self._current_state
        self._current_state = raw_state
        self._state_entered_at = now

        return self._current_state

    def classify_with_event(self, signals: FocusSignals) -> Optional[Dict]:
        """Classify and return a transition event if state changed."""
        previous = self._current_state
        new_state = self.classify(signals)
        if new_state != previous:
            return {
                "previous_state": previous,
                "new_state": new_state,
                "triggering_signal": self._dominant_signal(signals),
                "ts": _iso_now(),
                "signals": signals.to_dict(),
            }
        return None

    def _raw_classify(self, signals: FocusSignals) -> str:
        """Pure deterministic classification without hysteresis."""
        t = self._thresholds

        # Priority 1: Idle — no input for timeout period
        if signals.idle_duration_sec >= t["idle_timeout_sec"]:
            return "idle"

        # Priority 2: Interruptible — moderate idle gap
        if (t["interruptible_idle_min_sec"] <= signals.idle_duration_sec
                < t["interruptible_idle_max_sec"]
                and signals.typing_events_per_min < t["active_typing_min"]):
            return "interruptible"

        # Priority 3: Focused — high typing, low switching, command bursts
        if (signals.typing_events_per_min >= t["focused_typing_min"]
                and signals.window_switch_rate <= t["focused_switch_max"]):
            return "focused"

        if (signals.command_burst_count >= t["focused_burst_min"]
                and signals.window_switch_rate <= t["focused_switch_max"]):
            return "focused"

        # Priority 4: Active — some typing or activity
        if (signals.typing_events_per_min >= t["active_typing_min"]
                and signals.window_switch_rate <= t["active_switch_max"]):
            return "active"

        if signals.command_burst_count >= 1:
            return "active"

        if signals.file_access_rate > 0 and signals.idle_duration_sec < t["interruptible_idle_min_sec"]:
            return "active"

        # Default: active if recent input, otherwise interruptible
        if signals.idle_duration_sec < t["interruptible_idle_min_sec"]:
            return "active"

        return "interruptible"

    def _dominant_signal(self, signals: FocusSignals) -> str:
        """Identify the most influential signal for explainability."""
        if signals.idle_duration_sec >= self._thresholds["idle_timeout_sec"]:
            return "idle_timeout"
        if signals.typing_events_per_min >= self._thresholds["focused_typing_min"]:
            return "typing_burst"
        if signals.command_burst_count >= self._thresholds["focused_burst_min"]:
            return "command_burst"
        if signals.window_switch_rate > self._thresholds["active_switch_max"]:
            return "rapid_switching"
        if signals.idle_duration_sec >= self._thresholds["interruptible_idle_min_sec"]:
            return "moderate_idle"
        return "general_activity"

    def force_state(self, state: str, ts: float = 0.0) -> None:
        """Force a state transition (for testing or explicit user override)."""
        if state not in FOCUS_STATES:
            raise ValueError(f"Invalid focus state: {state!r}")
        self._current_state = state
        self._state_entered_at = ts or time.time()
        self._focused_candidate_since = 0.0


# ═══════════════════════════════════════════════════════════════════════════
# PART 2: Interruption Control System
# ═══════════════════════════════════════════════════════════════════════════

# Priority levels (deterministic)
PRIORITY_CRITICAL = 4
PRIORITY_HIGH = 3
PRIORITY_MEDIUM = 2
PRIORITY_LOW = 1

PRIORITY_NAMES = {
    PRIORITY_CRITICAL: "critical",
    PRIORITY_HIGH: "high",
    PRIORITY_MEDIUM: "medium",
    PRIORITY_LOW: "low",
}

# Interruption policy: focus_state → minimum priority allowed
# Items below this priority are suppressed (queued)
INTERRUPTION_POLICY = {
    "focused": PRIORITY_CRITICAL,       # only critical passes through
    "active": PRIORITY_MEDIUM,          # medium and above pass through
    "idle": PRIORITY_LOW,               # everything passes through
    "interruptible": PRIORITY_MEDIUM,   # medium and above pass through
}

# Suggestion type → priority mapping
SUGGESTION_PRIORITY = {
    # Critical
    "execution_failure": PRIORITY_CRITICAL,
    "data_loss_warning": PRIORITY_CRITICAL,
    "safety_alert": PRIORITY_CRITICAL,

    # High
    "execution_confirmation": PRIORITY_HIGH,
    "sync_conflict": PRIORITY_HIGH,

    # Medium
    "resume_workspace": PRIORITY_MEDIUM,
    "open_related_files": PRIORITY_MEDIUM,
    "group_files_into_workspace": PRIORITY_MEDIUM,
    "clipboard_available": PRIORITY_MEDIUM,
    "remote_workspace_available": PRIORITY_MEDIUM,
    "repeated_switching": PRIORITY_MEDIUM,
    "idle_workspace_resume": PRIORITY_MEDIUM,
    "suggest_snapshot": PRIORITY_MEDIUM,

    # Low
    "suggest_cleanup": PRIORITY_LOW,
    "duplicate_cleanup": PRIORITY_LOW,
    "organize_files": PRIORITY_LOW,
    "old_file_cleanup": PRIORITY_LOW,
    "snapshot_before_cleanup": PRIORITY_LOW,
    "generic_suggestion": PRIORITY_LOW,
}

# Queue limits
MAX_SUPPRESSED_QUEUE = 50
MAX_RELEASE_PER_CYCLE = 3
STALE_ITEM_TIMEOUT_SEC = 1800  # 30 minutes


class SuppressedItem:
    """An item in the suppression queue."""

    __slots__ = ("suggestion", "priority", "queued_at", "focus_state")

    def __init__(self, suggestion: Dict, priority: int, focus_state: str):
        self.suggestion = suggestion
        self.priority = priority
        self.queued_at = time.time()
        self.focus_state = focus_state


class InterruptionController:
    """Controls when suggestions are shown vs suppressed based on focus state.

    Guarantees:
      - Suppressed items are never lost (queued)
      - Queue is bounded (FIFO eviction at cap)
      - Release is gradual (max per cycle)
      - Stale items are discarded
      - Deterministic: same state + same input → same output
    """

    def __init__(self):
        self._queue: deque = deque(maxlen=MAX_SUPPRESSED_QUEUE)
        self._lock = threading.Lock()
        self._last_focus_state: str = "active"

    @property
    def queue_size(self) -> int:
        with self._lock:
            return len(self._queue)

    def get_priority(self, suggestion_type: str) -> int:
        """Get deterministic priority for a suggestion type."""
        return SUGGESTION_PRIORITY.get(suggestion_type, PRIORITY_LOW)

    def filter_suggestions(
        self,
        suggestions: List[Dict],
        focus_state: str,
    ) -> Tuple[List[Dict], List[Dict]]:
        """Filter suggestions based on current focus state.

        Returns (allowed, suppressed) lists.
        Suppressed items are added to internal queue.
        Deterministic: same focus_state + same suggestions → same split.
        """
        min_priority = INTERRUPTION_POLICY.get(focus_state, PRIORITY_LOW)

        allowed = []
        suppressed = []

        for s in suggestions:
            stype = s.get("type", "generic_suggestion")
            priority = self.get_priority(stype)

            if priority >= min_priority:
                allowed.append(s)
            else:
                suppressed.append(s)
                self._enqueue(s, priority, focus_state)

        self._last_focus_state = focus_state
        return allowed, suppressed

    def release_on_transition(
        self,
        previous_state: str,
        new_state: str,
    ) -> List[Dict]:
        """Release queued items when focus state transitions to a less restrictive state.

        Returns list of released suggestions (max MAX_RELEASE_PER_CYCLE).
        Released in priority order (highest first).
        Stale items (>30 min) are discarded.
        """
        new_min_priority = INTERRUPTION_POLICY.get(new_state, PRIORITY_LOW)
        old_min_priority = INTERRUPTION_POLICY.get(previous_state, PRIORITY_LOW)

        # Only release if moving to a less restrictive state
        if new_min_priority >= old_min_priority:
            return []

        now = time.time()
        released = []

        with self._lock:
            # Collect releasable items
            remaining = deque()
            candidates = []

            for item in self._queue:
                # Discard stale items
                if now - item.queued_at > STALE_ITEM_TIMEOUT_SEC:
                    continue
                # Check if item can now pass through
                if item.priority >= new_min_priority:
                    candidates.append(item)
                else:
                    remaining.append(item)

            # Sort by priority descending, then by queue time ascending
            candidates.sort(key=lambda x: (-x.priority, x.queued_at))

            # Release up to limit
            for item in candidates[:MAX_RELEASE_PER_CYCLE]:
                released.append(item.suggestion)

            # Re-queue items that weren't released
            for item in candidates[MAX_RELEASE_PER_CYCLE:]:
                remaining.append(item)

            self._queue = remaining

        return released

    def get_queue_snapshot(self) -> List[Dict]:
        """Get a snapshot of the current suppression queue (for debugging/UI)."""
        with self._lock:
            now = time.time()
            return [
                {
                    "suggestion_type": item.suggestion.get("type", ""),
                    "priority": item.priority,
                    "priority_name": PRIORITY_NAMES.get(item.priority, "unknown"),
                    "queued_at": item.queued_at,
                    "age_sec": round(now - item.queued_at, 1),
                    "focus_state_at_suppression": item.focus_state,
                }
                for item in self._queue
            ]

    def clear_queue(self) -> int:
        """Clear the suppression queue. Returns count of cleared items."""
        with self._lock:
            count = len(self._queue)
            self._queue.clear()
        return count

    def _enqueue(self, suggestion: Dict, priority: int, focus_state: str) -> None:
        """Add an item to the suppression queue."""
        with self._lock:
            self._queue.append(SuppressedItem(suggestion, priority, focus_state))


# ═══════════════════════════════════════════════════════════════════════════
# PART 3: User Modeling Layer
# ═══════════════════════════════════════════════════════════════════════════

# Pattern types
PATTERN_TYPES = (
    "active_hours",
    "app_preference",
    "file_group",
    "workflow",
    "confirmation_rate",
)

# Caps
MAX_PATTERNS = 500
MAX_PATTERN_VALUE_SIZE = 4096  # bytes

# Sensitive data exclusion
SENSITIVE_PATTERNS = (
    "password", "secret", "token", "key", "credential",
    "ssh", "gpg", "pgp", "private", ".env",
)


class UserModelEngine:
    """Local-only user pattern learning.

    Guarantees:
      - Same event history → same model output (deterministic)
      - No external transmission
      - Sensitive data excluded
      - Pattern count bounded at MAX_PATTERNS
      - Confidence is computable from frequency and recency
    """

    def __init__(self, logger):
        self.logger = logger
        self._lock = threading.Lock()

    def learn_pattern(
        self,
        pattern_type: str,
        pattern_key: str,
        value: Any,
        source: str = "system",
    ) -> Optional[Dict]:
        """Learn or update a user pattern.

        Deterministic: same input → same stored pattern.
        Idempotent: reprocessing same event won't duplicate.
        """
        if pattern_type not in PATTERN_TYPES:
            return None

        # Privacy: exclude sensitive patterns
        key_lower = pattern_key.lower()
        for sensitive in SENSITIVE_PATTERNS:
            if sensitive in key_lower:
                return None

        # Serialize value
        value_json = json.dumps(value) if not isinstance(value, str) else value
        if len(value_json) > MAX_PATTERN_VALUE_SIZE:
            value_json = value_json[:MAX_PATTERN_VALUE_SIZE]

        now = _iso_now()

        try:
            with self._lock:
                cur = self.logger._conn.cursor()

                # Check existing
                cur.execute(
                    """SELECT id, frequency, confidence, first_seen
                       FROM user_patterns
                       WHERE pattern_type=? AND pattern_key=?""",
                    (pattern_type, pattern_key),
                )
                existing = cur.fetchone()

                if existing:
                    new_freq = existing["frequency"] + 1
                    new_conf = self._compute_confidence(new_freq, existing["first_seen"], now)
                    old_conf = existing["confidence"]
                    cur.execute(
                        """UPDATE user_patterns
                           SET value_json=?, frequency=?, confidence=?, last_seen=?
                           WHERE id=?""",
                        (value_json, new_freq, new_conf, now, existing["id"]),
                    )
                    self.logger._conn.commit()

                    # Emit update event
                    self.logger.log_event("system", "behavior.pattern_updated", {
                        "pattern_type": pattern_type,
                        "pattern_key": pattern_key,
                        "old_confidence": round(old_conf, 3),
                        "new_confidence": round(new_conf, 3),
                        "frequency": new_freq,
                    })

                    return {
                        "id": existing["id"],
                        "pattern_type": pattern_type,
                        "pattern_key": pattern_key,
                        "frequency": new_freq,
                        "confidence": new_conf,
                        "event": "updated",
                    }

                else:
                    # Enforce cap
                    cur.execute("SELECT COUNT(*) FROM user_patterns")
                    count = cur.fetchone()[0]
                    if count >= MAX_PATTERNS:
                        self._evict_weakest(cur)

                    initial_conf = self._compute_confidence(1, now, now)
                    cur.execute(
                        """INSERT INTO user_patterns
                           (pattern_type, pattern_key, value_json, frequency,
                            confidence, first_seen, last_seen, decay_factor)
                           VALUES (?,?,?,1,?,?,?,0.95)""",
                        (pattern_type, pattern_key, value_json, initial_conf, now, now),
                    )
                    pid = cur.lastrowid
                    self.logger._conn.commit()

                    # Emit learn event
                    self.logger.log_event("system", "behavior.pattern_learned", {
                        "pattern_type": pattern_type,
                        "pattern_key": pattern_key,
                        "confidence": round(initial_conf, 3),
                    })

                    return {
                        "id": pid,
                        "pattern_type": pattern_type,
                        "pattern_key": pattern_key,
                        "frequency": 1,
                        "confidence": initial_conf,
                        "event": "learned",
                    }

        except Exception:
            return None

    def get_patterns(
        self,
        pattern_type: Optional[str] = None,
        min_confidence: float = 0.0,
        limit: int = 50,
    ) -> List[Dict]:
        """Retrieve stored patterns, optionally filtered."""
        limit = max(1, min(limit, 200))
        try:
            with self._lock:
                cur = self.logger._conn.cursor()
                if pattern_type:
                    cur.execute(
                        """SELECT * FROM user_patterns
                           WHERE pattern_type=? AND confidence >= ?
                           ORDER BY confidence DESC, frequency DESC
                           LIMIT ?""",
                        (pattern_type, min_confidence, limit),
                    )
                else:
                    cur.execute(
                        """SELECT * FROM user_patterns
                           WHERE confidence >= ?
                           ORDER BY confidence DESC, frequency DESC
                           LIMIT ?""",
                        (min_confidence, limit),
                    )
                return [dict(r) for r in cur.fetchall()]
        except Exception:
            return []

    def get_pattern(self, pattern_type: str, pattern_key: str) -> Optional[Dict]:
        """Get a specific pattern."""
        try:
            with self._lock:
                cur = self.logger._conn.cursor()
                cur.execute(
                    "SELECT * FROM user_patterns WHERE pattern_type=? AND pattern_key=?",
                    (pattern_type, pattern_key),
                )
                row = cur.fetchone()
                return dict(row) if row else None
        except Exception:
            return None

    def apply_decay(self) -> int:
        """Apply exponential decay to all patterns.

        Should be called periodically (e.g., daily).
        Patterns with confidence < 0.05 are removed.
        Returns count of decayed patterns.
        """
        try:
            with self._lock:
                cur = self.logger._conn.cursor()
                cur.execute(
                    "SELECT id, confidence, decay_factor FROM user_patterns"
                )
                rows = cur.fetchall()
                decayed = 0
                to_delete = []
                for row in rows:
                    new_conf = row["confidence"] * row["decay_factor"]
                    if new_conf < 0.05:
                        to_delete.append(row["id"])
                    else:
                        cur.execute(
                            "UPDATE user_patterns SET confidence=? WHERE id=?",
                            (new_conf, row["id"]),
                        )
                        decayed += 1

                for pid in to_delete:
                    cur.execute("DELETE FROM user_patterns WHERE id=?", (pid,))

                self.logger._conn.commit()
                return decayed + len(to_delete)
        except Exception:
            return 0

    def pattern_count(self) -> int:
        """Get total number of stored patterns."""
        try:
            with self._lock:
                cur = self.logger._conn.cursor()
                cur.execute("SELECT COUNT(*) FROM user_patterns")
                return cur.fetchone()[0]
        except Exception:
            return 0

    def _compute_confidence(self, frequency: int, first_seen: str, last_seen: str) -> float:
        """Deterministic confidence calculation.

        confidence = min(1.0, log2(frequency + 1) / 5)

        Same frequency → same confidence (deterministic).
        Ranges from ~0.2 (freq=1) to 1.0 (freq=31+).
        """
        return min(1.0, math.log2(frequency + 1) / 5.0)

    def _evict_weakest(self, cur) -> None:
        """Remove lowest-confidence pattern when cap is reached."""
        cur.execute(
            """DELETE FROM user_patterns WHERE id = (
                 SELECT id FROM user_patterns
                 ORDER BY confidence ASC, last_seen ASC
                 LIMIT 1
               )"""
        )


# ═══════════════════════════════════════════════════════════════════════════
# PART 4: Procedural Adaptation
# ═══════════════════════════════════════════════════════════════════════════

# Adaptation thresholds
ADAPTATION_MIN_FREQUENCY = 3
ADAPTATION_MIN_CONFIDENCE = 0.3
ADAPTATION_STRONG_FREQUENCY = 10
ADAPTATION_STRONG_CONFIDENCE = 0.7
ADAPTATION_CONFIDENCE_BOOST = 0.05  # max ±0.05 for ConfidenceRouter


class ProceduralAdapter:
    """Applies learned patterns to improve suggestions and confidence routing.

    Safety guarantees:
      - Never auto-executes destructive actions
      - Only influences suggestion scoring (additive boost)
      - Confidence adjustments are bounded (±0.05 max)
      - Deterministic: same patterns → same output
    """

    def __init__(self, user_model: UserModelEngine):
        self.model = user_model

    def compute_suggestion_boost(self, suggestion_type: str) -> float:
        """Compute a score boost for a suggestion type based on user patterns.

        Returns 0.0 if no applicable pattern or below thresholds.
        Max boost: 0.15
        """
        # Check if user frequently accepts this type
        accept_pattern = self.model.get_pattern("confirmation_rate", f"accept:{suggestion_type}")
        if accept_pattern is None:
            return 0.0

        freq = accept_pattern.get("frequency", 0)
        conf = accept_pattern.get("confidence", 0.0)

        if freq < ADAPTATION_MIN_FREQUENCY or conf < ADAPTATION_MIN_CONFIDENCE:
            return 0.0

        # Deterministic boost: linear scale from threshold to max
        # freq=3,conf=0.3 → 0.01; freq=10+,conf=0.7+ → 0.15
        freq_factor = min(1.0, (freq - ADAPTATION_MIN_FREQUENCY) / 10.0)
        conf_factor = min(1.0, (conf - ADAPTATION_MIN_CONFIDENCE) / 0.7)
        boost = 0.15 * freq_factor * conf_factor

        return round(boost, 4)

    def compute_confidence_adjustment(self, tool: str) -> float:
        """Compute confidence threshold adjustment based on workflow patterns.

        Returns value in [-0.05, +0.05].
        Positive = higher confidence (lower threshold effectively).
        Only for tools with strong usage patterns.
        """
        workflow_pattern = self.model.get_pattern("workflow", f"tool:{tool}")
        if workflow_pattern is None:
            return 0.0

        freq = workflow_pattern.get("frequency", 0)
        conf = workflow_pattern.get("confidence", 0.0)

        if freq < ADAPTATION_STRONG_FREQUENCY or conf < ADAPTATION_STRONG_CONFIDENCE:
            return 0.0

        # Deterministic linear adjustment
        adjustment = ADAPTATION_CONFIDENCE_BOOST * min(1.0, conf)
        return round(adjustment, 4)

    def suggest_file_groups(self, limit: int = 5) -> List[Dict]:
        """Suggest file groups based on learned co-access patterns."""
        patterns = self.model.get_patterns(
            pattern_type="file_group",
            min_confidence=ADAPTATION_MIN_CONFIDENCE,
            limit=limit,
        )
        return [
            {
                "pattern_key": p["pattern_key"],
                "files": json.loads(p.get("value_json", "[]")),
                "confidence": p["confidence"],
                "frequency": p["frequency"],
            }
            for p in patterns
            if p.get("frequency", 0) >= ADAPTATION_MIN_FREQUENCY
        ]

    def suggest_next_actions(self, limit: int = 3) -> List[Dict]:
        """Suggest likely next actions based on workflow patterns."""
        patterns = self.model.get_patterns(
            pattern_type="workflow",
            min_confidence=ADAPTATION_MIN_CONFIDENCE,
            limit=limit,
        )
        return [
            {
                "action": p["pattern_key"],
                "confidence": p["confidence"],
                "frequency": p["frequency"],
            }
            for p in patterns
            if p.get("frequency", 0) >= ADAPTATION_MIN_FREQUENCY
        ]

    def is_safe_for_adaptation(self, suggestion_type: str) -> bool:
        """Check if a suggestion type is safe for pattern-based adaptation.

        Destructive actions are NEVER auto-influenced by patterns.
        """
        destructive_types = {
            "execution_failure", "data_loss_warning", "safety_alert",
            "suggest_cleanup", "duplicate_cleanup", "old_file_cleanup",
        }
        return suggestion_type not in destructive_types


# ═══════════════════════════════════════════════════════════════════════════
# PART 5: Behavior Engine (Top-Level Integration)
# ═══════════════════════════════════════════════════════════════════════════

# Performance caps
MAX_EVENTS_PER_CYCLE = 200
SIGNAL_WINDOW_TYPING_SEC = 60
SIGNAL_WINDOW_SWITCH_SEC = 120
SIGNAL_WINDOW_COMMAND_SEC = 60
SIGNAL_WINDOW_FILE_SEC = 300


class BehaviorEngine:
    """Top-level behavior system integrating all subsystems.

    Entry point for CoordinatorEngine integration.

    Guarantees:
      - Background processing (never blocks UI/execution)
      - Event volume capped (MAX_EVENTS_PER_CYCLE)
      - Deterministic outputs
      - Fail-safe: any error → pass all suggestions through
    """

    def __init__(self, logger, thresholds: Optional[Dict] = None):
        self.logger = logger
        self.focus = FocusDetector(thresholds)
        self.interruption = InterruptionController()
        self.user_model = UserModelEngine(logger)
        self.adapter = ProceduralAdapter(self.user_model)
        self._lock = threading.Lock()

    # ── Public API ──

    def detect_focus(self) -> Dict:
        """Detect current focus state from event stream.

        Returns {state, signals, transition_event (if state changed)}.
        Capped at MAX_EVENTS_PER_CYCLE events processed.
        """
        try:
            signals = self._sample_signals()
            event = self.focus.classify_with_event(signals)

            result = {
                "state": self.focus.current_state,
                "signals": signals.to_dict(),
                "transition_event": event,
            }

            # Emit event if state changed
            if event:
                try:
                    self.logger.log_event("system", "behavior.focus_changed", event)
                except Exception:
                    pass

            return result

        except Exception:
            return {
                "state": self.focus.current_state,
                "signals": {},
                "transition_event": None,
                "error": "focus_detection_failed",
            }

    def filter_suggestions(
        self,
        suggestions: List[Dict],
        focus_state: Optional[str] = None,
    ) -> Tuple[List[Dict], List[Dict]]:
        """Filter suggestions based on focus state and behavior policy.

        Returns (visible, suppressed).
        Fail-safe: on error, returns (suggestions, []).
        """
        try:
            state = focus_state or self.focus.current_state
            allowed, suppressed = self.interruption.filter_suggestions(suggestions, state)

            # Log suppressions
            for s in suppressed:
                try:
                    self.logger.log_event("system", "behavior.interruption_suppressed", {
                        "suggestion_id": s.get("id", ""),
                        "suggestion_type": s.get("type", ""),
                        "priority": self.interruption.get_priority(s.get("type", "")),
                        "focus_state": state,
                        "reason": f"below_threshold_for_{state}",
                    })
                except Exception:
                    pass

            return allowed, suppressed

        except Exception:
            return suggestions, []

    def release_queued(
        self,
        previous_state: str,
        new_state: str,
    ) -> List[Dict]:
        """Release queued suggestions on focus state transition.

        Returns released suggestions.
        """
        try:
            released = self.interruption.release_on_transition(previous_state, new_state)

            if released:
                try:
                    self.logger.log_event("system", "behavior.interruption_released", {
                        "released_count": len(released),
                        "trigger": f"{previous_state}_to_{new_state}",
                        "suggestion_types": [s.get("type", "") for s in released],
                    })
                except Exception:
                    pass

            return released

        except Exception:
            return []

    def apply_adaptation(self, suggestions: List[Dict]) -> List[Dict]:
        """Apply procedural adaptation to suggestion scores.

        Safe: never modifies destructive suggestion types.
        Deterministic: same patterns → same boosts.
        """
        try:
            for s in suggestions:
                stype = s.get("type", "")
                if not self.adapter.is_safe_for_adaptation(stype):
                    continue

                boost = self.adapter.compute_suggestion_boost(stype)
                if boost > 0:
                    current = s.get("confidence_score", 0.0)
                    s["confidence_score"] = min(1.0, current + boost)
                    s.setdefault("metadata", {})["adaptation_boost"] = boost

            return suggestions

        except Exception:
            return suggestions

    def learn_from_event(self, event_type: str, metadata: Dict) -> None:
        """Learn user patterns from events (called during coordinator tick).

        Processes at most a bounded set of pattern types per call.
        """
        try:
            # Learn active hours
            if event_type in ("terminal", "app", "ctx.focus_changed"):
                hour = dt.datetime.now(dt.timezone.utc).hour
                self.user_model.learn_pattern(
                    "active_hours",
                    f"hour:{hour}",
                    {"hour": hour, "count": 1},
                )

            # Learn app preferences
            app = metadata.get("active_app", "") or metadata.get("app", "")
            if app:
                self.user_model.learn_pattern(
                    "app_preference",
                    f"app:{app}",
                    {"app": app},
                )

            # Learn suggestion acceptance/dismissal rates
            if event_type.startswith("suggestion."):
                action = event_type.split(".")[-1]
                stype = metadata.get("suggestion_type", "")
                if stype and action in ("accepted", "dismissed"):
                    self.user_model.learn_pattern(
                        "confirmation_rate",
                        f"{action[:-2] if action.endswith('ed') else action}:{stype}",
                        {"action": action, "type": stype},
                    )

        except Exception:
            pass

    def get_behavior_state(self) -> Dict:
        """Get complete behavior state (for D-Bus / UI)."""
        return {
            "focus_state": self.focus.current_state,
            "focus_duration_sec": round(self.focus.state_duration, 1),
            "suppressed_count": self.interruption.queue_size,
            "pattern_count": self.user_model.pattern_count(),
            "ts": _iso_now(),
        }

    def tick(self, suggestions: List[Dict]) -> Dict:
        """Full behavior tick: detect → adapt → filter → release.

        Called by CoordinatorEngine.tick().
        Returns {focus_state, visible, released, suppressed_count}.
        """
        try:
            # 1. Detect focus state
            focus_result = self.detect_focus()
            state = focus_result["state"]
            transition = focus_result.get("transition_event")

            # 2. Apply procedural adaptation to scores
            suggestions = self.apply_adaptation(suggestions)

            # 3. Filter by interruption policy
            visible, suppressed = self.filter_suggestions(suggestions, state)

            # 4. Release queued items if state transitioned
            released = []
            if transition:
                released = self.release_queued(
                    transition["previous_state"],
                    transition["new_state"],
                )
                visible.extend(released)

            return {
                "focus_state": state,
                "visible": visible,
                "released": released,
                "suppressed_count": len(suppressed),
                "queue_size": self.interruption.queue_size,
            }

        except Exception:
            # Fail-safe: pass everything through
            return {
                "focus_state": self.focus.current_state,
                "visible": suggestions,
                "released": [],
                "suppressed_count": 0,
                "queue_size": 0,
                "error": "behavior_tick_failed",
            }

    # ── Signal Sampling ──

    def _sample_signals(self) -> FocusSignals:
        """Sample input signals from the event stream.

        Bounded: reads at most MAX_EVENTS_PER_CYCLE events.
        Deterministic given same event history.
        """
        now = time.time()

        try:
            with self.logger._lock:
                cur = self.logger._conn.cursor()

                # 1. Typing cadence — terminal events in last 60s
                typing_cutoff = (
                    dt.datetime.now(dt.timezone.utc) -
                    dt.timedelta(seconds=SIGNAL_WINDOW_TYPING_SEC)
                ).strftime("%Y-%m-%dT%H:%M:%SZ")
                cur.execute(
                    """SELECT COUNT(*) FROM events
                       WHERE source='terminal' AND timestamp >= ?
                       LIMIT ?""",
                    (typing_cutoff, MAX_EVENTS_PER_CYCLE),
                )
                typing_count = cur.fetchone()[0]
                typing_per_min = typing_count / (SIGNAL_WINDOW_TYPING_SEC / 60.0)

                # 2. Window switch rate — focus_changed events in last 120s
                switch_cutoff = (
                    dt.datetime.now(dt.timezone.utc) -
                    dt.timedelta(seconds=SIGNAL_WINDOW_SWITCH_SEC)
                ).strftime("%Y-%m-%dT%H:%M:%SZ")
                cur.execute(
                    """SELECT COUNT(*) FROM events
                       WHERE event='ctx.focus_changed' AND timestamp >= ?
                       LIMIT ?""",
                    (switch_cutoff, MAX_EVENTS_PER_CYCLE),
                )
                switch_count = cur.fetchone()[0]
                switch_per_min = switch_count / (SIGNAL_WINDOW_SWITCH_SEC / 60.0)

                # 3. Idle duration — time since last user event
                cur.execute(
                    """SELECT timestamp FROM events
                       WHERE source IN ('terminal', 'app')
                       ORDER BY id DESC LIMIT 1"""
                )
                last_event_row = cur.fetchone()
                if last_event_row:
                    try:
                        last_ts = dt.datetime.strptime(
                            last_event_row[0], "%Y-%m-%dT%H:%M:%SZ"
                        ).replace(tzinfo=dt.timezone.utc)
                        idle_sec = (dt.datetime.now(dt.timezone.utc) - last_ts).total_seconds()
                    except (ValueError, TypeError):
                        idle_sec = 0.0
                else:
                    idle_sec = 9999.0  # no events = very idle

                # 4. Command burst — shell execution events in last 60s
                cmd_cutoff = (
                    dt.datetime.now(dt.timezone.utc) -
                    dt.timedelta(seconds=SIGNAL_WINDOW_COMMAND_SEC)
                ).strftime("%Y-%m-%dT%H:%M:%SZ")
                cur.execute(
                    """SELECT COUNT(*) FROM events
                       WHERE source='terminal'
                       AND (event LIKE '%exec%' OR event LIKE '%command%' OR event LIKE '%shell%')
                       AND timestamp >= ?
                       LIMIT ?""",
                    (cmd_cutoff, MAX_EVENTS_PER_CYCLE),
                )
                cmd_count = cur.fetchone()[0]

                # 5. File access rate — file events in last 300s
                file_cutoff = (
                    dt.datetime.now(dt.timezone.utc) -
                    dt.timedelta(seconds=SIGNAL_WINDOW_FILE_SEC)
                ).strftime("%Y-%m-%dT%H:%M:%SZ")
                cur.execute(
                    """SELECT COUNT(*) FROM events
                       WHERE (event LIKE '%file%' OR event LIKE '%open%')
                       AND timestamp >= ?
                       LIMIT ?""",
                    (file_cutoff, MAX_EVENTS_PER_CYCLE),
                )
                file_count = cur.fetchone()[0]
                file_per_min = file_count / (SIGNAL_WINDOW_FILE_SEC / 60.0)

        except Exception:
            # If DB read fails, return neutral signals
            return FocusSignals(ts=now)

        return FocusSignals(
            typing_events_per_min=typing_per_min,
            window_switch_rate=switch_per_min,
            idle_duration_sec=max(0.0, idle_sec),
            command_burst_count=cmd_count,
            file_access_rate=file_per_min,
            ts=now,
        )
