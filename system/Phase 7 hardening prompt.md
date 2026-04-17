We are completing Phase 7.1 of Anion:
- Focus Detection Engine
- Interruption Control System
- Behavior Policy integration with UI suggestions

DO NOT redesign architecture.
DO NOT introduce external tracking systems.
DO NOT modify Phase 1–6 logic except for safe integration.

This task is strictly about:
- detecting user focus state correctly
- controlling when the system surfaces information
- preventing interruption during deep work
- deterministic and bounded behavior

---

PART 1 — Focus Detection Engine

1. Input Signals

Use only local signals:
- typing cadence (frequency + burst duration)
- window/app switching rate
- idle time
- command execution bursts
- file access patterns

2. Focus States

Classify into:
- focused
- active
- idle
- interruptible

3. Deterministic Classification

- Same input pattern → same state
- No randomness allowed

4. Threshold Definition

Define fixed thresholds:
- typing burst duration threshold
- switch frequency threshold
- idle timeout

5. Transition Stability

- Prevent rapid oscillation between states
- Enforce minimum duration before state change
- Use hysteresis (e.g., require sustained signal)

6. Observability

Emit:
- behavior.focus_changed
Include:
- previous_state
- new_state
- trigger_source

---

PART 2 — Interruption Control System

1. Priority Levels

Define strict levels:
- critical (failures, safety alerts)
- high (execution confirmations)
- medium (contextual suggestions)
- low (passive suggestions)

2. Focus → Behavior Mapping

- focused:
  - show only critical
  - suppress all others

- active:
  - allow high + medium

- interruptible:
  - allow medium + low (filtered)

- idle:
  - allow all

3. Suppression Behavior

- Suppressed items must:
  - not be discarded
  - be queued

4. Release Strategy

- On state change:
  - release queued items gradually
  - prevent sudden bursts

5. Duplicate Protection

- Ensure suppressed + released items:
  - do not appear twice

6. Observability

Emit:
- behavior.interruption_suppressed
- behavior.interruption_released

Include:
- item_id
- priority
- delay_duration

---

PART 3 — UI Integration

1. Suggestion Layer Control

- Suggestions must respect:
  - focus state
  - priority rules

2. Quiet Mode Behavior

- When:
  - active execution OR failure present
→ dim or suppress suggestions

3. Visibility Rules

- Critical items must always be visible
- Lower-priority items must never override:
  - active execution
  - failures

4. State Indicator (Optional)

- UI may expose current focus state
- Must not distract user

---

PART 4 — Performance Safeguards

1. Background Processing

- Focus detection must:
  - run off main thread

2. Event Processing Limit

- Cap number of signals processed per cycle

3. No UI Blocking

- UI must remain responsive during behavior updates

---

PART 5 — Consistency Guarantees

1. Determinism

- Same behavior inputs → same focus state

2. Idempotency

- Reprocessing events must not:
  - duplicate suppression queues
  - create inconsistent state

3. Stability

- System must not:
  - flicker between focus states
  - produce contradictory behavior

---

PART 6 — Testing Requirements

Add tests for:

- focus state classification correctness
- state transition stability
- interruption suppression rules
- release queue behavior
- duplicate prevention
- priority enforcement

Manual verification:

- simulate rapid typing → verify "focused"
- idle → verify suggestion release
- switch apps rapidly → verify transitions
- trigger failure → ensure visibility override

---

PART 7 — Documentation

Provide:

1. Focus Detection Rules
- thresholds and logic

2. Interruption Matrix
- state → allowed priorities

3. Known Limitations (v1)

---

OUTPUT FORMAT

1. Summary of focus + interruption system
2. Modules/components added
3. Events added
4. Behavior rules
5. Performance characteristics
6. Edge cases handled
7. Remaining risks

---

This phase must result in:

- system knowing when the user is focused
- no unnecessary interruptions during deep work
- suggestions appearing at appropriate times
- deterministic and stable behavior