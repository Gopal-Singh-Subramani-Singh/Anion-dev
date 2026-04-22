# test_phase13.py — Phase 13: Living Presence Layer Tests
"""
Tests for the Anion Presence Engine (anion_presence.py).

Covers:
- State transitions correctness
- Event mapping accuracy
- No duplicate transitions (idempotency)
- Performance under rapid updates
- Suppression during focused state
- Auto-clear of transient states
- Degraded mode behavior
- Visual token determinism
- Observability event emission
"""
from __future__ import annotations

import sys
import os
import time

# Ensure system dir is on path for imports
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import pytest
from anion_presence import (
    PresenceEngine,
    PresenceEvent,
    PresenceState,
    PresenceVisualToken,
    VISUAL_TOKENS,
    _DebounceLock,
)


# ── Fixtures ──

class EventCollector:
    """Collect events emitted by the PresenceEngine."""
    def __init__(self):
        self.events: list[PresenceEvent] = []

    def __call__(self, event: PresenceEvent):
        self.events.append(event)

    def clear(self):
        self.events.clear()

    @property
    def last(self) -> PresenceEvent | None:
        return self.events[-1] if self.events else None

    @property
    def state_changes(self) -> list[PresenceEvent]:
        return [e for e in self.events if e.event_type == "presence.state_changed"]

    @property
    def pulses(self) -> list[PresenceEvent]:
        return [e for e in self.events if e.event_type == "presence.attention_triggered"]

    @property
    def interactions(self) -> list[PresenceEvent]:
        return [e for e in self.events if e.event_type == "presence.interaction"]


@pytest.fixture
def collector():
    return EventCollector()


@pytest.fixture
def engine(collector):
    return PresenceEngine(debounce_sec=0.0, event_callback=collector)


# ═════════════════════════════════════════
# PART 1: State Definitions & Visual Tokens
# ═════════════════════════════════════════

class TestPresenceState:
    """Verify all states are defined and can be normalized."""

    def test_all_states_defined(self):
        expected = {"idle", "listening", "thinking", "acting", "needs_attention"}
        actual = {s.value for s in PresenceState}
        assert actual == expected

    def test_from_str_valid(self):
        for state in PresenceState:
            assert PresenceState.from_str(state.value) == state

    def test_from_str_unknown_defaults_idle(self):
        assert PresenceState.from_str("unknown") == PresenceState.IDLE
        assert PresenceState.from_str("") == PresenceState.IDLE
        assert PresenceState.from_str(None) == PresenceState.IDLE

    def test_from_str_case_insensitive(self):
        # from_str lowercases input, so mixed-case works
        assert PresenceState.from_str("IDLE") == PresenceState.IDLE
        assert PresenceState.from_str("Thinking") == PresenceState.THINKING
        assert PresenceState.from_str("ACTING") == PresenceState.ACTING
        # Completely wrong input still defaults to IDLE
        assert PresenceState.from_str("bogus") == PresenceState.IDLE


class TestVisualTokens:
    """Verify each state has deterministic visual tokens."""

    def test_all_states_have_tokens(self):
        for state in PresenceState:
            assert state in VISUAL_TOKENS, f"Missing visual token for {state}"

    def test_tokens_are_frozen(self):
        for state, token in VISUAL_TOKENS.items():
            assert isinstance(token, PresenceVisualToken)
            # frozen dataclass — should raise on mutation
            with pytest.raises(AttributeError):
                token.accent_color = "#000000"

    def test_token_determinism(self):
        """Same state → same token, always."""
        for _ in range(10):
            for state in PresenceState:
                token = VISUAL_TOKENS[state]
                assert token == VISUAL_TOKENS[state]

    def test_visual_distinctions(self):
        """Each state has a unique accent color."""
        colors = set()
        for state, token in VISUAL_TOKENS.items():
            assert token.accent_color not in colors, f"Duplicate color: {token.accent_color}"
            colors.add(token.accent_color)

    def test_glow_intensity_range(self):
        for token in VISUAL_TOKENS.values():
            assert 0.0 <= token.glow_intensity <= 1.0

    def test_scale_range(self):
        for token in VISUAL_TOKENS.values():
            assert 0.8 <= token.scale <= 1.2

    def test_opacity_range(self):
        for token in VISUAL_TOKENS.values():
            assert 0.0 <= token.opacity <= 1.0


