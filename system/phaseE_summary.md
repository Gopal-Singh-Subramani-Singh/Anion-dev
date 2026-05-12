# Phase E: Embodiment / Ambient Presence Layer — Summary

## Overview

Phase E adds a **persistent ambient presence surface** that makes Anion feel continuously
present on the desktop, even when the full assistant view is closed. It is a thin
embodied surface over existing intelligence — not a separate product.

## Deliverables

### A. Persistent Ambient Presence Bar ✅
A slim floating top capsule (`AmbientPresenceBar.qml`) that remains visible in normal
desktop use. It is non-intrusive, does not steal focus, and does not block interaction.

### B. Live State Snapshot ✅
The bar displays 5 compact, continuously-updated state signals:
- **Anion status** — available / listening / thinking / has nudge / offline
- **Workspace label** — current workspace, compressed
- **Session duration** — compact form (e.g. `1h 24m`)
- **Focus context** — active file basename or window
- **Nudge indicator** — badge + one-line preview when available

### C. Ambient Nudge Indicator ✅
Nudges surface through the bar with a subtle accent pill, not via popups.
Right-click dismisses without opening assistant.

### D. Presence Signaling ✅
Five distinct visual states via `PresenceStatusIndicator.qml`:
1. Idle/ambient — calm blue dot
2. Listening/ready — cyan dot
3. Thinking/streaming — purple pulsing dot
4. Has something to say — orange dot + nudge badge
5. Offline/degraded — gray warning dot

### E. Instant Expansion ✅
Click the bar → opens full assistant with current context loaded.
Existing hotkey (Ctrl+Space) still works independently.

### F. Lightweight Status Model ✅
`_refresh_ambient_presence()` aggregates state from existing engines every 10 seconds.
No new daemon calls — reuses cached window context, workspace name, presence state.

### G. Resource Constraints ✅
- 10-second periodic refresh (event-driven for nudge/thinking)
- No continuous animation loops (pulses are single-cycle)
- Change detection prevents unnecessary signal emission
- Pure formatting functions with no state or allocations

## Files Created/Modified

| File | Type | Purpose |
|------|------|---------|
| `assistant/presence_formatter.py` | **New** | Pure formatting helpers for bar labels |
| `anion_ui_qt/ui/AmbientPresenceBar.qml` | **New** | Main ambient bar component |
| `anion_ui_qt/ui/PresenceStatusIndicator.qml` | **New** | Status dot visualization |
| `anion_ui_qt/ui/PresenceContextLabel.qml` | **New** | Compact icon+label component |
| `anion_ui_qt/backend.py` | **Modified** | Ambient model properties + signals |
| `anion_ui_qt/ui/MainPhaseD.qml` | **Modified** | Ambient bar integration |
| `anion_ui_qt/ui/Main_new.qml` | **Modified** | Ambient bar integration |
| `anion_ui_qt/ui/DesignTokens.qml` | **Modified** | Ambient bar tokens |
| `test_phaseE.py` | **New** | 70 automated tests |
| `manual_phaseE_validation.py` | **New** | 58 manual validation checks |

## Architecture

```
Awareness / Continuity / Assistant State
  ↓ (cached data — no new queries)
_refresh_ambient_presence() [10s timer]
  ↓ (format_* pure functions)
Ambient Properties (ambientAnionStatus, etc.)
  ↓ (Qt Property/Signal)
AmbientPresenceBar.qml
  ↓ (click)
ambientBarClicked() → openAssistantChat()
```

## Test Results

- **Automated**: 70/70 passed
- **Manual validation**: 58/58 passed
- **Categories**: formatters, model init, nudge surfacing, context compression,
  update churn prevention, presence engine integration, nudge engine integration,
  edge cases, data flow contracts, QML file existence
