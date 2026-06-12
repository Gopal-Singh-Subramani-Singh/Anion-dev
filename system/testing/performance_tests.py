"""
performance_tests.py — Phase TEST latency / resource thresholds.

Implements TESTING.md §27. We pull each headline endpoint under timing
and flag anything above the configured threshold. Results carry the
measured latency in `details["latency_ms"]` so the report can show the
distribution at a glance.

Thresholds (overridable via env vars `ANION_THRESHOLD_<NAME>`):

* UI snapshot         < 500 ms
* Suggestion refresh  < 300 ms
* Semantic search     < 1500 ms
* Brain event stream  < 250 ms
* Assistant route     < 100 ms (route classification, not full reply)
"""

from __future__ import annotations

import os
import resource
import time

from .common import (
    HarnessContext,
    Severity,
    TestResult,
    http_get,
    http_post_json,
)

THRESHOLDS_MS = {
    "ui_snapshot":       float(os.environ.get("ANION_THRESHOLD_UI_SNAPSHOT", 500)),
    "suggestion_refresh":float(os.environ.get("ANION_THRESHOLD_SUGGESTION", 300)),
    "semantic_search":   float(os.environ.get("ANION_THRESHOLD_SEMANTIC", 1500)),
    "brain_stream":      float(os.environ.get("ANION_THRESHOLD_BRAIN", 250)),
    "assistant_route":   float(os.environ.get("ANION_THRESHOLD_ASSIST", 100)),
}


def _measure(ctx: HarnessContext, name: str, *, method: str = "GET",
             path: str, payload: dict | None = None,
             samples: int = 3) -> tuple[float, int]:
    """Take median latency over `samples` calls. Returns (median_ms, status)."""
    latencies: list[float] = []
    last_status = 0
    for _ in range(samples):
        t0 = time.perf_counter()
        if method == "GET":
            status, _, _ = http_get(f"{ctx.bridge_url}{path}", timeout=4.0)
        else:
            status, _, _ = http_post_json(f"{ctx.bridge_url}{path}", payload,
                                          timeout=6.0)
        latencies.append((time.perf_counter() - t0) * 1000.0)
        last_status = status
    latencies.sort()
    median = latencies[len(latencies) // 2]
    return median, last_status


def _result_for_threshold(test_id: str, feature: str, name: str,
                          median_ms: float, status_code: int,
                          *, severity: Severity = Severity.MEDIUM) -> TestResult:
    threshold = THRESHOLDS_MS[name]
    if status_code == 0:
        return TestResult.skipped(
            test_id, feature, f"endpoint unreachable ({name})",
            severity=Severity.LOW,
            details={"latency_ms": median_ms, "threshold_ms": threshold},
            duration_ms=median_ms,
        )
    if status_code >= 500:
        return TestResult.fail(
            test_id, feature, f"{name} endpoint returned {status_code}",
            severity=Severity.HIGH,
            details={"latency_ms": median_ms, "status": status_code,
                     "threshold_ms": threshold},
            duration_ms=median_ms,
        )
    over = median_ms > threshold
    if over:
        return TestResult.degraded(
            test_id, feature,
            f"{name} latency {median_ms:.0f} ms exceeds {threshold:.0f} ms",
            severity=severity,
            details={"latency_ms": median_ms, "threshold_ms": threshold},
            duration_ms=median_ms,
        )
    return TestResult.pass_(
        test_id, feature,
        f"{name} latency {median_ms:.0f} ms (≤ {threshold:.0f} ms)",
        severity=Severity.LOW,
        details={"latency_ms": median_ms, "threshold_ms": threshold},
        duration_ms=median_ms,
    )


# ── Endpoint latency tests ────────────────────────────────────────────────
def test_ui_snapshot_latency(ctx: HarnessContext) -> TestResult:
    median, status = _measure(ctx, "ui_snapshot", path="/api/ui/snapshot")
    return _result_for_threshold(
        "perf.ui_snapshot.latency", "ui_state_aggregator",
        "ui_snapshot", median, status, severity=Severity.HIGH)


def test_suggestion_latency(ctx: HarnessContext) -> TestResult:
    median, status = _measure(ctx, "suggestion_refresh", path="/api/suggestions_v2")
    return _result_for_threshold(
        "perf.suggestion.latency", "suggestions_v2",
        "suggestion_refresh", median, status)


def test_semantic_search_latency(ctx: HarnessContext) -> TestResult:
    median, status = _measure(
        ctx, "semantic_search", method="POST",
        path="/api/semantic/search",
        payload={"query": "phase test perf probe", "limit": 5})
    return _result_for_threshold(
        "perf.semantic_search.latency", "semantic_fs",
        "semantic_search", median, status, severity=Severity.MEDIUM)


def test_brain_stream_latency(ctx: HarnessContext) -> TestResult:
    median, status = _measure(ctx, "brain_stream", path="/api/brain/snapshot")
    return _result_for_threshold(
        "perf.brain_stream.latency", "brain_health",
        "brain_stream", median, status)


def test_assistant_route_latency(ctx: HarnessContext) -> TestResult:
    """
    Route classification only (no full reply). We use the model_info
    endpoint as a proxy because it triggers ModelRouter without invoking
    a model.
    """
    median, status = _measure(
        ctx, "assistant_route",
        method="POST", path="/api/companion/model_info",
        payload={"task": "chat", "context_kind": "general"})
    return _result_for_threshold(
        "perf.assistant_route.latency", "model_router",
        "assistant_route", median, status, severity=Severity.HIGH)


# ── Resource usage ────────────────────────────────────────────────────────
def test_idle_memory(ctx: HarnessContext) -> TestResult:
    """Snapshot of harness process RSS — useful to track soak runs."""
    rss_kb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return TestResult.pass_(
        "perf.idle_memory", "metrics",
        f"harness RSS = {rss_kb} KB",
        severity=Severity.LOW,
        details={"rss_kb": rss_kb},
    )


# ── Public suite ──────────────────────────────────────────────────────────
def run_performance_suite(ctx: HarnessContext) -> list[TestResult]:
    out: list[TestResult] = []
    out.append(test_ui_snapshot_latency(ctx))
    out.append(test_suggestion_latency(ctx))
    out.append(test_semantic_search_latency(ctx))
    out.append(test_brain_stream_latency(ctx))
    out.append(test_assistant_route_latency(ctx))
    out.append(test_idle_memory(ctx))
    return out


__all__ = [
    "THRESHOLDS_MS",
    "test_ui_snapshot_latency",
    "test_suggestion_latency",
    "test_semantic_search_latency",
    "test_brain_stream_latency",
    "test_assistant_route_latency",
    "test_idle_memory",
    "run_performance_suite",
]