# ═════════════════════════════════════════
# PART 2: State Transitions
# ═════════════════════════════════════════

class TestStateTransitions:
    """Verify deterministic state transitions."""

    def test_initial_state_is_idle(self, engine):
        assert engine.state == PresenceState.IDLE

    def test_transition_to_listening(self, engine, collector):
        result = engine.transition(PresenceState.LISTENING, "input_active")
        assert result is True
        assert engine.state == PresenceState.LISTENING
        assert len(collector.state_changes) == 1
        assert collector.last.state == "listening"
        assert collector.last.previous_state == "idle"

    def test_transition_to_thinking(self, engine):
        engine.transition(PresenceState.THINKING, "llm_processing")
        assert engine.state == PresenceState.THINKING

    def test_transition_to_acting(self, engine):
        engine.transition(PresenceState.ACTING, "execution_started")
        assert engine.state == PresenceState.ACTING

    def test_transition_to_needs_attention(self, engine):
        engine.transition(PresenceState.NEEDS_ATTENTION, "failure")
        assert engine.state == PresenceState.NEEDS_ATTENTION

    def test_transition_back_to_idle(self, engine, collector):
        engine.transition(PresenceState.ACTING, "exec")
        engine.transition(PresenceState.IDLE, "exec_done")
        assert engine.state == PresenceState.IDLE
        assert len(collector.state_changes) == 2

    def test_deterministic_transitions(self, engine, collector):
        """Same input always produces same output."""
        sequence = [
            (PresenceState.LISTENING, "input"),
            (PresenceState.THINKING, "llm"),
            (PresenceState.ACTING, "exec"),
            (PresenceState.IDLE, "done"),
        ]
        for state, trigger in sequence:
            engine.transition(state, trigger)

        # Reset and replay — same results
        engine.reset()
        collector.clear()
        for state, trigger in sequence:
            engine.transition(state, trigger)

        assert len(collector.state_changes) == 4
        assert [e.state for e in collector.state_changes] == ["listening", "thinking", "acting", "idle"]

    def test_string_state_normalization(self, engine):
        """Passing a string instead of enum still works."""
        result = engine.transition("listening", "input")
        assert result is True
        assert engine.state == PresenceState.LISTENING


# ═════════════════════════════════════════
# PART 3: Idempotency
# ═════════════════════════════════════════

class TestIdempotency:
    """Repeated events must not cause duplicate transitions."""

    def test_same_state_same_trigger_no_duplicate(self, engine, collector):
        engine.transition(PresenceState.LISTENING, "input")
        count_before = len(collector.state_changes)

        # Same state + same trigger → idempotent
        result = engine.transition(PresenceState.LISTENING, "input")
        assert result is False
        assert len(collector.state_changes) == count_before

    def test_same_state_different_trigger_produces_event(self, engine, collector):
        engine.transition(PresenceState.LISTENING, "input")
        result = engine.transition(PresenceState.LISTENING, "refocus")
        assert result is True  # different trigger → new event
        assert len(collector.state_changes) == 2


# ═════════════════════════════════════════
# PART 4: Debounce
# ═════════════════════════════════════════

class TestDebounce:
    """Prevent rapid oscillation between states."""

    def test_debounce_lock(self):
        lock = _DebounceLock(min_interval_sec=0.1)
        now = 1000.0
        assert lock.try_acquire(now) is True
        assert lock.try_acquire(now + 0.05) is False  # too soon
        assert lock.try_acquire(now + 0.15) is True   # enough time

    def test_engine_debounce(self, collector):
        engine = PresenceEngine(debounce_sec=0.5, event_callback=collector)
        engine.transition(PresenceState.LISTENING, "a")
        # Immediate second transition should be debounced
        result = engine.transition(PresenceState.THINKING, "b")
        assert result is False
        assert engine.state == PresenceState.LISTENING

    def test_rapid_transitions_debounced(self, collector):
        engine = PresenceEngine(debounce_sec=0.2, event_callback=collector)
        # Rapid-fire transitions
        results = []
        for i in range(20):
            results.append(engine.transition(PresenceState.ACTING, f"trigger_{i}"))
        # Only the first should succeed (rest debounced)
        assert results[0] is True
        assert sum(results) <= 2  # At most 1-2 succeed


