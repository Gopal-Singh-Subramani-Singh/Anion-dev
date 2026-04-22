# anion_presence.py — Phase 13 + 13.1: Living Presence Layer
"""
Deterministic presence state engine for the Anion assistant orb.

Defines exact presence states, deterministic transitions, debouncing,
event integration, focus-aware suppression, and observability hooks.
Does NOT perform any rendering.

Phase 13.1 additions:
  - Focus-aware pulse suppression
  - presence.suppressed / presence.suppression_cleared events
  - Critical vs non-critical attention distinction
  - on_focus_changed() integration point
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Dict, List, Optional


# ── Presence States ──

class PresenceState(str, Enum):
    """Exact states the assistant orb can occupy."""
    IDLE = "idle"
    LISTENING = "listening"
    THINKING = "thinking"
    ACTING = "acting"
    NEEDS_ATTENTION = "needs_attention"

    @classmethod
    def from_str(cls, s: str) -> "PresenceState":
        """Normalize a string to a valid PresenceState, defaulting to IDLE."""
        s = (s or "").strip().lower()
        for member in cls:
            if member.value == s:
                return member
        return cls.IDLE


# ── Visual Tokens ──

@dataclass(frozen=True)
class PresenceVisualToken:
    """Visual configuration for a given presence state."""
    accent_color: str          # CSS hex color for the accent
    glow_intensity: float      # 0.0–1.0 glow factor
    scale: float               # 1.0 = default, e.g. 1.05 = 5% larger
    opacity: float             # 0.0–1.0
    label: str                 # Short descriptive label


# Deterministic visual token map — same state always produces same visuals
VISUAL_TOKENS: Dict[PresenceState, PresenceVisualToken] = {
    PresenceState.IDLE: PresenceVisualToken(
        accent_color="#4a8cff",
        glow_intensity=0.15,
        scale=1.0,
        opacity=0.7,
        label="idle",
    ),
    PresenceState.LISTENING: PresenceVisualToken(
        accent_color="#22d3ee",
        glow_intensity=0.45,
        scale=1.02,
        opacity=0.9,
        label="listening",
    ),
    PresenceState.THINKING: PresenceVisualToken(
        accent_color="#a855f7",
        glow_intensity=0.6,
        scale=1.04,
        opacity=0.95,
        label="thinking",
    ),
    PresenceState.ACTING: PresenceVisualToken(
        accent_color="#34d399",
        glow_intensity=0.7,
        scale=1.06,
        opacity=1.0,
        label="acting",
    ),
    PresenceState.NEEDS_ATTENTION: PresenceVisualToken(
        accent_color="#ff6a3d",
        glow_intensity=0.85,
        scale=1.08,
        opacity=1.0,
        label="attention",
    ),
}


# ── Transition Event ──

@dataclass
class PresenceEvent:
    """Observability event emitted on state transitions and interactions."""
    event_type: str           # presence.state_changed | presence.attention_triggered | presence.interaction
    state: str                # current state value
    trigger: str              # what caused the transition
    timestamp: float          # monotonic timestamp
    previous_state: str = ""  # previous state (for state_changed events)


# ── Debounce Guard ──

class _DebounceLock:
    """Prevents rapid oscillation between states."""
    __slots__ = ("_min_interval_sec", "_last_ts")

    def __init__(self, min_interval_sec: float = 0.12):
        self._min_interval_sec = min_interval_sec
        self._last_ts = 0.0

    def try_acquire(self, now: float | None = None) -> bool:
        now = now if now is not None else time.monotonic()
        if now - self._last_ts < self._min_interval_sec:
            return False
        self._last_ts = now
        return True


# ── Presence Engine ──

class PresenceEngine:
    """
    Core presence state machine.

    Rules:
    - Transitions are deterministic (same trigger → same state).
    - Debounce prevents rapid oscillation (configurable min 120ms).
    - Duplicate transitions are idempotent (no event emitted).
    - Transient signals (needs_attention) auto-clear after TTL.
    - Focus suppression: during focused state, low-priority signals are suppressed.
    """

    # Transition guard: minimum 120ms between state changes
    DEFAULT_DEBOUNCE_SEC = 0.12

    # Transient state TTL: needs_attention auto-clears after 8 seconds
    ATTENTION_TTL_SEC = 8.0

    # States that are considered transient (auto-clear)
    _TRANSIENT_STATES = {PresenceState.NEEDS_ATTENTION}

    def __init__(
        self,
        debounce_sec: float = DEFAULT_DEBOUNCE_SEC,
        attention_ttl_sec: float = ATTENTION_TTL_SEC,
        event_callback: Optional[Callable[[PresenceEvent], None]] = None,
    ):
        self._state = PresenceState.IDLE
        self._debounce = _DebounceLock(debounce_sec)
        self._attention_ttl = attention_ttl_sec
        self._attention_set_at: float = 0.0
        self._event_callback = event_callback
        self._event_log: List[PresenceEvent] = []
        self._focused = False           # behavior engine focus suppression
        self._last_trigger = ""
        self._degraded = False          # backend failure flag
        self._suppressed_count = 0      # Phase 13.1: count of suppressed events in current focus session

    # ── Public API ──

    @property
    def state(self) -> PresenceState:
        return self._state

    @property
    def visual(self) -> PresenceVisualToken:
        if self._degraded:
            return PresenceVisualToken(
                accent_color="#555555",
                glow_intensity=0.1,
                scale=0.98,
                opacity=0.5,
                label="degraded",
            )
        return VISUAL_TOKENS.get(self._state, VISUAL_TOKENS[PresenceState.IDLE])

    @property
    def degraded(self) -> bool:
        return self._degraded

    @property
    def focused(self) -> bool:
        return self._focused

    @property
    def events(self) -> List[PresenceEvent]:
        return list(self._event_log)

    def transition(self, new_state: PresenceState, trigger: str = "") -> bool:
        """
        Attempt a state transition.

        Returns True if the transition was applied, False if debounced/duplicate.
        """
        # 1. Normalize
        if isinstance(new_state, str):
            new_state = PresenceState.from_str(new_state)

        # 2. Focus suppression: suppress low-priority signals when focused
        if self._focused and new_state == PresenceState.NEEDS_ATTENTION:
            # Suppress non-critical attention during focused work — deterministic rule
            self._suppressed_count += 1
            self._emit(PresenceEvent(
                event_type="presence.suppressed",
                state=self._state.value,
                trigger=trigger or "attention_signal",
                timestamp=time.monotonic(),
                previous_state="",
            ))
            return False

        # 3. Idempotency: same state → no transition
        if new_state == self._state and trigger == self._last_trigger:
            return False

        # 4. Debounce guard
        if not self._debounce.try_acquire():
            return False

        # 5. Apply transition
        previous = self._state
        self._state = new_state
        self._last_trigger = trigger

        # Track attention timing for auto-clear
        if new_state == PresenceState.NEEDS_ATTENTION:
            self._attention_set_at = time.monotonic()

        # 6. Emit observability event
        event = PresenceEvent(
            event_type="presence.state_changed",
            state=new_state.value,
            trigger=trigger or "explicit",
            timestamp=time.monotonic(),
            previous_state=previous.value,
        )
        self._emit(event)
        return True

    def check_auto_clear(self) -> bool:
        """
        Check if a transient state should auto-clear.
        Call this periodically (e.g., from a 1-second timer).
        Returns True if state was cleared.
        """
        if self._state not in self._TRANSIENT_STATES:
            return False
        if self._attention_set_at <= 0:
            return False
        elapsed = time.monotonic() - self._attention_set_at
        if elapsed >= self._attention_ttl:
            self._state = PresenceState.IDLE
            self._attention_set_at = 0.0
            self._emit(PresenceEvent(
                event_type="presence.state_changed",
                state=PresenceState.IDLE.value,
                trigger="auto_clear",
                timestamp=time.monotonic(),
                previous_state=PresenceState.NEEDS_ATTENTION.value,
            ))
            return True
        return False

    def set_focused(self, focused: bool) -> None:
        """Set focus state from the behavior engine.

        Phase 13.1: Emits suppression_cleared when transitioning out of
        focused state, if any events were suppressed during the session.
        """
        was_focused = self._focused
        self._focused = bool(focused)

        # Emit suppression_cleared when exiting focused state
        if was_focused and not self._focused and self._suppressed_count > 0:
            self._emit(PresenceEvent(
                event_type="presence.suppression_cleared",
                state=self._state.value,
                trigger=f"focus_released:suppressed_{self._suppressed_count}",
                timestamp=time.monotonic(),
            ))
            self._suppressed_count = 0
        elif not was_focused and self._focused:
            # Entering focused state — reset counter
            self._suppressed_count = 0

    def set_degraded(self, degraded: bool) -> None:
        """
        Mark backend as degraded (e.g., daemon disconnected).
        The orb shows a visually distinct degraded state.
        """
        was_degraded = self._degraded
        self._degraded = bool(degraded)
        if was_degraded != self._degraded:
            self._emit(PresenceEvent(
                event_type="presence.state_changed",
                state=self._state.value,
                trigger="degraded_changed",
                timestamp=time.monotonic(),
            ))

    def record_interaction(self, interaction_type: str = "click") -> None:
        """Record a user interaction with the orb."""
        self._emit(PresenceEvent(
            event_type="presence.interaction",
            state=self._state.value,
            trigger=interaction_type,
            timestamp=time.monotonic(),
        ))

    def trigger_attention(self, reason: str = "", critical: bool = False) -> None:
        """
        Trigger needs_attention state.

        Phase 13.1: critical=True bypasses focus suppression.
        Non-critical attention is subject to focus suppression.
        """
        if critical:
            # Critical failures ALWAYS show, even during focused work.
            # Temporarily bypass suppression for this transition.
            was_focused = self._focused
            self._focused = False
            self.transition(PresenceState.NEEDS_ATTENTION, trigger=reason or "critical_failure")
            self._focused = was_focused
        else:
            self.transition(PresenceState.NEEDS_ATTENTION, trigger=reason or "attention_signal")

        self._emit(PresenceEvent(
            event_type="presence.attention_triggered",
            state=self._state.value,
            trigger=reason or "attention_signal",
            timestamp=time.monotonic(),
        ))

    def pulse(self, trigger: str = "suggestion") -> None:
        """
        Trigger a transient visual pulse without changing state.

        Phase 13.1: Suppressed when focused to maintain orb calmness.
        """
        if self._focused:
            self._suppressed_count += 1
            self._emit(PresenceEvent(
                event_type="presence.suppressed",
                state=self._state.value,
                trigger=trigger,
                timestamp=time.monotonic(),
            ))
            return

        self._emit(PresenceEvent(
            event_type="presence.attention_triggered",
            state=self._state.value,
            trigger=trigger,
            timestamp=time.monotonic(),
        ))

    # ── System Event Mapping ──

    def on_execution_started(self) -> None:
        """Map: execution started → acting."""
        self.transition(PresenceState.ACTING, trigger="execution_started")

    def on_execution_completed(self) -> None:
        """Map: execution completed → idle."""
        self.transition(PresenceState.IDLE, trigger="execution_completed")

    def on_execution_failed(self, critical: bool = False) -> None:
        """Map: execution failed → needs_attention.

        Phase 13.1: critical=True bypasses focus suppression.
        """
        self.trigger_attention(reason="execution_failed", critical=critical)

    def on_input_active(self) -> None:
        """Map: user input active → listening."""
        self.transition(PresenceState.LISTENING, trigger="input_active")

    def on_input_inactive(self) -> None:
        """Map: user input inactive → idle (only if currently listening)."""
        if self._state == PresenceState.LISTENING:
            self.transition(PresenceState.IDLE, trigger="input_inactive")

    def on_llm_processing(self) -> None:
        """Map: LLM processing started → thinking."""
        self.transition(PresenceState.THINKING, trigger="llm_processing")

    def on_suggestion_generated(self) -> None:
        """Map: suggestion generated → brief pulse (no state change)."""
        self.pulse(trigger="suggestion_generated")

    def on_backend_connected(self) -> None:
        """Map: backend recovered → clear degraded, return to idle."""
        self.set_degraded(False)
        if self._state in (PresenceState.NEEDS_ATTENTION,):
            self.transition(PresenceState.IDLE, trigger="backend_recovered")

    def on_backend_disconnected(self) -> None:
        """Map: backend lost → degraded state."""
        self.set_degraded(True)

    def on_focus_changed(self, behavior_state: str) -> None:
        """Phase 13.1: Map behavior focus state to presence suppression.

        Deterministic mapping:
          - "focused" → set_focused(True)
          - all others → set_focused(False)

        This is the single integration point for the behavior engine.
        """
        self.set_focused(behavior_state == "focused")

    @property
    def suppressed_count(self) -> int:
        """Count of events suppressed in the current focus session."""
        return self._suppressed_count

    # ── Internal ──

    def _emit(self, event: PresenceEvent) -> None:
        """Emit an event and keep bounded log."""
        self._event_log.append(event)
        # Keep log bounded
        if len(self._event_log) > 200:
            self._event_log = self._event_log[-100:]
        if self._event_callback:
            try:
                self._event_callback(event)
            except Exception:
                pass  # Never crash from callback failure

    def reset(self) -> None:
        """Reset engine to initial state (for testing)."""
        self._state = PresenceState.IDLE
        self._degraded = False
        self._focused = False
        self._attention_set_at = 0.0
        self._last_trigger = ""
        self._suppressed_count = 0
        self._event_log.clear()
