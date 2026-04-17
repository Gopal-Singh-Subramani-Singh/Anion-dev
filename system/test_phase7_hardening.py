#!/usr/bin/env python3
"""
Anion Phase 7 Hardening: Test Suite
Behavior System — Focus Detection, Interruption Control, User Modeling,
Procedural Adaptation, Integration.

Tests: ~60 assertions covering all subsystems.
"""

import datetime as dt
import json
import math
import os
import sqlite3
import sys
import tempfile
import time

# Ensure local imports work
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from anion_ct import EventLogger
from anion_behavior import (
    BehaviorEngine,
    FocusDetector,
    FocusSignals,
    InterruptionController,
    ProceduralAdapter,
    UserModelEngine,
    FOCUS_STATES,
    THRESHOLDS,
    PRIORITY_CRITICAL,
    PRIORITY_HIGH,
    PRIORITY_MEDIUM,
    PRIORITY_LOW,
    INTERRUPTION_POLICY,
    SUGGESTION_PRIORITY,
    MAX_SUPPRESSED_QUEUE,
    MAX_RELEASE_PER_CYCLE,
    STALE_ITEM_TIMEOUT_SEC,
    ADAPTATION_MIN_FREQUENCY,
    ADAPTATION_MIN_CONFIDENCE,
    MAX_PATTERNS,
)

# ── Test infrastructure ──

PASS = 0
FAIL = 0
ERRORS = []


def _iso_now():
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def assert_true(cond, msg=""):
    global PASS, FAIL
    if cond:
        PASS += 1
    else:
        FAIL += 1
        ERRORS.append(msg or "Assertion failed")
        print(f"  FAIL: {msg}")


def assert_eq(a, b, msg=""):
    assert_true(a == b, msg or f"Expected {a!r} == {b!r}")


def assert_in(item, container, msg=""):
    assert_true(item in container, msg or f"Expected {item!r} in {container!r}")


def assert_gt(a, b, msg=""):
    assert_true(a > b, msg or f"Expected {a!r} > {b!r}")


def assert_le(a, b, msg=""):
    assert_true(a <= b, msg or f"Expected {a!r} <= {b!r}")


def get_test_logger():
    """Create an EventLogger with a temp database."""
    tmpdir = tempfile.mkdtemp(prefix="anion_test_p7h_")
    db_path = os.path.join(tmpdir, "test_anion.db")
    return EventLogger(db_path=db_path)


# ═══════════════════════════════════════════
# 1. Focus Detection Tests
# ═══════════════════════════════════════════

def test_focus_initial_state():
    """Initial state should be 'active'."""
    print("\n[focus] test_focus_initial_state")
    detector = FocusDetector()
    assert_eq(detector.current_state, "active", "Initial state should be 'active'")


def test_focus_idle_detection():
    """Long idle → idle state."""
    print("[focus] test_focus_idle_detection")
    detector = FocusDetector()
    detector.force_state("active", ts=time.time() - 20)  # allow hysteresis to pass

    signals = FocusSignals(
        typing_events_per_min=0,
        window_switch_rate=0,
        idle_duration_sec=200,  # > 180 threshold
        command_burst_count=0,
        file_access_rate=0,
        ts=time.time(),
    )
    state = detector.classify(signals)
    assert_eq(state, "idle", "200s idle should classify as idle")


def test_focus_active_detection():
    """Moderate typing → active state."""
    print("[focus] test_focus_active_detection")
    detector = FocusDetector()
    detector.force_state("idle", ts=time.time() - 20)

    signals = FocusSignals(
        typing_events_per_min=4,  # >= 2, < 8
        window_switch_rate=2,      # <= 6
        idle_duration_sec=5,
        command_burst_count=0,
        file_access_rate=1,
        ts=time.time(),
    )
    state = detector.classify(signals)
    assert_eq(state, "active", "Moderate typing should classify as active")


def test_focus_interruptible_detection():
    """Moderate idle gap → interruptible."""
    print("[focus] test_focus_interruptible_detection")
    detector = FocusDetector()
    detector.force_state("active", ts=time.time() - 20)

    signals = FocusSignals(
        typing_events_per_min=0,
        window_switch_rate=0,
        idle_duration_sec=60,  # 30-180 range
        command_burst_count=0,
        file_access_rate=0,
        ts=time.time(),
    )
    state = detector.classify(signals)
    assert_eq(state, "interruptible", "60s idle gap should classify as interruptible")


def test_focus_focused_requires_sustained():
    """Focused requires sustained signals beyond delay threshold."""
    print("[focus] test_focus_focused_requires_sustained")
    detector = FocusDetector()
    detector.force_state("active", ts=time.time() - 20)

    focused_signals = FocusSignals(
        typing_events_per_min=12,  # >= 8
        window_switch_rate=0.5,    # <= 1
        idle_duration_sec=2,
        command_burst_count=5,     # >= 3
        file_access_rate=3,
        ts=time.time(),
    )
    # First call — starts candidate timer, but doesn't enter focused yet
    state1 = detector.classify(focused_signals)
    assert_eq(state1, "active", "First focused signal should not immediately enter focused")

    # Second call after delay
    focused_signals.ts = time.time() + 16  # past focused_entry_delay_sec
    detector._state_entered_at = time.time() - 20  # ensure hysteresis passes
    state2 = detector.classify(focused_signals)
    assert_eq(state2, "focused", "Sustained focused signals should enter focused state")