# ═════════════════════════════════════════
# PART 5: Focus Suppression
# ═════════════════════════════════════════

class TestFocusSuppression:
    """Suppress low-priority signals during focused state."""

    def test_attention_suppressed_when_focused(self, engine, collector):
        engine.set_focused(True)
        result = engine.transition(PresenceState.NEEDS_ATTENTION, "failure")
        assert result is False
        assert engine.state == PresenceState.IDLE

    def test_attention_works_when_not_focused(self, engine, collector):
        engine.set_focused(False)
        result = engine.transition(PresenceState.NEEDS_ATTENTION, "failure")
        assert result is True
        assert engine.state == PresenceState.NEEDS_ATTENTION

    def test_non_attention_states_not_suppressed(self, engine):
        engine.set_focused(True)
        # Acting should still work even when focused
        result = engine.transition(PresenceState.ACTING, "exec")
        assert result is True
        assert engine.state == PresenceState.ACTING

    def test_focus_state_tracking(self, engine):
        assert engine.focused is False
        engine.set_focused(True)
        assert engine.focused is True
        engine.set_focused(False)
        assert engine.focused is False


# ═════════════════════════════════════════
# PART 6: Auto-Clear
# ═════════════════════════════════════════

class TestAutoClear:
    """Transient states auto-clear after TTL."""

    def test_attention_auto_clears(self, collector):
        engine = PresenceEngine(
            debounce_sec=0.0,
            attention_ttl_sec=0.1,
            event_callback=collector,
        )
        engine.transition(PresenceState.NEEDS_ATTENTION, "failure")
        assert engine.state == PresenceState.NEEDS_ATTENTION

        time.sleep(0.15)
        cleared = engine.check_auto_clear()
        assert cleared is True
        assert engine.state == PresenceState.IDLE

    def test_idle_does_not_auto_clear(self, engine):
        cleared = engine.check_auto_clear()
        assert cleared is False

    def test_non_transient_states_dont_auto_clear(self, engine):
        engine.transition(PresenceState.ACTING, "exec")
        time.sleep(0.01)
        cleared = engine.check_auto_clear()
        assert cleared is False
        assert engine.state == PresenceState.ACTING


# ═════════════════════════════════════════
# PART 7: System Event Mapping
# ═════════════════════════════════════════

class TestSystemEventMapping:
    """Verify system events map to correct presence states."""

    def test_execution_started(self, engine):
        engine.on_execution_started()
        assert engine.state == PresenceState.ACTING

    def test_execution_completed(self, engine):
        engine.on_execution_started()
        engine.on_execution_completed()
        assert engine.state == PresenceState.IDLE

    def test_execution_failed(self, engine):
        engine.on_execution_started()
        engine.on_execution_failed()
        assert engine.state == PresenceState.NEEDS_ATTENTION

    def test_input_active(self, engine):
        engine.on_input_active()
        assert engine.state == PresenceState.LISTENING

    def test_input_inactive_from_listening(self, engine):
        engine.on_input_active()
        engine.on_input_inactive()
        assert engine.state == PresenceState.IDLE

    def test_input_inactive_from_other_state(self, engine):
        engine.on_execution_started()
        engine.on_input_inactive()
        # Should NOT change state — only clears listening
        assert engine.state == PresenceState.ACTING

    def test_llm_processing(self, engine):
        engine.on_llm_processing()
        assert engine.state == PresenceState.THINKING

    def test_suggestion_generated_pulse(self, engine, collector):
        engine.on_suggestion_generated()
        # State should NOT change
        assert engine.state == PresenceState.IDLE
        # But a pulse event should be emitted
        assert len(collector.pulses) == 1

    def test_backend_connected(self, engine):
        engine.on_backend_disconnected()
        assert engine.degraded is True
        engine.on_backend_connected()
        assert engine.degraded is False

    def test_backend_disconnected(self, engine):
        engine.on_backend_disconnected()
        assert engine.degraded is True


