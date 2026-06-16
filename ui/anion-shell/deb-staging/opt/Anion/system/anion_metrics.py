#!/usr/bin/env python3
"""
anion_metrics.py — Tier 1, Step 1: unified metrics export ($0 / stdlib only).

The observability leg of the control plane. Anion already has
``anion_perf.PerfTracer`` (ring-buffer latency histograms with p50/p95/p99
and bottleneck detection). What was missing was:

  * counters / gauges (cloud calls refused, tokens spent, peers paired …),
  * a single export surface for all of it.

This module adds both, reusing PerfTracer for histograms rather than
re-implementing percentile math. It exports in two formats:

  * Prometheus text exposition  -> GET /metrics      (scrape with curl/prom)
  * JSON snapshot               -> GET /api/metrics  (for the UI)

No SaaS, no network egress: everything stays local. Thread-safe, fail-safe
(recording must never crash the caller).

Naming: per-tool / per-model / per-peer SLIs are expressed with Prometheus
labels, e.g.::

    metrics.inc("anion_tool_calls_total", tool="open_url", outcome="ok")
    metrics.observe("anion_model_latency_ms", 812.0, model="llama3.2:3b")
    metrics.set_gauge("anion_peers_paired", 2)
"""

from __future__ import annotations

import os
import sys
import threading
from collections import defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from anion_perf import PerfTracer, get_tracer  # noqa: E402

_LabelTuple = tuple[tuple[str, str], ...]


def _labels_tuple(labels: dict[str, str]) -> _LabelTuple:
    """Canonical, sorted, stringified label tuple — used as a dict key."""
    return tuple(sorted((str(k), str(v)) for k, v in labels.items()))


def _esc(value: str) -> str:
    """Escape a Prometheus label value."""
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def _fmt_labels(labels: _LabelTuple, extra: tuple[str, str] | None = None) -> str:
    pairs = list(labels)
    if extra is not None:
        pairs = pairs + [extra]
    if not pairs:
        return ""
    return "{" + ",".join(f'{k}="{_esc(v)}"' for k, v in pairs) + "}"


class MetricsRegistry:
    """Process-local registry of counters, gauges and (PerfTracer) histograms."""

    def __init__(self, tracer: PerfTracer | None = None) -> None:
        self._lock = threading.RLock()
        self._counters: dict[str, dict[_LabelTuple, float]] = defaultdict(dict)
        self._gauges: dict[str, dict[_LabelTuple, float]] = defaultdict(dict)
        self._hist_labels: dict[str, set] = defaultdict(set)
        self._help: dict[str, str] = {}
        self._tracer = tracer or get_tracer()

    # ── Mutators (fail-safe) ───────────────────────────────────────────

    def describe(self, name: str, help_text: str) -> None:
        with self._lock:
            self._help[name] = help_text

    def inc(self, name: str, value: float = 1.0, **labels: str) -> None:
        try:
            lt = _labels_tuple(labels)
            with self._lock:
                self._counters[name][lt] = self._counters[name].get(lt, 0.0) + value
        except Exception:
            pass

    def set_gauge(self, name: str, value: float, **labels: str) -> None:
        try:
            lt = _labels_tuple(labels)
            with self._lock:
                self._gauges[name][lt] = float(value)
        except Exception:
            pass

    def observe(self, name: str, value_ms: float, **labels: str) -> None:
        """Record a latency/size sample into a PerfTracer-backed histogram."""
        try:
            lt = _labels_tuple(labels)
            with self._lock:
                self._hist_labels[name].add(lt)
            self._tracer.record(self._trace_key(name, lt), float(value_ms))
        except Exception:
            pass

    @staticmethod
    def _trace_key(name: str, lt: _LabelTuple) -> str:
        if not lt:
            return name
        return name + "#" + ",".join(f"{k}={v}" for k, v in lt)

    # ── Export ─────────────────────────────────────────────────────────

    def snapshot(self) -> dict:
        """JSON-friendly view of every series."""
        with self._lock:
            counters = {
                name: [{"labels": dict(lt), "value": v} for lt, v in series.items()]
                for name, series in self._counters.items()
            }
            gauges = {
                name: [{"labels": dict(lt), "value": v} for lt, v in series.items()]
                for name, series in self._gauges.items()
            }
            hist_keys = {
                name: [self._trace_key(name, lt) for lt in lts]
                for name, lts in self._hist_labels.items()
            }
        histograms = {
            name: [self._tracer.get_histogram(k) for k in keys]
            for name, keys in hist_keys.items()
        }
        return {"counters": counters, "gauges": gauges, "histograms": histograms}

    def render_prometheus(self) -> str:
        """Render the Prometheus text exposition format (v0.0.4)."""
        with self._lock:
            counters = {n: dict(s) for n, s in self._counters.items()}
            gauges = {n: dict(s) for n, s in self._gauges.items()}
            hist_labels = {n: set(s) for n, s in self._hist_labels.items()}
            help_texts = dict(self._help)

        lines: list[str] = []

        def _emit_help(name: str, mtype: str) -> None:
            if name in help_texts:
                lines.append(f"# HELP {name} {help_texts[name]}")
            lines.append(f"# TYPE {name} {mtype}")

        for name in sorted(counters):
            _emit_help(name, "counter")
            for lt, val in counters[name].items():
                lines.append(f"{name}{_fmt_labels(lt)} {val}")

        for name in sorted(gauges):
            _emit_help(name, "gauge")
            for lt, val in gauges[name].items():
                lines.append(f"{name}{_fmt_labels(lt)} {val}")

        registered: set = set()
        for name in sorted(hist_labels):
            _emit_help(name, "summary")
            for lt in hist_labels[name]:
                tkey = self._trace_key(name, lt)
                registered.add(tkey)
                h = self._tracer.get_histogram(tkey)
                for q, key in (("0.5", "p50"), ("0.95", "p95"), ("0.99", "p99")):
                    lines.append(f"{name}{_fmt_labels(lt, ('quantile', q))} {h[key]}")
                lines.append(f"{name}_count{_fmt_labels(lt)} {h['count']}")
                lines.append(f"{name}_sum{_fmt_labels(lt)} {round(h['avg'] * h['count'], 3)}")

        # Surface every pre-existing PerfTracer trace (exec.*, coordinator.* …)
        # under a generic metric, using the trace name as a label value so we
        # don't have to sanitise arbitrary dotted names into metric names.
        leftover = {
            tname: h
            for tname, h in self._tracer.get_all_histograms().items()
            if tname not in registered and h["count"] > 0
        }
        if leftover:
            lines.append("# TYPE anion_perf_latency_ms summary")
            for tname in sorted(leftover):
                h = leftover[tname]
                lt = (("trace", tname),)
                for q, key in (("0.5", "p50"), ("0.95", "p95"), ("0.99", "p99")):
                    lines.append(f"anion_perf_latency_ms{_fmt_labels(lt, ('quantile', q))} {h[key]}")
                lines.append(f"anion_perf_latency_ms_count{_fmt_labels(lt)} {h['count']}")

        return "\n".join(lines) + "\n"


# ── Global singleton ───────────────────────────────────────────────────

_global_registry: MetricsRegistry | None = None
_global_lock = threading.Lock()


def get_registry() -> MetricsRegistry:
    global _global_registry
    with _global_lock:
        if _global_registry is None:
            _global_registry = MetricsRegistry()
        return _global_registry


def reset_registry() -> None:
    """For tests."""
    global _global_registry
    with _global_lock:
        _global_registry = None
