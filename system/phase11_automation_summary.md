# Phase 11 — Automation UX Layer Summary

## Overview

Phase 11 transforms automation from implicit system behavior into an explicit, user-controlled product feature. Users can now create, inspect, toggle, and delete automation rules and routines through a dedicated UI surface, with full observability, safety enforcement, and rollback support.

## Architecture

```
User → Automation Panel UI → D-Bus (org.anion.v1.Automation) → AutomationEngine
                                                                     │
                                                  ┌──────────────────┼──────────────────┐
                                                  │                  │                  │
                                             Validation        Trigger Eval      Execution Pipeline
                                          (tool allowlist,    (coordinator     (→ ExecutionEngine
                                           conflict check,     tick loop)        → ConfidenceRouter
                                           recursion guard)                      → RollbackManager
                                                                                 → Safety Layer)
```

## Automation Model

Each automation entity contains:
- **automation_id**: Stable UUID
- **type**: `"rule"` (event-triggered) or `"routine"` (manual)
- **trigger**: Event condition (`workspace_opened`, `file_accessed`, `focus_state_change`, `idle_state`, `explicit_event`, `manual`)
- **actions**: List of tool executions from the existing ExecutionEngine tool registry
- **priority**: `critical` | `high` | `medium` | `low`
- **enabled**: Boolean toggle
- **confidence_score**: Computed from action tool confidence
- **cooldown_window**: Minimum seconds between executions

## Safety Constraints

1. **Tool Allowlist**: Only existing `ExecutionEngine._run_tool()` tools permitted
2. **Dangerous Action Rejection**: Actions classified as "dangerous" are rejected at creation time
3. **Conflict Detection**: Rules with identical trigger + first action are rejected
4. **Recursive Trigger Prevention**: Rules whose events could re-trigger themselves are blocked
5. **All execution flows through existing safety pipeline**: ConfidenceRouter, classify_action_risk, RollbackManager
6. **Behavior Integration**: Low/medium priority automations suppressed during "focused" state

## Loop Prevention

- Per-automation cooldown tracking (default 60s)
- Execution guard: skip if automation already executing
- Cascade depth limit: max 1 (no chaining)
- Trigger rate limiting: max 10 per minute

## Performance Bounds

- Max 50 active automations
- Max 10 triggers per minute
- Execution timeout from existing engine (30s)
- Background trigger evaluation (off main thread via coordinator)

## Files

| File | Purpose |
|------|---------|
| `anion_automation.py` | Core engine: model, CRUD, validation, execution, loop prevention |
| `anion_automation_dbus.py` | D-Bus service: `org.anion.v1.Automation` |
| `anion_ct.py` | Schema: `automations` table added |
| `anion_coordinator.py` | Integration: trigger evaluation in tick loop |
| `anion_ui_qt/backend.py` | UI: AutomationModel + backend CRUD/execute/rollback slots |
| `test_phase11.py` | Test suite: 51 tests across 12 categories |

## Known Limitations (v1)

1. No conditional logic within actions (no if/else branching)
2. No action chaining (cascade depth = 1)
3. Routines are manual-only (no scheduled execution)
4. No automation import/export
5. No automation versioning or history beyond last execution