# ═════════════════════════════════════════
# PART 8: Degraded Mode
# ═════════════════════════════════════════

class TestDegradedMode:
    """Verify degraded visual mode when backend fails."""

    def test_degraded_visual_token(self, engine):
        engine.set_degraded(True)
        v = engine.visual
        assert v.accent_color == "#555555"
        assert v.label == "degraded"
        assert v.opacity < 0.6

    def test_normal_visual_token(self, engine):
        engine.set_degraded(False)
        v = engine.visual
        assert v.accent_color == VISUAL_TOKENS[PresenceState.IDLE].accent_color

    def test_degraded_emits_event(self, engine, collector):
        engine.set_degraded(True)
        assert len(collector.state_changes) == 1
        assert collector.last.trigger == "degraded_changed"

    def test_idempotent_degraded(self, engine, collector):
        engine.set_degraded(True)
        engine.set_degraded(True)  # No duplicate event
        assert len(collector.state_changes) == 1


# ═════════════════════════════════════════
# PART 9: Interaction Recording
# ═════════════════════════════════════════

class TestInteraction:
    """Verify interaction events are recorded."""

    def test_click_interaction(self, engine, collector):
        engine.record_interaction("click")
        assert len(collector.interactions) == 1
        assert collector.last.trigger == "click"

    def test_hover_interaction(self, engine, collector):
        engine.record_interaction("hover")
        assert len(collector.interactions) == 1
        assert collector.last.trigger == "hover"


# ═════════════════════════════════════════
# PART 10: Observability Events
# ═════════════════════════════════════════

class TestObservability:
    """Verify observability event structure."""

    def test_event_has_required_fields(self, engine, collector):
        engine.transition(PresenceState.ACTING, "exec")
        event = collector.last
        assert event is not None
        assert hasattr(event, "event_type")
        assert hasattr(event, "state")
        assert hasattr(event, "trigger")
        assert hasattr(event, "timestamp")

    def test_state_changed_event(self, engine, collector):
        engine.transition(PresenceState.THINKING, "llm")
        event = collector.last
        assert event.event_type == "presence.state_changed"
        assert event.state == "thinking"
        assert event.trigger == "llm"
        assert event.previous_state == "idle"

    def test_attention_triggered_event(self, engine, collector):
        engine.trigger_attention("test_failure")
        events = collector.events
        attn = [e for e in events if e.event_type == "presence.attention_triggered"]
        assert len(attn) >= 1
        assert attn[0].trigger == "test_failure"

    def test_interaction_event(self, engine, collector):
        engine.record_interaction("click")
        event = collector.last
        assert event.event_type == "presence.interaction"
        assert event.trigger == "click"

    def test_event_log_bounded(self, engine, collector):
        for i in range(250):
            engine.transition(PresenceState.ACTING, f"trigger_{i}")
            engine.transition(PresenceState.IDLE, f"done_{i}")
        # Internal log should be bounded
        assert len(engine.events) <= 200


# ═════════════════════════════════════════
# PART 11: Performance Under Rapid Updates
# ═════════════════════════════════════════

class TestPerformance:
    """Engine must remain responsive under high-frequency state changes."""

    def test_rapid_updates_no_crash(self, engine, collector):
        """1000 rapid transitions must complete without error."""
        for i in range(1000):
            state = list(PresenceState)[i % len(PresenceState)]
            engine.transition(state, f"rapid_{i}")
        # Engine is still functional
        assert engine.state is not None

    def test_rapid_updates_bounded_time(self, engine, collector):
        """1000 transitions must complete in under 100ms."""
        t0 = time.monotonic()
        for i in range(1000):
            state = list(PresenceState)[i % len(PresenceState)]
            engine.transition(state, f"perf_{i}")
        elapsed = time.monotonic() - t0
        assert elapsed < 0.1, f"Too slow: {elapsed:.3f}s for 1000 transitions"

    def test_callback_failure_does_not_crash(self):
        """Bad callback must not crash the engine."""
        def bad_callback(event):
            raise RuntimeError("callback explosion")

        engine = PresenceEngine(debounce_sec=0.0, event_callback=bad_callback)
        # Should not raise
        engine.transition(PresenceState.ACTING, "test")
        assert engine.state == PresenceState.ACTING