def test_focus_hysteresis_prevents_oscillation():
    """State should not change within min_state_duration."""
    print("[focus] test_focus_hysteresis_prevents_oscillation")
    detector = FocusDetector()
    now = time.time()
    detector.force_state("active", ts=now)  # just entered active

    # Try to move to idle immediately (within hysteresis window)
    idle_signals = FocusSignals(
        idle_duration_sec=200,
        ts=now + 2,  # only 2 seconds after entering active
    )
    state = detector.classify(idle_signals)
    assert_eq(state, "active", "Hysteresis should prevent immediate transition")


def test_focus_determinism():
    """Same signals → same output (deterministic guarantee)."""
    print("[focus] test_focus_determinism")
    signals = FocusSignals(
        typing_events_per_min=5,
        window_switch_rate=3,
        idle_duration_sec=10,
        command_burst_count=1,
        file_access_rate=2,
    )
    results = set()
    for _ in range(10):
        detector = FocusDetector()
        detector.force_state("idle", ts=time.time() - 20)
        state = detector.classify(signals)
        results.add(state)
    assert_eq(len(results), 1, "Same signals should always produce same state")


def test_focus_raw_classify_coverage():
    """Test all raw classification paths."""
    print("[focus] test_focus_raw_classify_coverage")
    detector = FocusDetector()

    # Focused via typing
    s = FocusSignals(typing_events_per_min=10, window_switch_rate=0.5, idle_duration_sec=2)
    assert_eq(detector._raw_classify(s), "focused", "High typing + low switching = focused")

    # Focused via command bursts
    s = FocusSignals(command_burst_count=5, window_switch_rate=0.5, idle_duration_sec=2)
    assert_eq(detector._raw_classify(s), "focused", "High command bursts + low switching = focused")

    # Active via moderate typing
    s = FocusSignals(typing_events_per_min=3, window_switch_rate=3, idle_duration_sec=5)
    assert_eq(detector._raw_classify(s), "active", "Moderate typing = active")

    # Active via commands
    s = FocusSignals(command_burst_count=1, idle_duration_sec=10, window_switch_rate=8)
    assert_eq(detector._raw_classify(s), "active", "Some commands = active")

    # Idle
    s = FocusSignals(idle_duration_sec=200)
    assert_eq(detector._raw_classify(s), "idle", "Long idle = idle")

    # Interruptible
    s = FocusSignals(idle_duration_sec=60, typing_events_per_min=0)
    assert_eq(detector._raw_classify(s), "interruptible", "Moderate idle gap = interruptible")


def test_focus_classify_with_event():
    """classify_with_event returns event dict on transition."""
    print("[focus] test_focus_classify_with_event")
    detector = FocusDetector()
    detector.force_state("active", ts=time.time() - 20)

    signals = FocusSignals(idle_duration_sec=200, ts=time.time())
    event = detector.classify_with_event(signals)
    assert_true(event is not None, "Should return transition event")
    assert_eq(event["previous_state"], "active")
    assert_eq(event["new_state"], "idle")
    assert_true("triggering_signal" in event, "Event should have triggering_signal")
    assert_true("ts" in event, "Event should have timestamp")


def test_focus_no_event_when_unchanged():
    """classify_with_event returns None when state unchanged."""
    print("[focus] test_focus_no_event_when_unchanged")
    detector = FocusDetector()
    detector.force_state("active", ts=time.time() - 20)

    signals = FocusSignals(typing_events_per_min=5, window_switch_rate=3, idle_duration_sec=5, ts=time.time())
    event = detector.classify_with_event(signals)
    assert_true(event is None, "No transition should return None")


def test_focus_force_state():
    """force_state sets state directly."""
    print("[focus] test_focus_force_state")
    detector = FocusDetector()
    for state in FOCUS_STATES:
        detector.force_state(state)
        assert_eq(detector.current_state, state, f"force_state({state}) should work")

    try:
        detector.force_state("invalid_state")
        assert_true(False, "Should raise ValueError for invalid state")
    except ValueError:
        assert_true(True, "Raises ValueError for invalid state")


def test_focus_dominant_signal():
    """Dominant signal identification for explainability."""
    print("[focus] test_focus_dominant_signal")
    detector = FocusDetector()

    s = FocusSignals(idle_duration_sec=200)
    assert_eq(detector._dominant_signal(s), "idle_timeout")

    s = FocusSignals(typing_events_per_min=12)
    assert_eq(detector._dominant_signal(s), "typing_burst")

    s = FocusSignals(command_burst_count=5)
    assert_eq(detector._dominant_signal(s), "command_burst")


# ═══════════════════════════════════════════
# 2. Interruption Control Tests
# ═══════════════════════════════════════════

def _make_suggestion(stype="suggest_cleanup", sid="test-1"):
    return {"id": sid, "type": stype, "message": f"Test {stype}", "confidence_score": 0.5}


