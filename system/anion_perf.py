#!/usr/bin/env python3
"""
Anion Phase 8 Hardening: Performance Instrumentation

Latency tracking for critical paths with histogram visibility:
  - @trace decorator for function instrumentation
  - trace_context() context manager for inline instrumentation
  - Ring-buffer-based in-memory storage (bounded, FIFO eviction)
  - Histogram computation (p50, p95, p99, max, min, avg)
  - Bottleneck detection
  - Periodic flush to perf_traces SQLite table

Design rules:
  - Near-zero overhead when not actively tracing (< 1ms per trace call)
  - Thread-safe
  - Bounded: max 1000 samples per trace name
  - Fail-safe: instrumentation errors never crash the instrumented code
"""

import collections
import datetime as dt
import functools
import json
import math
import os
import sys
import time
import threading
from typing import Any, Callable, Dict, List, Optional

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from anion_ct import EventLogger


def _iso_now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ── Constants ──

MAX_SAMPLES_PER_TRACE = 1000
FLUSH_INTERVAL_SEC = 300  # 5 minutes
BOTTLENECK_THRESHOLD_MS = 500.0  # Default bottleneck threshold


class RingBuffer:
    """Fixed-size ring buffer for latency samples.

    Thread-safe, FIFO eviction when full.
    """

    def __init__(self, max_size: int = MAX_SAMPLES_PER_TRACE):
        self._max_size = max(1, max_size)
        self._buffer: collections.deque = collections.deque(maxlen=self._max_size)
        self._lock = threading.Lock()

    def append(self, value: float):
        """Add a latency sample."""
        with self._lock:
            self._buffer.append(value)

    def get_all(self) -> List[float]:
        """Get all samples (oldest first)."""
        with self._lock:
            return list(self._buffer)

    def __len__(self) -> int:
        with self._lock:
            return len(self._buffer)

    def clear(self):
        """Clear all samples."""
        with self._lock:
            self._buffer.clear()


def _percentile(sorted_data: List[float], p: float) -> float:
    """Compute percentile from sorted data."""
    if not sorted_data:
        return 0.0
    n = len(sorted_data)
    k = (n - 1) * (p / 100.0)
    f = math.floor(k)
    c = math.ceil(k)
    if f == c:
        return sorted_data[int(k)]
    d0 = sorted_data[int(f)] * (c - k)
    d1 = sorted_data[int(c)] * (k - f)
    return d0 + d1


