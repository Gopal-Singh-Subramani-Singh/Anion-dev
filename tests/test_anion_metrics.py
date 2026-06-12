"""tests/test_anion_metrics.py — Tier 1, Step 1: metrics export."""

from __future__ import annotations

import pytest
from anion_metrics import MetricsRegistry
from anion_perf import PerfTracer


@pytest.fixture
def reg() -> MetricsRegistry:
    # Isolated tracer so other tests' perf traces don't bleed in.
    return MetricsRegistry(tracer=PerfTracer())


def test_counter_accumulates_per_label_set(reg):
    reg.inc("anion_tool_calls_total", tool="open_url", outcome="ok")
    reg.inc("anion_tool_calls_total", tool="open_url", outcome="ok")
    reg.inc("anion_tool_calls_total", tool="open_url", outcome="error")
    snap = reg.snapshot()["counters"]["anion_tool_calls_total"]
    by_outcome = {tuple(sorted(e["labels"].items())): e["value"] for e in snap}
    assert by_outcome[(("outcome", "ok"), ("tool", "open_url"))] == 2.0
    assert by_outcome[(("outcome", "error"), ("tool", "open_url"))] == 1.0


def test_gauge_overwrites(reg):
    reg.set_gauge("anion_peers_paired", 1)
    reg.set_gauge("anion_peers_paired", 3)
    snap = reg.snapshot()["gauges"]["anion_peers_paired"]
    assert snap[0]["value"] == 3.0


def test_histogram_reuses_perftracer(reg):
    for v in (10.0, 20.0, 30.0, 40.0, 100.0):
        reg.observe("anion_model_latency_ms", v, model="llama3.2:3b")
    hist = reg.snapshot()["histograms"]["anion_model_latency_ms"][0]
    assert hist["count"] == 5
    assert hist["p50"] == 30.0
    assert hist["max"] == 100.0


def test_prometheus_render_shapes(reg):
    reg.describe("anion_tool_calls_total", "Tool invocations")
    reg.inc("anion_tool_calls_total", tool="open_url", outcome="ok")
    reg.set_gauge("anion_cloud_enabled", 0)
    reg.observe("anion_model_latency_ms", 50.0, model="m")
    text = reg.render_prometheus()
    assert "# HELP anion_tool_calls_total Tool invocations" in text
    assert "# TYPE anion_tool_calls_total counter" in text
    assert 'anion_tool_calls_total{outcome="ok",tool="open_url"} 1.0' in text
    assert "anion_cloud_enabled 0" in text
    assert "# TYPE anion_model_latency_ms summary" in text
    assert 'anion_model_latency_ms{model="m",quantile="0.5"}' in text
    assert 'anion_model_latency_ms_count{model="m"} 1' in text


def test_label_escaping(reg):
    reg.inc("anion_x_total", path='a"b\\c')
    text = reg.render_prometheus()
    assert 'path="a\\"b\\\\c"' in text


def test_preexisting_perf_traces_exported():
    tracer = PerfTracer()
    tracer.record("exec.step_execution", 12.0)
    reg = MetricsRegistry(tracer=tracer)
    text = reg.render_prometheus()
    assert 'anion_perf_latency_ms{trace="exec.step_execution",quantile="0.5"}' in text


def test_recording_never_raises(reg):
    # Non-numeric gauge value should be swallowed, not crash the caller.
    reg.set_gauge("g", object())  # type: ignore[arg-type]
    reg.inc("c", value=float("nan"))
    reg.render_prometheus()  # must not raise