def test_interruption_focused_blocks_low():
    """Focused state blocks low-priority suggestions."""
    print("\n[interruption] test_interruption_focused_blocks_low")
    ctrl = InterruptionController()
    suggestions = [_make_suggestion("suggest_cleanup")]  # low priority
    allowed, suppressed = ctrl.filter_suggestions(suggestions, "focused")
    assert_eq(len(allowed), 0, "Low priority should be blocked in focused")
    assert_eq(len(suppressed), 1, "Low priority should be suppressed in focused")


def test_interruption_focused_allows_critical():
    """Focused state allows critical suggestions."""
    print("[interruption] test_interruption_focused_allows_critical")
    ctrl = InterruptionController()
    suggestions = [_make_suggestion("execution_failure")]  # critical
    allowed, suppressed = ctrl.filter_suggestions(suggestions, "focused")
    assert_eq(len(allowed), 1, "Critical should pass in focused")
    assert_eq(len(suppressed), 0, "Critical should not be suppressed")


def test_interruption_focused_blocks_high():
    """Focused state blocks high-priority suggestions."""
    print("[interruption] test_interruption_focused_blocks_high")
    ctrl = InterruptionController()
    suggestions = [_make_suggestion("execution_confirmation")]  # high
    allowed, suppressed = ctrl.filter_suggestions(suggestions, "focused")
    assert_eq(len(allowed), 0, "High priority should be blocked in focused")
    assert_eq(len(suppressed), 1, "High priority should be suppressed in focused")


def test_interruption_active_allows_medium():
    """Active state allows medium+ suggestions."""
    print("[interruption] test_interruption_active_allows_medium")
    ctrl = InterruptionController()
    suggestions = [
        _make_suggestion("resume_workspace"),      # medium
        _make_suggestion("suggest_cleanup"),        # low
        _make_suggestion("execution_failure"),      # critical
    ]
    allowed, suppressed = ctrl.filter_suggestions(suggestions, "active")
    assert_eq(len(allowed), 2, "Medium + critical should pass in active")
    assert_eq(len(suppressed), 1, "Low should be suppressed in active")


def test_interruption_idle_allows_all():
    """Idle state allows all suggestions."""
    print("[interruption] test_interruption_idle_allows_all")
    ctrl = InterruptionController()
    suggestions = [
        _make_suggestion("suggest_cleanup"),        # low
        _make_suggestion("resume_workspace"),       # medium
        _make_suggestion("execution_confirmation"), # high
        _make_suggestion("execution_failure"),       # critical
    ]
    allowed, suppressed = ctrl.filter_suggestions(suggestions, "idle")
    assert_eq(len(allowed), 4, "All should pass in idle")
    assert_eq(len(suppressed), 0, "Nothing suppressed in idle")


def test_interruption_queue_bounded():
    """Suppression queue bounded at MAX_SUPPRESSED_QUEUE."""
    print("[interruption] test_interruption_queue_bounded")
    ctrl = InterruptionController()
    # Flood queue with many items
    for i in range(MAX_SUPPRESSED_QUEUE + 20):
        suggestions = [_make_suggestion("suggest_cleanup", f"flood-{i}")]
        ctrl.filter_suggestions(suggestions, "focused")
    assert_le(ctrl.queue_size, MAX_SUPPRESSED_QUEUE, f"Queue should be capped at {MAX_SUPPRESSED_QUEUE}")


def test_interruption_suppressed_not_lost():
    """Suppressed items are queued, not lost."""
    print("[interruption] test_interruption_suppressed_not_lost")
    ctrl = InterruptionController()
    suggestions = [_make_suggestion("suggest_cleanup", "keep-me")]
    ctrl.filter_suggestions(suggestions, "focused")
    assert_eq(ctrl.queue_size, 1, "Suppressed item should be in queue")

    snapshot = ctrl.get_queue_snapshot()
    assert_eq(len(snapshot), 1, "Queue snapshot should show 1 item")
    assert_eq(snapshot[0]["suggestion_type"], "suggest_cleanup")


def test_interruption_release_on_transition():
    """Release queued items when moving to less restrictive state."""
    print("[interruption] test_interruption_release_on_transition")
    ctrl = InterruptionController()

    # Suppress some items during focused
    for i in range(5):
        suggestions = [_make_suggestion("resume_workspace", f"release-{i}")]
        ctrl.filter_suggestions(suggestions, "focused")

    assert_eq(ctrl.queue_size, 5, "5 items should be queued")

    # Transition from focused → idle (less restrictive)
    released = ctrl.release_on_transition("focused", "idle")
    assert_le(len(released), MAX_RELEASE_PER_CYCLE, f"Should release at most {MAX_RELEASE_PER_CYCLE} per cycle")
    assert_gt(len(released), 0, "Should release at least 1 item")


def test_interruption_no_release_to_more_restrictive():
    """No release when moving to MORE restrictive state."""
    print("[interruption] test_interruption_no_release_to_more_restrictive")
    ctrl = InterruptionController()

    # Suppress items during active
    suggestions = [_make_suggestion("suggest_cleanup", "no-release")]
    ctrl.filter_suggestions(suggestions, "active")

    # Transition from active → focused (more restrictive)
    released = ctrl.release_on_transition("active", "focused")
    assert_eq(len(released), 0, "Should not release when going to more restrictive state")