# ═════════════════════════════════════════
# PART 12: Reset
# ═════════════════════════════════════════

class TestReset:
    """Verify engine reset clears all state."""

    def test_reset_clears_state(self, engine, collector):
        engine.transition(PresenceState.ACTING, "exec")
        engine.set_degraded(True)
        engine.set_focused(True)
        engine.reset()

        assert engine.state == PresenceState.IDLE
        assert engine.degraded is False
        assert engine.focused is False
        assert len(engine.events) == 0


# ═════════════════════════════════════════
# PART 13: Full Lifecycle
# ═════════════════════════════════════════

class TestFullLifecycle:
    """End-to-end lifecycle: user types → assistant responds → execution → idle."""

    def test_full_assistant_lifecycle(self, engine, collector):
        # 1. User starts typing
        engine.on_input_active()
        assert engine.state == PresenceState.LISTENING

        # 2. User submits, LLM starts
        engine.on_llm_processing()
        assert engine.state == PresenceState.THINKING

        # 3. Plan execution starts
        engine.on_execution_started()
        assert engine.state == PresenceState.ACTING

        # 4. Execution completes
        engine.on_execution_completed()
        assert engine.state == PresenceState.IDLE

        # Verify all transitions were recorded
        states = [e.state for e in collector.state_changes]
        assert states == ["listening", "thinking", "acting", "idle"]

    def test_failure_lifecycle(self, engine, collector):
        engine.on_llm_processing()
        engine.on_execution_failed()
        assert engine.state == PresenceState.NEEDS_ATTENTION

    def test_recovery_lifecycle(self, engine, collector):
        engine.on_backend_disconnected()
        assert engine.degraded is True
        engine.on_backend_connected()
        assert engine.degraded is False


# ═════════════════════════════════════════════════════════════════
# PHASE 13.1: Focus-Aware Presence Suppression Tests
# ═════════════════════════════════════════════════════════════════

class TestFocusWiring:
    """Phase 13.1 PART 1: Focus signal wiring via on_focus_changed()."""

    def test_focused_maps_to_true(self, engine):
        engine.on_focus_changed("focused")
        assert engine.focused is True

    def test_active_maps_to_false(self, engine):
        engine.on_focus_changed("focused")
        engine.on_focus_changed("active")
        assert engine.focused is False

    def test_idle_maps_to_false(self, engine):
        engine.on_focus_changed("focused")
        engine.on_focus_changed("idle")
        assert engine.focused is False

    def test_interruptible_maps_to_false(self, engine):
        engine.on_focus_changed("focused")
        engine.on_focus_changed("interruptible")
        assert engine.focused is False

    def test_unknown_maps_to_false(self, engine):
        engine.on_focus_changed("focused")
        engine.on_focus_changed("unknown_state")
        assert engine.focused is False

    def test_empty_maps_to_false(self, engine):
        engine.on_focus_changed("focused")
        engine.on_focus_changed("")
        assert engine.focused is False


class TestPulseSuppression:
    """Phase 13.1 PART 2: Pulse suppression during focused state."""

    def test_pulse_suppressed_when_focused(self, engine, collector):
        engine.set_focused(True)
        engine.on_suggestion_generated()
        # State should NOT change
        assert engine.state == PresenceState.IDLE
        # No pulse event emitted
        assert len(collector.pulses) == 0

    def test_pulse_visible_when_not_focused(self, engine, collector):
        engine.set_focused(False)
        engine.on_suggestion_generated()
        assert engine.state == PresenceState.IDLE
        # Pulse event should be emitted
        assert len(collector.pulses) == 1

    def test_execution_visible_when_focused(self, engine):
        """Execution state must always be visible, even during focus."""
        engine.set_focused(True)
        engine.on_execution_started()
        assert engine.state == PresenceState.ACTING

    def test_execution_complete_visible_when_focused(self, engine):
        engine.set_focused(True)
        engine.on_execution_started()
        engine.on_execution_completed()
        assert engine.state == PresenceState.IDLE