class PerfTracer:
    """Performance instrumentation engine.

    Provides three instrumentation modes:
      1. @trace(name) — decorator
      2. trace_context(name) — context manager
      3. record(name, latency_ms) — manual recording
    """

    def __init__(self, logger: Optional[EventLogger] = None):
        self.logger = logger
        self._traces: Dict[str, RingBuffer] = {}
        self._traces_lock = threading.Lock()
        self._last_flush: float = time.time()
        self._flush_lock = threading.Lock()

    def _get_buffer(self, name: str) -> RingBuffer:
        """Get or create a ring buffer for a trace name."""
        with self._traces_lock:
            if name not in self._traces:
                self._traces[name] = RingBuffer()
            return self._traces[name]

    # ── Recording ──

    def record(self, name: str, latency_ms: float, metadata: Optional[Dict] = None):
        """Record a latency measurement.

        Args:
            name: Trace name (e.g., 'exec.step_execution')
            latency_ms: Latency in milliseconds
            metadata: Optional metadata for the trace point
        """
        try:
            buf = self._get_buffer(name)
            buf.append(latency_ms)

            # Auto-flush check
            self._maybe_flush()
        except Exception:
            pass  # Instrumentation must never crash traced code

    # ── Decorator ──

    def trace(self, name: str):
        """Decorator to instrument a function.

        Usage:
            @tracer.trace("exec.step_execution")
            def _execute_step(self, step, index, plan_id):
                ...
        """
        def decorator(fn: Callable) -> Callable:
            @functools.wraps(fn)
            def wrapper(*args, **kwargs):
                t0 = time.monotonic()
                try:
                    return fn(*args, **kwargs)
                finally:
                    elapsed_ms = (time.monotonic() - t0) * 1000.0
                    self.record(name, elapsed_ms)
            return wrapper
        return decorator

    # ── Context Manager ──

    class _TraceContext:
        """Context manager for inline instrumentation."""

        def __init__(self, tracer: 'PerfTracer', name: str):
            self._tracer = tracer
            self._name = name
            self._t0: float = 0.0

        def __enter__(self):
            self._t0 = time.monotonic()
            return self

        def __exit__(self, exc_type, exc_val, exc_tb):
            elapsed_ms = (time.monotonic() - self._t0) * 1000.0
            self._tracer.record(self._name, elapsed_ms)
            return False  # Don't suppress exceptions

    def trace_context(self, name: str) -> '_TraceContext':
        """Context manager for inline instrumentation.

        Usage:
            with tracer.trace_context("coordinator.tick"):
                do_work()
        """
        return self._TraceContext(self, name)

    # ── Histograms ──

    def get_histogram(self, name: str) -> Dict:
        """Compute histogram for a specific trace name.

        Returns:
            {name, count, p50, p95, p99, max, min, avg}
        """
        buf = self._get_buffer(name)
        samples = buf.get_all()

        if not samples:
            return {
                "name": name,
                "count": 0,
                "p50": 0.0,
                "p95": 0.0,
                "p99": 0.0,
                "max": 0.0,
                "min": 0.0,
                "avg": 0.0,
            }

        sorted_samples = sorted(samples)
        n = len(sorted_samples)

        return {
            "name": name,
            "count": n,
            "p50": round(_percentile(sorted_samples, 50), 3),
            "p95": round(_percentile(sorted_samples, 95), 3),
            "p99": round(_percentile(sorted_samples, 99), 3),
            "max": round(max(sorted_samples), 3),
            "min": round(min(sorted_samples), 3),
            "avg": round(sum(sorted_samples) / n, 3),
        }

    def get_all_histograms(self) -> Dict[str, Dict]:
        """Compute histograms for all traced paths.

        Returns:
            {trace_name: histogram_dict, ...}
        """
        with self._traces_lock:
            names = list(self._traces.keys())
        return {name: self.get_histogram(name) for name in names}

    # ── Bottleneck Detection ──

    def detect_bottlenecks(self, threshold_ms: float = BOTTLENECK_THRESHOLD_MS) -> List[Dict]:
        """Identify traced paths with p95 latency exceeding threshold.

        Args:
            threshold_ms: Threshold in milliseconds

        Returns:
            List of {name, p95, p99, max, count, severity}
        """
        bottlenecks = []
        histograms = self.get_all_histograms()

        for name, hist in histograms.items():
            if hist["count"] == 0:
                continue
            if hist["p95"] >= threshold_ms:
                severity = "high" if hist["p99"] >= threshold_ms * 2 else "medium"
                bottlenecks.append({
                    "name": name,
                    "p95": hist["p95"],
                    "p99": hist["p99"],
                    "max": hist["max"],
                    "count": hist["count"],
                    "severity": severity,
                })

        # Emit event if bottlenecks found
        if bottlenecks and self.logger:
            try:
                self.logger.log_event("system", "perf.bottleneck_detected", {
                    "bottleneck_count": len(bottlenecks),
                    "threshold_ms": threshold_ms,
                    "bottlenecks": [{"name": b["name"], "p95": b["p95"], "severity": b["severity"]}
                                    for b in bottlenecks[:5]],
                })
            except Exception:
                pass

        return bottlenecks

    # ── Flush to DB ──

    def _maybe_flush(self):
        """Check if it's time to flush traces to the database."""
        if not self.logger:
            return

        now = time.time()
        if now - self._last_flush < FLUSH_INTERVAL_SEC:
            return

        if not self._flush_lock.acquire(blocking=False):
            return

        try:
            self._flush_to_db()
            self._last_flush = now
        finally:
            self._flush_lock.release()

    def flush(self):
        """Force flush current histograms to the database."""
        if not self.logger:
            return
        with self._flush_lock:
            self._flush_to_db()
            self._last_flush = time.time()

    def _flush_to_db(self):
        """Write current histogram summaries to perf_traces table."""
        histograms = self.get_all_histograms()
        if not histograms:
            return

        now = _iso_now()
        try:
            with self.logger._lock:
                cur = self.logger._conn.cursor()
                for name, hist in histograms.items():
                    if hist["count"] > 0:
                        cur.execute(
                            """INSERT INTO perf_traces
                               (trace_name, latency_ms, recorded_at, metadata)
                               VALUES (?,?,?,?)""",
                            (name, hist["p95"], now, json.dumps(hist))
                        )
                self.logger._conn.commit()

            if self.logger:
                self.logger.log_event("system", "perf.histogram_flushed", {
                    "trace_count": len(histograms),
                    "ts": now,
                })
        except Exception:
            pass

    # ── Report ──

    def get_perf_report(self) -> Dict:
        """Generate a full performance report.

        Returns:
            {histograms, bottlenecks, trace_count, ts}
        """
        histograms = self.get_all_histograms()
        bottlenecks = self.detect_bottlenecks()

        return {
            "histograms": histograms,
            "bottlenecks": bottlenecks,
            "trace_count": len(histograms),
            "ts": _iso_now(),
        }

    # ── Cleanup ──

    def clear_all(self):
        """Clear all trace data."""
        with self._traces_lock:
            for buf in self._traces.values():
                buf.clear()
            self._traces.clear()

    def clear_trace(self, name: str):
        """Clear a specific trace."""
        with self._traces_lock:
            if name in self._traces:
                self._traces[name].clear()


# ── Global Tracer ──

_global_tracer: Optional[PerfTracer] = None
_global_lock = threading.Lock()


def get_tracer(logger: Optional[EventLogger] = None) -> PerfTracer:
    """Get or create the global PerfTracer instance."""
    global _global_tracer
    with _global_lock:
        if _global_tracer is None:
            _global_tracer = PerfTracer(logger)
        return _global_tracer


def reset_global_tracer():
    """Reset the global tracer (for testing)."""
    global _global_tracer
    with _global_lock:
        _global_tracer = None