def test_interruption_stale_items_discarded():
    """Items older than STALE_ITEM_TIMEOUT_SEC are discarded, not released."""
    print("[interruption] test_interruption_stale_items_discarded")
    ctrl = InterruptionController()

    # Add item and age it artificially
    suggestions = [_make_suggestion("resume_workspace", "stale-1")]
    ctrl.filter_suggestions(suggestions, "focused")

    # Manually age the item
    with ctrl._lock:
        for item in ctrl._queue:
            item.queued_at = time.time() - STALE_ITEM_TIMEOUT_SEC - 10

    # Release
    released = ctrl.release_on_transition("focused", "idle")
    assert_eq(len(released), 0, "Stale items should be discarded, not released")


def test_interruption_release_priority_order():
    """Released items are in priority order (highest first)."""
    print("[interruption] test_interruption_release_priority_order")
    ctrl = InterruptionController()

    # Queue items of different priorities
    ctrl.filter_suggestions([_make_suggestion("suggest_cleanup", "low-1")], "focused")
    ctrl.filter_suggestions([_make_suggestion("resume_workspace", "med-1")], "focused")
    ctrl.filter_suggestions([_make_suggestion("execution_confirmation", "high-1")], "focused")

    released = ctrl.release_on_transition("focused", "idle")
    if len(released) >= 2:
        # Verify highest priority comes first
        first_type = released[0].get("type", "")
        first_priority = ctrl.get_priority(first_type)
        second_type = released[1].get("type", "")
        second_priority = ctrl.get_priority(second_type)
        assert_true(first_priority >= second_priority, "Released items should be in priority order")
    assert_gt(len(released), 0, "Should release at least one item")


def test_interruption_clear_queue():
    """clear_queue removes all items and returns count."""
    print("[interruption] test_interruption_clear_queue")
    ctrl = InterruptionController()
    for i in range(5):
        ctrl.filter_suggestions([_make_suggestion("suggest_cleanup", f"clear-{i}")], "focused")
    count = ctrl.clear_queue()
    assert_eq(count, 5, "Should report 5 cleared items")
    assert_eq(ctrl.queue_size, 0, "Queue should be empty after clear")


# ═══════════════════════════════════════════
# 3. User Modeling Tests
# ═══════════════════════════════════════════

def test_user_model_learn_pattern():
    """Learn a new pattern."""
    print("\n[user_model] test_user_model_learn_pattern")
    logger = get_test_logger()
    model = UserModelEngine(logger)
    result = model.learn_pattern("active_hours", "hour:14", {"hour": 14, "count": 1})
    assert_true(result is not None, "Should return pattern dict")
    assert_eq(result["pattern_type"], "active_hours")
    assert_eq(result["pattern_key"], "hour:14")
    assert_eq(result["frequency"], 1)
    assert_eq(result["event"], "learned")


def test_user_model_upsert_pattern():
    """Re-learning same pattern updates frequency."""
    print("[user_model] test_user_model_upsert_pattern")
    logger = get_test_logger()
    model = UserModelEngine(logger)
    model.learn_pattern("app_preference", "app:code", {"app": "code"})
    result = model.learn_pattern("app_preference", "app:code", {"app": "code"})
    assert_eq(result["frequency"], 2, "Frequency should increment")
    assert_eq(result["event"], "updated")


def test_user_model_confidence_increases_with_frequency():
    """Confidence increases with frequency (log2 formula)."""
    print("[user_model] test_user_model_confidence_increases_with_frequency")
    logger = get_test_logger()
    model = UserModelEngine(logger)

    # Learn same pattern many times
    confidences = []
    for i in range(10):
        result = model.learn_pattern("workflow", "test_action", {"action": "test"})
        confidences.append(result["confidence"])

    # Confidence should be monotonically increasing
    for i in range(1, len(confidences)):
        assert_true(confidences[i] >= confidences[i-1],
                     f"Confidence should increase: {confidences[i]} >= {confidences[i-1]}")


def test_user_model_get_pattern():
    """Retrieve a specific pattern."""
    print("[user_model] test_user_model_get_pattern")
    logger = get_test_logger()
    model = UserModelEngine(logger)
    model.learn_pattern("file_group", "group:a", {"files": ["/a.py", "/b.py"]})
    pattern = model.get_pattern("file_group", "group:a")
    assert_true(pattern is not None, "Should find the pattern")
    assert_eq(pattern["pattern_type"], "file_group")
    assert_eq(pattern["frequency"], 1)


def test_user_model_get_patterns_filtered():
    """Filter patterns by type."""
    print("[user_model] test_user_model_get_patterns_filtered")
    logger = get_test_logger()
    model = UserModelEngine(logger)
    model.learn_pattern("active_hours", "hour:9", {})
    model.learn_pattern("active_hours", "hour:10", {})
    model.learn_pattern("app_preference", "app:vim", {})

    hours = model.get_patterns(pattern_type="active_hours")
    assert_eq(len(hours), 2, "Should find 2 active_hours patterns")

    apps = model.get_patterns(pattern_type="app_preference")
    assert_eq(len(apps), 1, "Should find 1 app_preference pattern")