class TestSuppressedEvents:
    """Phase 13.1 PART 2: presence.suppressed event emission."""

    def test_suppressed_event_on_attention_during_focus(self, engine, collector):
        engine.set_focused(True)
        engine.transition(PresenceState.NEEDS_ATTENTION, "low_pri_failure")
        suppressed = [e for e in collector.events if e.event_type == "presence.suppressed"]
        assert len(suppressed) == 1
        assert suppressed[0].trigger == "low_pri_failure"

    def test_suppressed_event_on_pulse_during_focus(self, engine, collector):
        engine.set_focused(True)
        engine.pulse("suggestion_generated")
        suppressed = [e for e in collector.events if e.event_type == "presence.suppressed"]
        assert len(suppressed) == 1
        assert suppressed[0].trigger == "suggestion_generated"

    def test_suppressed_count_tracks(self, engine):
        engine.set_focused(True)
        assert engine.suppressed_count == 0
        engine.pulse("s1")
        assert engine.suppressed_count == 1
        engine.pulse("s2")
        assert engine.suppressed_count == 2
        engine.transition(PresenceState.NEEDS_ATTENTION, "s3")
        assert engine.suppressed_count == 3


class TestSuppressionCleared:
    """Phase 13.1 PART 2: presence.suppression_cleared on focus release."""

    def test_cleared_event_on_focus_release_with_suppressions(self, engine, collector):
        engine.set_focused(True)
        engine.pulse("s1")
        engine.pulse("s2")
        engine.set_focused(False)
        cleared = [e for e in collector.events if e.event_type == "presence.suppression_cleared"]
        assert len(cleared) == 1
        assert "suppressed_2" in cleared[0].trigger

    def test_no_cleared_event_when_no_suppressions(self, engine, collector):
        engine.set_focused(True)
        engine.set_focused(False)
        cleared = [e for e in collector.events if e.event_type == "presence.suppression_cleared"]
        assert len(cleared) == 0

    def test_suppressed_count_resets_on_focus_release(self, engine):
        engine.set_focused(True)
        engine.pulse("s1")
        engine.pulse("s2")
        assert engine.suppressed_count == 2
        engine.set_focused(False)
        assert engine.suppressed_count == 0

    def test_suppressed_count_resets_on_focus_enter(self, engine):
        """Entering focus resets the counter from any previous state."""
        engine.set_focused(True)
        engine.pulse("s1")
        engine.set_focused(False)
        engine.set_focused(True)
        assert engine.suppressed_count == 0


class TestCriticalBypass:
    """Phase 13.1 PART 2: Critical failures bypass focus suppression."""

    def test_critical_failure_visible_when_focused(self, engine):
        engine.set_focused(True)
        engine.on_execution_failed(critical=True)
        assert engine.state == PresenceState.NEEDS_ATTENTION

    def test_non_critical_failure_suppressed_when_focused(self, engine):
        engine.set_focused(True)
        engine.on_execution_failed(critical=False)
        assert engine.state != PresenceState.NEEDS_ATTENTION

    def test_critical_attention_direct_call_when_focused(self, engine):
        engine.set_focused(True)
        engine.trigger_attention("data_loss", critical=True)
        assert engine.state == PresenceState.NEEDS_ATTENTION

    def test_critical_preserves_focus_flag(self, engine):
        """Critical bypass must not permanently disable focus suppression."""
        engine.set_focused(True)
        engine.trigger_attention("data_loss", critical=True)
        assert engine.focused is True  # Focus flag still set
        # Subsequent non-critical should still be suppressed
        engine.transition(PresenceState.IDLE, "clear")
        result = engine.transition(PresenceState.NEEDS_ATTENTION, "low_pri")
        assert result is False  # Still suppressed


