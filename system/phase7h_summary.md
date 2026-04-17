# Phase 7 Hardening: Behavior System Summary

## Overview

Phase 7 Hardening introduces a deterministic, local-only behavior control system that:
- Infers user focus state from activity signals
- Controls when to interrupt the user with suggestions
- Models user behavioral patterns for personalization
- Adapts system behavior based on learned patterns

All components are fully deterministic (same input → same output), privacy-preserving (no external telemetry), and fail-safe (errors never crash the system).

---

## Components

### 1. Focus Detection Engine (`FocusDetector`)

Classifies user state using local signals.

**Focus States:**

| State | Description | Entry conditions |
|-------|-------------|-----------------|
| `focused` | Deep work mode | ≥8 typing events/min OR ≥3 command bursts, with ≤1 window switch/min. Requires 15s sustained signals |
| `active` | Normal usage | ≥2 typing events/min with ≤6 switches, or any command activity |
| `idle` | No input | ≥180 seconds since last user event |
| `interruptible` | Between tasks | 30–180 second idle gap with no typing |

**Hysteresis:**
- Minimum 10 seconds before any state transition
- Entering `focused` requires 15 seconds of sustained qualifying signals
- Prevents UI oscillation during transitional activity

### 2. Interruption Control (`InterruptionController`)

Deterministic policy matrix controlling suggestion delivery.

**Policy Matrix:**

| Focus State | Critical (4) | High (3) | Medium (2) | Low (1) |
|-------------|:---:|:---:|:---:|:---:|
| `focused` | ✅ | ❌ | ❌ | ❌ |
| `active` | ✅ | ✅ | ✅ | ❌ |
| `idle` | ✅ | ✅ | ✅ | ✅ |
| `interruptible` | ✅ | ✅ | ✅ | ❌ |

**Guarantees:**
- Suppressed items are queued, never lost
- Queue bounded at 50 items (FIFO eviction)
- Release: max 3 items per cycle, priority-ordered
- Stale items (>30 min) are discarded

### 3. User Modeling (`UserModelEngine`)

Tracks patterns in `user_patterns` SQLite table.

**Pattern types:**
- `active_hours` — hourly activity distribution
- `app_preference` — frequently used applications
- `file_group` — co-accessed file sets
- `workflow` — repeated action sequences
- `confirmation_rate` — suggestion acceptance/dismissal rates

**Confidence formula:** `min(1.0, log2(frequency + 1) / 5.0)`
- Frequency 1 → confidence 0.20
- Frequency 3 → confidence 0.40
- Frequency 7 → confidence 0.60
- Frequency 15 → confidence 0.80
- Frequency 31+ → confidence 1.00

**Decay:** `0.95` factor applied daily. Patterns below 0.05 confidence are deleted.

### 4. Procedural Adaptation (`ProceduralAdapter`)

Applies learned patterns to improve system behavior.

**Safety thresholds:**
- Minimum frequency: 3
- Minimum confidence: 0.3
- Max score boost: 0.15
- Max confidence adjustment: ±0.05

**Destructive actions** (`execution_failure`, `data_loss_warning`, `suggest_cleanup`, etc.) are **never** influenced by patterns.

### 5. Integration

- `BehaviorEngine` wraps all subsystems with a single `tick()` method
- `CoordinatorEngine.tick()` runs behavior filtering after suggestion generation
- New D-Bus method `GetBehaviorState` exposes focus state to UI
- **Fail-safe**: if behavior engine fails, all suggestions pass through unfiltered

---

## Database Schema

```sql
-- user_patterns table (Phase 7 Hardening)
CREATE TABLE user_patterns (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    pattern_type TEXT NOT NULL,
    pattern_key TEXT NOT NULL,
    value_json TEXT NOT NULL DEFAULT '{}',
    frequency INTEGER NOT NULL DEFAULT 1,
    confidence REAL NOT NULL DEFAULT 0.1,
    first_seen TEXT NOT NULL,
    last_seen TEXT NOT NULL,
    decay_factor REAL NOT NULL DEFAULT 0.95,
    UNIQUE(pattern_type, pattern_key)
);
```

**Indexes:** `pattern_type`, `confidence`, `last_seen`

---

## Events Emitted

| Event | Payload |
|-------|---------|
| `behavior.focus_changed` | `{previous_state, new_state, triggering_signal, ts, signals}` |
| `behavior.interruption_suppressed` | `{suggestion_id, priority, focus_state, reason}` |
| `behavior.interruption_released` | `{released_count, trigger, suggestion_types}` |
| `behavior.pattern_learned` | `{pattern_type, pattern_key, confidence}` |
| `behavior.pattern_updated` | `{pattern_type, pattern_key, old_confidence, new_confidence}` |

---

## Files Modified/Created

| File | Change |
|------|--------|
| `anion_behavior.py` | **NEW** — Complete behavior engine module |
| `anion_ct.py` | Added `user_patterns` table schema |
| `anion_coordinator.py` | Integrated behavior engine with fail-safe pattern |
| `test_phase7_hardening.py` | **NEW** — 58 tests, 138 assertions |

---

## Test Results

```
Phase 7 Hardening:    138 passed, 0 failed
Phase 7 (existing):   111 passed, 1 failed (pre-existing, unrelated)
Phase 6 Hardening:     86 passed, 0 failed
```

---

## Known Limitations (v1)

1. **Signal sampling** relies on event timestamps in the database. Very high event rates might slow sampling, but this is bounded by `MAX_EVENTS_PER_CYCLE = 200`.
2. **Pattern types are fixed** — adding new pattern types requires a code change.
3. **Decay is manual** — `apply_decay()` must be called explicitly (e.g., by a daily timer). Not currently wired to an automatic schedule.
4. **File group detection** requires explicit learning calls — the engine doesn't automatically detect co-accessed files from events yet (v2 candidate).