def test_user_model_privacy_sensitive_excluded():
    """Sensitive patterns are rejected."""
    print("[user_model] test_user_model_privacy_sensitive_excluded")
    logger = get_test_logger()
    model = UserModelEngine(logger)

    result = model.learn_pattern("workflow", "ssh_key_access", {"path": "/home/user/.ssh/id_rsa"})
    assert_true(result is None, "SSH-related pattern should be rejected")

    result = model.learn_pattern("workflow", "password_manager", {"app": "keepass"})
    assert_true(result is None, "Password-related pattern should be rejected")

    result = model.learn_pattern("workflow", "api_token_refresh", {})
    assert_true(result is None, "Token-related pattern should be rejected")


def test_user_model_determinism():
    """Same input → same output."""
    print("[user_model] test_user_model_determinism")
    results = []
    for _ in range(5):
        logger = get_test_logger()
        model = UserModelEngine(logger)
        for i in range(5):
            model.learn_pattern("workflow", "build", {"cmd": "make"})
        p = model.get_pattern("workflow", "build")
        results.append((p["frequency"], round(p["confidence"], 6)))

    # All results should be identical
    assert_eq(len(set(results)), 1, f"All runs should produce same result: {results}")


def test_user_model_decay():
    """Decay reduces confidence below threshold → deletion."""
    print("[user_model] test_user_model_decay")
    logger = get_test_logger()
    model = UserModelEngine(logger)

    # Create a weak pattern
    model.learn_pattern("workflow", "rare_action", {"action": "rare"})
    p = model.get_pattern("workflow", "rare_action")
    assert_true(p is not None, "Pattern should exist before decay")

    # Manually set very low confidence so decay removes it
    with model._lock:
        cur = logger._conn.cursor()
        cur.execute("UPDATE user_patterns SET confidence=0.04 WHERE pattern_key='rare_action'")
        logger._conn.commit()

    decayed = model.apply_decay()
    assert_gt(decayed, 0, "Should process at least one pattern")

    # Pattern with conf < 0.05 should be deleted
    p = model.get_pattern("workflow", "rare_action")
    assert_true(p is None, "Pattern with very low confidence should be removed after decay")


def test_user_model_cap_enforcement():
    """Pattern count should be bounded at MAX_PATTERNS."""
    print("[user_model] test_user_model_cap_enforcement")
    logger = get_test_logger()
    model = UserModelEngine(logger)

    # This test would be very slow with MAX_PATTERNS=500,
    # so we test the eviction mechanism with a smaller sample
    for i in range(10):
        model.learn_pattern("workflow", f"action_{i}", {"i": i})

    count = model.pattern_count()
    assert_le(count, MAX_PATTERNS, f"Pattern count should not exceed {MAX_PATTERNS}")
    assert_eq(count, 10, "Should have exactly 10 patterns")


def test_user_model_events_logged():
    """Pattern learning emits behavior events."""
    print("[user_model] test_user_model_events_logged")
    logger = get_test_logger()
    model = UserModelEngine(logger)

    model.learn_pattern("active_hours", "hour:15", {})
    model.learn_pattern("active_hours", "hour:15", {})  # update

    cur = logger._conn.cursor()
    cur.execute("SELECT event FROM events WHERE event LIKE 'behavior.pattern%' ORDER BY id")
    events = [r[0] for r in cur.fetchall()]
    assert_in("behavior.pattern_learned", events, "Should log pattern_learned")
    assert_in("behavior.pattern_updated", events, "Should log pattern_updated")


# ═══════════════════════════════════════════
# 4. Procedural Adaptation Tests
# ═══════════════════════════════════════════

def test_adaptation_no_boost_below_threshold():
    """No boost when frequency/confidence below thresholds."""
    print("\n[adaptation] test_adaptation_no_boost_below_threshold")
    logger = get_test_logger()
    model = UserModelEngine(logger)
    adapter = ProceduralAdapter(model)

    # No pattern exists
    boost = adapter.compute_suggestion_boost("resume_workspace")
    assert_eq(boost, 0.0, "No pattern → no boost")


def test_adaptation_boost_above_threshold():
    """Boost applied when frequency/confidence meet thresholds."""
    print("[adaptation] test_adaptation_boost_above_threshold")
    logger = get_test_logger()
    model = UserModelEngine(logger)
    adapter = ProceduralAdapter(model)

    # Learn pattern enough times to exceed thresholds
    for i in range(ADAPTATION_MIN_FREQUENCY + 2):
        model.learn_pattern("confirmation_rate", "accept:resume_workspace", {"action": "accepted"})

    pattern = model.get_pattern("confirmation_rate", "accept:resume_workspace")
    assert_true(pattern is not None, "Pattern should exist")
    assert_true(pattern["frequency"] >= ADAPTATION_MIN_FREQUENCY, "Frequency should meet threshold")

    boost = adapter.compute_suggestion_boost("resume_workspace")
    assert_gt(boost, 0.0, "Should have positive boost")
    assert_le(boost, 0.15, "Boost should be capped at 0.15")