class TestFocusStability:
    """Phase 13.1 PART 4: No flicker, no stale state, no replay."""

    def test_no_duplicate_suppression_events(self, engine, collector):
        """Repeated focused + same trigger should produce one suppressed event each."""
        engine.set_focused(True)
        engine.pulse("s1")
        engine.pulse("s1")
        suppressed = [e for e in collector.events if e.event_type == "presence.suppressed"]
        assert len(suppressed) == 2  # Each call produces one

    def test_no_flicker_under_repeated_focus_events(self, engine, collector):
        """Repeated on_focus_changed('focused') should not cause state changes."""
        engine.on_focus_changed("focused")
        engine.on_focus_changed("focused")
        engine.on_focus_changed("focused")
        # No state change events should fire (focus doesn't change state)
        assert len(collector.state_changes) == 0
        assert engine.focused is True

    def test_no_replay_after_focus_ends(self, engine, collector):
        """Suppressed events are NOT replayed when focus ends."""
        engine.set_focused(True)
        engine.pulse("s1")
        engine.pulse("s2")
        engine.transition(PresenceState.NEEDS_ATTENTION, "low_pri")
        collector.clear()

        engine.set_focused(False)
        # Only a suppression_cleared event — no replayed pulses or attention
        pulses = [e for e in collector.events if e.event_type == "presence.attention_triggered"]
        state_changes = [e for e in collector.events if e.event_type == "presence.state_changed"]
        assert len(pulses) == 0
        assert len(state_changes) == 0

    def test_orb_stays_idle_during_focused_noise(self, engine):
        """Orb remains calm (idle) when bombarded with low-priority signals during focus."""
        engine.set_focused(True)
        for i in range(20):
            engine.pulse(f"suggestion_{i}")
            engine.transition(PresenceState.NEEDS_ATTENTION, f"noise_{i}")
        assert engine.state == PresenceState.IDLE


class TestFocusFailureFallback:
    """Phase 13.1 PART 7: Fail-open when behavior signal unavailable."""

    def test_default_state_is_non_focused(self, engine):
        """Fresh engine should not be focused (fail-open)."""
        assert engine.focused is False

    def test_reset_clears_focus(self, engine):
        engine.set_focused(True)
        engine.reset()
        assert engine.focused is False
        assert engine.suppressed_count == 0

    def test_presence_functional_without_focus_input(self, engine, collector):
        """Without any focus input, all signals pass through normally."""
        engine.on_suggestion_generated()
        assert len(collector.pulses) == 1
        engine.on_execution_failed()
        assert engine.state == PresenceState.NEEDS_ATTENTION


class TestFocusedLifecycle:
    """Phase 13.1: Full lifecycle with focus transitions."""

    def test_focused_execution_lifecycle(self, engine, collector):
        """User is focused → executes command → returns to idle. All visible."""
        engine.on_focus_changed("focused")
        assert engine.focused is True

        engine.on_llm_processing()
        assert engine.state == PresenceState.THINKING

        engine.on_execution_started()
        assert engine.state == PresenceState.ACTING

        engine.on_execution_completed()
        assert engine.state == PresenceState.IDLE

        states = [e.state for e in collector.state_changes]
        assert states == ["thinking", "acting", "idle"]

    def test_focused_with_suppressed_noise(self, engine, collector):
        """Focus active → noise suppressed → focus ends → clean state."""
        engine.on_focus_changed("focused")

        # Low-priority noise
        engine.pulse("s1")
        engine.transition(PresenceState.NEEDS_ATTENTION, "noise")

        # High-priority execution
        engine.on_execution_started()
        assert engine.state == PresenceState.ACTING

        engine.on_execution_completed()
        assert engine.state == PresenceState.IDLE

        # Focus ends
        engine.on_focus_changed("active")
        assert engine.focused is False

        # Orb should be idle, no stale state
        assert engine.state == PresenceState.IDLE

    def test_focus_transition_cycle(self, engine, collector):
        """Multiple focus transitions don't cause instability."""
        for behavior_state in ["focused", "active", "focused", "idle", "focused", "interruptible"]:
            engine.on_focus_changed(behavior_state)

        # Only "focused" should set focused=True; all others False
        # Final state is "interruptible" → focused=False
        assert engine.focused is False

