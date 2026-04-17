# Phase 8: Rust Migration Roadmap

## Executive Summary

This document outlines a concrete, phased plan for migrating Anion's critical hot paths from Python to Rust. The goal is **not** to rewrite Anion — it is to surgically optimize the specific paths where Python's performance ceiling becomes a bottleneck. All Rust modules will be wrapped as Python extensions via PyO3, maintaining the existing Python control plane.

---

## Priority Modules (by Measured Latency Impact)

### Priority 1: Event Logger / SQLite Engine (`anion_ct.py`)

**Why first**: The EventLogger is the single most-called module in the system. Every daemon tick, every workspace detection, every suggestion, every execution step, and every context capture routes through `log_event()` and its associated SQLite writes. Under sustained load (>100 events/sec), the GIL + Python-level lock contention becomes the primary bottleneck.

**Rust scope**:
- SQLite connection pool with lock-free reads
- Event serialization (JSON encoding in Rust is ~10x faster)
- Batch insert optimization
- In-memory write buffer with async flush

**Interface boundary**:
```python
# Python-facing API (unchanged)
class RustEventLogger:
    def log_event(self, source: str, event: str, metadata: dict) -> None: ...
    def fetch_recent_events(self, n: int, types: list) -> list: ...
```

**Risk**: Medium — SQLite is already battle-tested, but Rust's `rusqlite` may have schema migration quirks.  
**Effort**: ~3 weeks (FFI setup + core + migration tests)

---

### Priority 2: Execution Engine (`anion_exec.py`)

**Why second**: The execution engine has the highest variance in latency. Step execution involves subprocess management, timeout handling, and concurrent semaphore coordination — all areas where Python's overhead is measurable.

**Rust scope**:
- Process spawning and management (Rust's `Command` API)
- Timeout enforcement (async timers)
- Command sanitization (regex in Rust is ~20x faster)
- Safety validation (path checking, blocklist matching)

**Interface boundary**:
```python
class RustExecutionEngine:
    def execute_step(self, tool: str, args: dict, timeout_sec: int) -> ExecutionResult: ...
    def validate_path(self, path: str) -> bool: ...
    def classify_risk(self, tool: str, args: dict) -> str: ...
```

**Risk**: Low — execution is stateless and well-isolated.  
**Effort**: ~2 weeks

---

### Priority 3: Semantic Query Engine (`anion_semantic.py`)

**Why third**: Semantic queries involve vector math (cosine similarity), graph traversal, and metadata indexing. These are CPU-bound operations that benefit enormously from Rust's zero-cost abstractions.

**Rust scope**:
- Cosine similarity computation (SIMD-accelerated)
- Graph edge traversal and weight computation
- Metadata indexing and filtered search

**Interface boundary**:
```python
class RustSemanticEngine:
    def query_similar(self, embedding: list, top_k: int) -> list: ...
    def get_relationships(self, file_id: str, depth: int) -> list: ...
```

**Risk**: Medium — embeddings must match between Python and Rust pipelines exactly.  
**Effort**: ~3 weeks

---

### Priority 4: Performance Tracer (`anion_perf.py`)

**Why later**: The perf tracer itself should have near-zero overhead. Rust can achieve this with lock-free ring buffers and atomic counters.

**Rust scope**:
- Lock-free ring buffer for latency samples
- Histogram computation (no GIL during stats)
- Atomic counters for call tracking

**Effort**: ~1 week

---

## Technical Approach

### FFI Strategy: PyO3

All Rust modules will use [PyO3](https://pyo3.rs/) to expose Python-compatible interfaces:

```toml
# Cargo.toml
[lib]
name = "anion_core"
crate-type = ["cdylib"]

[dependencies]
pyo3 = { version = "0.22", features = ["extension-module"] }
rusqlite = "0.32"
serde_json = "1"
rayon = "1.10"
```

### Build Integration

```bash
# Build in the venv
cd anion/rust_core
maturin develop --release
```

The resulting `.so` will be importable as `import anion_core` from the existing Python venv.

### Migration Pattern

Each module follows the same pattern:

1. **Create Rust implementation** behind the same Python API
2. **Feature-flag import**: try Rust, fallback to Python
3. **Verify parity** via existing test suite (all tests must pass with both impls)
4. **Benchmark** both implementations under load
5. **Graduate** to Rust-primary when benchmarks confirm improvement

```python
# Standard migration pattern
try:
    from anion_core import RustEventLogger as EventLogger
    _USING_RUST = True
except ImportError:
    from anion_ct import EventLogger
    _USING_RUST = False
```

---

## Dependency Map

```
Priority 1 (EventLogger) ─── no dependencies
Priority 2 (ExecEngine) ──── depends on Priority 1 (for event logging)
Priority 3 (SemanticEngine) ─ depends on Priority 1 (for SQLite)
Priority 4 (PerfTracer) ──── no dependencies (can parallelize with 1)
```

---

## Risk Assessment

| Module | Risk | Mitigation |
|--------|------|------------|
| EventLogger | Schema migration compatibility | Side-by-side testing with existing SQLite DB |
| ExecEngine | Platform-specific process APIs | Extensive subprocess testing on Linux |
| SemanticEngine | Numerical precision drift | Epsilon-based equality testing for embeddings |
| PerfTracer | Lock-free correctness | MIRI testing + stress tests under ThreadSanitizer |

---

## Timeline

| Phase | Duration | Deliverable |
|-------|----------|-------------|
| Setup | Week 1 | PyO3 project scaffolding, CI integration, build pipeline |
| Priority 1 | Weeks 2-4 | Rust EventLogger with full test parity |
| Priority 2 | Weeks 5-6 | Rust ExecutionEngine with safety layer |
| Priority 3 | Weeks 7-9 | Rust SemanticEngine with vector ops |
| Priority 4 | Week 10 | Rust PerfTracer with lock-free buffers |
| Integration | Week 11 | Full system benchmark, regression testing |

**Total**: ~11 weeks from kickoff to production-ready Rust core.

---

## Non-Goals

- **NOT** rewriting the coordinator, behavior engine, or UI layer in Rust
- **NOT** changing the D-Bus interface or SQLite schema
- **NOT** introducing Rust-based async runtimes (tokio) into the Python event loop
- **NOT** replacing psutil or any OS-level Python utilities
