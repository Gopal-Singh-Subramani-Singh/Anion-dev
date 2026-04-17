# Phase 8 Hardening: System Maturity & Production Readiness

## Overview

Phase 8 Hardening brings Anion to production maturity with five critical pillars: structured recovery foundations, resource-aware decision-making, component-level failure isolation, performance instrumentation for bottleneck visibility, and a concrete Rust migration roadmap.

All changes build on existing architecture. No redesigns, no regressions, no external dependencies.

---

## Components

### 1. Recovery Foundations (`anion_recovery.py`)

Structured state capture and deterministic reconstruction for four scopes:

| Scope | Captures | Restores |
|-------|----------|----------|
| `workspace` | Active workspaces, entities, scores, pinned state | ✅ Full restoration |
| `plan` | Goals, steps, coordinator state | ✅ Active goals only |
| `context` | Recent events (30min window), context snapshots | 🔒 Read-only audit |
| `action` | Execution results, feedback records | 🔒 Read-only audit |

**Bounded retention**: Max 50 checkpoints per scope, auto-pruned on capture. Age-based cleanup (default 7 days).

**Events emitted**: `recovery.checkpoint_created`, `recovery.restored`, `recovery.cleanup`

---

### 2. Resource Monitor (`anion_resource_monitor.py`)

Local telemetry for load-sensitive behavior with deterministic backpressure.

**Load Classification** (configurable via `~/.anion/policy.json`):

| Level | CPU | Memory | Effect |
|-------|-----|--------|--------|
| `nominal` | < 70% | < 75% | No throttling |
| `elevated` | 70-90% | 75-90% | Defer low-priority tasks |
| `critical` | > 90% | > 90% | Defer all except critical, disable LLM |

**Backpressure decision matrix**:

| Priority \ Load | nominal | elevated | critical |
|----------------|---------|----------|----------|
| CRITICAL (4) | ✅ run | ✅ run | ✅ run |
| HIGH (3) | ✅ run | ✅ run | ❌ defer |
| MEDIUM (2) | ✅ run | ✅ run | ❌ defer |
| LOW (1) | ✅ run | ❌ defer | ❌ defer |

**Coordinator integration**: Under `critical` load, suggestion generation is skipped entirely.

---

### 3. Circuit Breaker & Failure Resilience (`anion_circuit_breaker.py`)

Component-level isolation preventing cascading failures:

- **CircuitBreaker**: State machine (closed → open → half_open → closed)
- **ComponentGuard**: Named wrapper with `safe_call(fn, fallback)` — never crashes the caller
- **SystemHealthRegistry**: Singleton aggregating health across all registered components

**Registered guards**: `dbus_workspace`, `dbus_context`, `dbus_memory`, `llm_suggestions`

**State transitions**:
- `closed → open`: After 5 consecutive failures
- `open → half_open`: After 60 seconds recovery timeout
- `half_open → closed`: Test call succeeds
- `half_open → open`: Test call fails

**D-Bus method**: `GetSystemHealth` returns aggregated health map.

---

### 4. Performance Instrumentation (`anion_perf.py`)

Latency tracking for critical paths with histogram visibility:

**Instrumentation modes**:
1. `@tracer.trace("name")` — Decorator
2. `with tracer.trace_context("name"):` — Context manager
3. `tracer.record("name", latency_ms)` — Manual recording

**Traced paths**:
- `coordinator.tick` — Full tick cycle latency
- `exec.step_execution` — Individual step execution latency

**Histogram output** (per trace): p50, p95, p99, max, min, avg, count

**Bottleneck detection**: Identifies paths with p95 > 500ms threshold (configurable).

**Bounded**: Ring buffer (max 1000 samples per trace, FIFO eviction). Periodic flush to `perf_traces` SQLite table.

**D-Bus method**: `GetPerfReport` returns full performance report.

---

### 5. Rust Migration Plan (`phase8_rust_migration_plan.md`)