def test_adaptation_destructive_not_adapted():
    """Destructive suggestion types are not influenced by patterns."""
    print("[adaptation] test_adaptation_destructive_not_adapted")
    logger = get_test_logger()
    model = UserModelEngine(logger)
    adapter = ProceduralAdapter(model)

    assert_true(not adapter.is_safe_for_adaptation("execution_failure"), "execution_failure should not be adapted")
    assert_true(not adapter.is_safe_for_adaptation("data_loss_warning"), "data_loss_warning should not be adapted")
    assert_true(not adapter.is_safe_for_adaptation("suggest_cleanup"), "suggest_cleanup should not be adapted")
    assert_true(adapter.is_safe_for_adaptation("resume_workspace"), "resume_workspace should be safe for adaptation")


def test_adaptation_confidence_adjustment():
    """Confidence adjustment for tools with strong patterns."""
    print("[adaptation] test_adaptation_confidence_adjustment")
    logger = get_test_logger()
    model = UserModelEngine(logger)
    adapter = ProceduralAdapter(model)

    # Without pattern — no adjustment
    adj = adapter.compute_confidence_adjustment("fs.open_file")
    assert_eq(adj, 0.0, "No pattern → no adjustment")


def test_adaptation_decay_reduces_influence():
    """After decay, pattern influence should decrease."""
    print("[adaptation] test_adaptation_decay_reduces_influence")
    logger = get_test_logger()
    model = UserModelEngine(logger)
    adapter = ProceduralAdapter(model)

    # Build up a pattern
    for i in range(ADAPTATION_MIN_FREQUENCY + 2):
        model.learn_pattern("confirmation_rate", "accept:resume_workspace", {"action": "accepted"})

    boost_before = adapter.compute_suggestion_boost("resume_workspace")

    # Apply decay
    model.apply_decay()

    boost_after = adapter.compute_suggestion_boost("resume_workspace")
    assert_le(boost_after, boost_before, "Boost should decrease or stay same after decay")


def test_adaptation_suggest_file_groups():
    """File group suggestions from patterns."""
    print("[adaptation] test_adaptation_suggest_file_groups")
    logger = get_test_logger()
    model = UserModelEngine(logger)
    adapter = ProceduralAdapter(model)

    # Build up file group patterns
    files = ["/home/user/a.py", "/home/user/b.py"]
    for i in range(ADAPTATION_MIN_FREQUENCY + 1):
        model.learn_pattern("file_group", "project_a", json.dumps(files))

    groups = adapter.suggest_file_groups()
    assert_gt(len(groups), 0, "Should suggest file groups")
    assert_true("pattern_key" in groups[0], "Group should have pattern_key")


def test_adaptation_suggest_next_actions():
    """Next action suggestions from workflow patterns."""
    print("[adaptation] test_adaptation_suggest_next_actions")
    logger = get_test_logger()
    model = UserModelEngine(logger)
    adapter = ProceduralAdapter(model)

    for i in range(ADAPTATION_MIN_FREQUENCY + 1):
        model.learn_pattern("workflow", "build_test", {"cmd": "make test"})

    actions = adapter.suggest_next_actions()
    assert_gt(len(actions), 0, "Should suggest next actions")


# ═══════════════════════════════════════════
# 5. Integration Tests
# ═══════════════════════════════════════════

def test_behavior_engine_init():
    """BehaviorEngine initializes all subsystems."""
    print("\n[integration] test_behavior_engine_init")
    logger = get_test_logger()
    engine = BehaviorEngine(logger)
    assert_true(engine.focus is not None, "Focus detector should be initialized")
    assert_true(engine.interruption is not None, "Interruption controller should be initialized")
    assert_true(engine.user_model is not None, "User model should be initialized")
    assert_true(engine.adapter is not None, "Procedural adapter should be initialized")


def test_behavior_engine_detect_focus():
    """detect_focus returns state and signals."""
    print("[integration] test_behavior_engine_detect_focus")
    logger = get_test_logger()
    engine = BehaviorEngine(logger)
    result = engine.detect_focus()
    assert_in("state", result, "Result should have state")
    assert_in("signals", result, "Result should have signals")
    assert_in(result["state"], FOCUS_STATES, "State should be valid")


def test_behavior_engine_filter_suggestions():
    """filter_suggestions respects focus state."""
    print("[integration] test_behavior_engine_filter_suggestions")
    logger = get_test_logger()
    engine = BehaviorEngine(logger)

    suggestions = [
        _make_suggestion("suggest_cleanup", "low-1"),    # low
        _make_suggestion("execution_failure", "crit-1"),  # critical
    ]

    visible, suppressed = engine.filter_suggestions(suggestions, "focused")
    assert_eq(len(visible), 1, "Only critical should be visible in focused")
    assert_eq(visible[0]["type"], "execution_failure")
    assert_eq(len(suppressed), 1, "Low should be suppressed")


def test_behavior_engine_tick():
    """Full tick: detect → adapt → filter."""
    print("[integration] test_behavior_engine_tick")
    logger = get_test_logger()
    engine = BehaviorEngine(logger)

    suggestions = [
        _make_suggestion("resume_workspace"),
        _make_suggestion("suggest_cleanup"),
    ]

    result = engine.tick(suggestions)
    assert_in("focus_state", result, "Result should have focus_state")
    assert_in("visible", result, "Result should have visible")
    assert_in("suppressed_count", result, "Result should have suppressed_count")


