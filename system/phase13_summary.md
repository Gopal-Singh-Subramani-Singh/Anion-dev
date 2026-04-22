# Anion Phase 13: Living Presence Layer

## 1) Summary of Presence Layer Implementation

Phase 13 adds a persistent, lightweight assistant presence to Anion without redesigning backend systems or introducing continuous animations. The system transforms Anion from a panel-based assistant into an ambient, always-visible system presence through a floating orb that reflects real system state deterministically.

Key guarantees:
- No continuous animation loops — updates only on state change.
- Deterministic state machine — same inputs always produce same visual output.
- Minimal performance impact — debounce prevents rapid oscillation.
- Focus suppression — low-priority signals are suppressed during focused work.
- Graceful degradation — orb shows degraded state when backend fails.

## 2) UI Components Added

### AssistantOrb (`ui/AssistantOrb.qml`)
- Floating capsule/orb anchored to bottom-right corner.
- 36px main body with 48px glow ring.
- Hover → label pill appears (state name).
- Click → opens assistant panel (tab 6).
- One-shot pulse ring animation for transient signals.
- No continuous re-render — all visual changes driven by property bindings.
- z-index 500 — visible but never steals focus.

### Integration in Main.qml
- Orb placed above footer, always visible.
- Connected to backend `presenceState*` properties.
- Pulse signal triggers one-shot ring expansion + fade.

## 3) State System Definition

### States (PresenceState enum)

| State | Value | Accent Color | Glow | Scale | Trigger |
|-------|-------|-------------|------|-------|---------|
| **idle** | `idle` | `#4a8cff` | 0.15 | 1.00 | System calm / execution done |
| **listening** | `listening` | `#22d3ee` | 0.45 | 1.02 | User input active |
| **thinking** | `thinking` | `#a855f7` | 0.60 | 1.04 | LLM processing |
| **acting** | `acting` | `#34d399` | 0.70 | 1.06 | Plan execution running |
| **needs_attention** | `needs_attention` | `#ff6a3d` | 0.85 | 1.08 | Failure / critical event |

### Degraded State
When backend disconnects: `#555555`, opacity 0.5, scale 0.98, label "degraded".

### Transition Rules
- Debounce: minimum 120ms between transitions.
- Idempotency: same state + same trigger → no duplicate event.
- Focus suppression: `needs_attention` suppressed when focused.
- Auto-clear: `needs_attention` returns to `idle` after 8s TTL.

## 4) Event Mappings

### System Event → Presence State

| System Event | → State | Trigger |
|-------------|---------|---------|
| Intent submitted / LLM processing | `thinking` | `llm_processing` |
| Assistant responding | `thinking` | `llm_processing` |
| Plan approval started | `acting` | `execution_started` |
| Plan execution started | `acting` | `execution_started` |
| Response completed | `idle` | `execution_completed` |
| Response failed | `needs_attention` | `execution_failed` |
| Suggestion generated | pulse (no change) | `suggestion_generated` |
| Backend disconnected | degraded flag | `backend_disconnected` |
| Backend reconnected | clear degraded | `backend_recovered` |

### Observability Events Emitted

| Event Type | Payload |
|-----------|---------|
| `presence.state_changed` | state, trigger, timestamp, previous_state |
| `presence.attention_triggered` | state, trigger, timestamp |
| `presence.interaction` | state, trigger (click/hover), timestamp |

All events logged to daemon via `_log_ui_event()`.

## 5) Performance Characteristics

- **State transitions**: <0.1ms per transition (1000 transitions in <100ms measured).
- **No continuous render**: QML `Behavior` animations fire only on property change.
- **Debounce**: 120ms minimum prevents UI thrashing.
- **Event log bounded**: capped at 200 entries.
- **Auto-clear timer**: 2s interval, minimal CPU cost.
- **No GPU-heavy effects**: no particle systems, no continuous shaders.
- **Animation durations**: 150–300ms, all eased with OutCubic.

## 6) Edge Cases Handled

- **Backend failure**: Orb shows degraded state (gray, low opacity), system remains usable.
- **Rapid state changes**: Debounce prevents flickering; only first transition in 120ms window applies.
- **Duplicate transitions**: Same state + same trigger is idempotent — no event emitted.
- **Focus suppression**: `needs_attention` suppressed during focused work to avoid distraction.
- **Auto-clear**: Transient `needs_attention` returns to idle after 8 seconds.
- **Bad callback**: Engine catches callback exceptions — never crashes from observer failure.
- **Missing presence module**: Backend gracefully degrades if `anion_presence` import fails.
- **String normalization**: State strings are lowercased and matched; unknown values default to `idle`.

## 7) Remaining Limitations (v1)

- Orb is not draggable — anchored to bottom-right corner only.
- No complex gesture support (no long-press, no drag).
- Focus state integration with behavior engine requires behavior engine to call `set_focused()` — not yet wired.
- No persistent state across sessions — orb resets to idle on restart.
- Pulse animation is one-shot; rapid pulses within 350ms are coalesced.
- Orb visibility cannot be toggled by user preference (always visible).

## 8) Files Modified/Created

### New Files
- `system/anion_presence.py` — Core presence state engine
- `system/anion_ui_qt/ui/AssistantOrb.qml` — Floating orb QML component
- `system/test_phase13.py` — 59 tests covering all presence behaviors
- `system/phase13_summary.md` — This document

### Modified Files
- `system/anion_ui_qt/backend.py` — Added presence signals, properties, event hooks
- `system/anion_ui_qt/ui/Main.qml` — Added orb component + pulse connection

## 9) Test Results

59 tests, all passing:
- State definitions: 4 tests
- Visual tokens: 7 tests
- State transitions: 8 tests
- Idempotency: 2 tests
- Debounce: 3 tests
- Focus suppression: 4 tests
- Auto-clear: 3 tests
- System event mapping: 10 tests
- Degraded mode: 4 tests
- Interaction recording: 2 tests
- Observability: 5 tests
- Performance: 3 tests
- Reset: 1 test
- Full lifecycle: 3 tests