Concrete roadmap for future optimization:

| Priority | Module | Why | Effort |
|----------|--------|-----|--------|
| 1 | EventLogger | Most-called module, GIL bottleneck | 3 weeks |
| 2 | ExecutionEngine | Highest latency variance | 2 weeks |
| 3 | SemanticEngine | CPU-bound vector math | 3 weeks |
| 4 | PerfTracer | Lock-free ring buffer opportunity | 1 week |

**Strategy**: PyO3 FFI, feature-flagged import (try Rust, fall back to Python).

---

## Database Schema Additions

```sql
-- recovery_checkpoints (Phase 8 Hardening)
CREATE TABLE IF NOT EXISTS recovery_checkpoints (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  scope TEXT NOT NULL,
  checkpoint_data TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL,
  metadata TEXT NOT NULL DEFAULT '{}',
  size_bytes INTEGER NOT NULL DEFAULT 0
);

-- perf_traces (Phase 8 Hardening)
CREATE TABLE IF NOT EXISTS perf_traces (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  trace_name TEXT NOT NULL,
  latency_ms REAL NOT NULL,
  recorded_at TEXT NOT NULL,
  metadata TEXT NOT NULL DEFAULT '{}'
);
```

---

## Events Emitted

| Event | Payload |
|-------|---------|
| `recovery.checkpoint_created` | `{checkpoint_id, scope, size_bytes, items_captured}` |
| `recovery.restored` | `{checkpoint_id, scope, items_restored}` |
| `recovery.cleanup` | `{deleted_by_age, deleted_by_count, total_deleted}` |
| `resource.level_changed` | `{previous_level, new_level, cpu_percent, memory_percent}` |
| `resource.backpressure_applied` | `{task_priority, load_level, action}` |
| `resilience.circuit_opened` | `{component, failure_count}` |
| `resilience.circuit_closed` | `{component}` |
| `resilience.fallback_used` | `{component, reason, error}` |
| `perf.bottleneck_detected` | `{bottleneck_count, threshold_ms, bottlenecks}` |
| `perf.histogram_flushed` | `{trace_count, ts}` |

---

## Files Modified/Created

| File | Change |
|------|--------|
| `anion_recovery.py` | **NEW** — Recovery foundations engine |
| `anion_resource_monitor.py` | **NEW** — Resource-aware telemetry |
| `anion_circuit_breaker.py` | **NEW** — Circuit breaker, ComponentGuard, SystemHealthRegistry |
| `anion_perf.py` | **NEW** — Performance tracer with histograms |
| `anion_ct.py` | Added `recovery_checkpoints` and `perf_traces` tables |
| `anion_coordinator.py` | Integrated resource monitor, circuit breakers, perf tracer, added D-Bus methods |
| `anion_exec.py` | Added perf tracer instrumentation to step execution |
| `phase8_rust_migration_plan.md` | **NEW** — Rust migration roadmap |
| `test_phase8_hardening.py` | **NEW** — 97 tests |
| `phase8_hardening_summary.md` | **NEW** — This document |

---

## Test Results

```
Phase 8 Hardening:     97 passed, 0 failed
Phase 7 Hardening:    138 passed, 0 failed  (no regression)
Phase 6 Hardening:     86 passed, 0 failed  (no regression)
Phase 8BC:             69 passed, 0 failed  (no regression)
Phase 4 Hardening:     48 passed, 2 failed  (pre-existing, unrelated to Phase 8)
```

---

## Design Principles

1. **Fail-safe everywhere**: All Phase 8 imports are wrapped in try/except. If any module is missing, the system runs without it.
2. **No architectural changes**: All modules are additive. Existing Phase 1-7 behavior is unchanged.
3. **Deterministic**: Resource classification and backpressure decisions produce identical results for identical inputs.
4. **Observable**: Every significant action emits a structured event to the EventLogger.
5. **Bounded**: Ring buffers, checkpoint limits, and retention policies prevent unbounded growth.