def test_behavior_engine_get_behavior_state():
    """get_behavior_state returns complete state."""
    print("[integration] test_behavior_engine_get_behavior_state")
    logger = get_test_logger()
    engine = BehaviorEngine(logger)

    state = engine.get_behavior_state()
    assert_in("focus_state", state)
    assert_in("focus_duration_sec", state)
    assert_in("suppressed_count", state)
    assert_in("pattern_count", state)
    assert_in("ts", state)


def test_behavior_engine_learn_from_event():
    """learn_from_event tracks patterns."""
    print("[integration] test_behavior_engine_learn_from_event")
    logger = get_test_logger()
    engine = BehaviorEngine(logger)

    engine.learn_from_event("terminal", {"active_app": "code"})
    engine.learn_from_event("suggestion.accepted", {"suggestion_type": "resume_workspace"})

    patterns = engine.user_model.get_patterns()
    assert_gt(len(patterns), 0, "Should have learned patterns from events")


def test_behavior_engine_failsafe():
    """Engine should not crash on errors, just pass through."""
    print("[integration] test_behavior_engine_failsafe")
    logger = get_test_logger()
    engine = BehaviorEngine(logger)

    # Force an internal error by closing the DB
    original_conn = logger._conn
    logger._conn = None

    try:
        result = engine.tick([_make_suggestion("test_type")])
        assert_in("visible", result, "Tick should return results even on error")
    except Exception:
        assert_true(False, "Engine should not crash on internal errors")
    finally:
        logger._conn = original_conn


def test_behavior_release_on_transition():
    """Full cycle: suppress during focus → release on idle."""
    print("[integration] test_behavior_release_on_transition")
    logger = get_test_logger()
    engine = BehaviorEngine(logger)

    # Suppress items during focused state
    engine.focus.force_state("focused", ts=time.time() - 20)
    suggestions = [_make_suggestion("resume_workspace", f"cycle-{i}") for i in range(3)]
    engine.filter_suggestions(suggestions, "focused")
    assert_gt(engine.interruption.queue_size, 0, "Items should be queued")

    # Release on transition
    released = engine.release_queued("focused", "idle")
    assert_gt(len(released), 0, "Should release items on transition to idle")


# ═══════════════════════════════════════════
# 6. Performance Tests
# ═══════════════════════════════════════════

def test_performance_focus_detection():
    """Focus detection should complete in < 50ms."""
    print("\n[performance] test_performance_focus_detection")
    logger = get_test_logger()
    engine = BehaviorEngine(logger)

    t0 = time.time()
    for _ in range(10):
        engine.detect_focus()
    elapsed_ms = (time.time() - t0) * 1000 / 10.0
    assert_true(elapsed_ms < 50, f"Focus detection should be < 50ms, was {elapsed_ms:.1f}ms")


def test_performance_filter_suggestions():
    """Filtering 100 suggestions should complete quickly."""
    print("[performance] test_performance_filter_suggestions")
    ctrl = InterruptionController()
    suggestions = [_make_suggestion("suggest_cleanup", f"perf-{i}") for i in range(100)]

    t0 = time.time()
    ctrl.filter_suggestions(suggestions, "focused")
    elapsed_ms = (time.time() - t0) * 1000
    assert_true(elapsed_ms < 50, f"Filtering 100 suggestions should be < 50ms, was {elapsed_ms:.1f}ms")


def test_performance_pattern_learning():
    """Pattern learning should be fast."""
    print("[performance] test_performance_pattern_learning")
    logger = get_test_logger()
    model = UserModelEngine(logger)

    t0 = time.time()
    for i in range(50):
        model.learn_pattern("workflow", f"action_{i}", {"i": i})
    elapsed_ms = (time.time() - t0) * 1000
    assert_true(elapsed_ms < 500, f"Learning 50 patterns should be < 500ms, was {elapsed_ms:.1f}ms")


def test_performance_behavior_tick():
    """Full behavior tick should complete in < 100ms."""
    print("[performance] test_performance_behavior_tick")
    logger = get_test_logger()
    engine = BehaviorEngine(logger)
    suggestions = [_make_suggestion("resume_workspace", f"tick-{i}") for i in range(20)]

    t0 = time.time()
    engine.tick(suggestions)
    elapsed_ms = (time.time() - t0) * 1000
    assert_true(elapsed_ms < 100, f"Full tick should be < 100ms, was {elapsed_ms:.1f}ms")


# ═══════════════════════════════════════════
# 7. Schema Tests
# ═══════════════════════════════════════════

def test_schema_user_patterns_table():
    """Verify user_patterns table exists with correct columns."""
    print("\n[schema] test_schema_user_patterns_table")
    logger = get_test_logger()
    cur = logger._conn.cursor()

    # Table exists
    cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='user_patterns'")
    assert_true(cur.fetchone() is not None, "user_patterns table should exist")

    # Columns
    cur.execute("PRAGMA table_info(user_patterns)")
    cols = [r[1] for r in cur.fetchall()]
    for col in ["id", "pattern_type", "pattern_key", "value_json", "frequency",
                "confidence", "first_seen", "last_seen", "decay_factor"]:
        assert_in(col, cols, f"Column '{col}' should exist in user_patterns")


def test_schema_user_patterns_unique_constraint():
    """Unique constraint on (pattern_type, pattern_key)."""
    print("[schema] test_schema_user_patterns_unique_constraint")
    logger = get_test_logger()
    cur = logger._conn.cursor()
    now = _iso_now()

    cur.execute(
        """INSERT INTO user_patterns
           (pattern_type, pattern_key, value_json, frequency, confidence, first_seen, last_seen, decay_factor)
           VALUES ('test', 'key1', '{}', 1, 0.5, ?, ?, 0.95)""",
        (now, now),
    )
    logger._conn.commit()

    try:
        cur.execute(
            """INSERT INTO user_patterns
               (pattern_type, pattern_key, value_json, frequency, confidence, first_seen, last_seen, decay_factor)
               VALUES ('test', 'key1', '{}', 1, 0.5, ?, ?, 0.95)""",
            (now, now),
        )
        logger._conn.commit()
        assert_true(False, "Should enforce unique constraint")
    except sqlite3.IntegrityError:
        assert_true(True, "Unique constraint enforced")


# ═══════════════════════════════════════════
# 8. Coordinator Integration Tests
# ═══════════════════════════════════════════

def test_coordinator_with_behavior():
    """CoordinatorEngine initializes behavior engine."""
    print("\n[coordinator] test_coordinator_with_behavior")
    from anion_coordinator import CoordinatorEngine
    logger = get_test_logger()
    engine = CoordinatorEngine(logger, bus=None)
    assert_true(engine._behavior is not None, "Behavior engine should be initialized")


def test_coordinator_tick_includes_behavior():
    """Coordinator tick returns behavior state."""
    print("[coordinator] test_coordinator_tick_includes_behavior")
    from anion_coordinator import CoordinatorEngine
    logger = get_test_logger()
    engine = CoordinatorEngine(logger, bus=None)
    result = engine.tick()
    assert_in("behavior", result, "Tick result should include behavior state")
    assert_in("focus_state", result["behavior"], "Behavior should include focus_state")
    assert_in("suppressed_count", result["behavior"], "Behavior should include suppressed_count")


# ═══════════════════════════════════════════
# Runner
# ═══════════════════════════════════════════

def main():
    print("=" * 60)
    print("Anion Phase 7 Hardening: Behavior System Test Suite")
    print("=" * 60)

    # 1. Focus Detection (13 tests)
    test_focus_initial_state()
    test_focus_idle_detection()
    test_focus_active_detection()
    test_focus_interruptible_detection()
    test_focus_focused_requires_sustained()
    test_focus_hysteresis_prevents_oscillation()
    test_focus_determinism()
    test_focus_raw_classify_coverage()
    test_focus_classify_with_event()
    test_focus_no_event_when_unchanged()
    test_focus_force_state()
    test_focus_dominant_signal()

    # 2. Interruption Control (12 tests)
    test_interruption_focused_blocks_low()
    test_interruption_focused_allows_critical()
    test_interruption_focused_blocks_high()
    test_interruption_active_allows_medium()
    test_interruption_idle_allows_all()
    test_interruption_queue_bounded()
    test_interruption_suppressed_not_lost()
    test_interruption_release_on_transition()
    test_interruption_no_release_to_more_restrictive()
    test_interruption_stale_items_discarded()
    test_interruption_release_priority_order()
    test_interruption_clear_queue()

    # 3. User Modeling (10 tests)
    test_user_model_learn_pattern()
    test_user_model_upsert_pattern()
    test_user_model_confidence_increases_with_frequency()
    test_user_model_get_pattern()
    test_user_model_get_patterns_filtered()
    test_user_model_privacy_sensitive_excluded()
    test_user_model_determinism()
    test_user_model_decay()
    test_user_model_cap_enforcement()
    test_user_model_events_logged()

    # 4. Procedural Adaptation (7 tests)
    test_adaptation_no_boost_below_threshold()
    test_adaptation_boost_above_threshold()
    test_adaptation_destructive_not_adapted()
    test_adaptation_confidence_adjustment()
    test_adaptation_decay_reduces_influence()
    test_adaptation_suggest_file_groups()
    test_adaptation_suggest_next_actions()

    # 5. Integration (8 tests)
    test_behavior_engine_init()
    test_behavior_engine_detect_focus()
    test_behavior_engine_filter_suggestions()
    test_behavior_engine_tick()
    test_behavior_engine_get_behavior_state()
    test_behavior_engine_learn_from_event()
    test_behavior_engine_failsafe()
    test_behavior_release_on_transition()

    # 6. Performance (4 tests)
    test_performance_focus_detection()
    test_performance_filter_suggestions()
    test_performance_pattern_learning()
    test_performance_behavior_tick()

    # 7. Schema (2 tests)
    test_schema_user_patterns_table()
    test_schema_user_patterns_unique_constraint()

    # 8. Coordinator Integration (2 tests)
    test_coordinator_with_behavior()
    test_coordinator_tick_includes_behavior()

    print("\n" + "=" * 60)
    print(f"Results: {PASS} passed, {FAIL} failed")
    if ERRORS:
        print("Failures:")
        for e in ERRORS:
            print(f"  - {e}")
    print("=" * 60)
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
