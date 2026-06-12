"""tests/test_anion_cloud_guard.py — Tier 1, Step 2: cloud-call guard."""

from __future__ import annotations

import pytest
from anion_cloud_guard import CloudGuard, is_local_provider
from anion_metrics import MetricsRegistry
from anion_perf import PerfTracer


@pytest.fixture
def reg() -> MetricsRegistry:
    return MetricsRegistry(tracer=PerfTracer())


def _guard(reg, env=None, settings=None) -> CloudGuard:
    return CloudGuard(env=env or {}, settings=settings or {}, registry=reg)


def test_local_is_always_allowed(reg):
    g = _guard(reg)
    assert is_local_provider("local_ollama")
    assert g.cloud_allowed("local_ollama") is True
    assert g.check(provider="local_ollama").allowed is True


def test_cloud_off_by_default(reg):
    g = _guard(reg)
    assert g.cloud_enabled() is False
    assert g.cloud_allowed("ollama_cloud") is False
    d = g.check(provider="ollama_cloud", model="gemma4:31b-cloud", intent="conversation")
    assert d.allowed is False
    assert "local-only" in d.reason


def test_env_opt_in_enables_ollama_cloud(reg):
    g = _guard(reg, env={"ANION_CLOUD_ENABLED": "1"})
    assert g.cloud_allowed("ollama_cloud") is True
    assert g.check(provider="ollama_cloud").allowed is True


def test_settings_opt_in(reg):
    g = _guard(reg, settings={"cloud_enabled": True})
    assert g.cloud_allowed("ollama_cloud") is True


def test_external_cloud_requires_user_key(reg):
    # Opted in, but no key -> still refused. Keys are never bundled.
    g = _guard(reg, env={"ANION_CLOUD_ENABLED": "1"})
    assert g.cloud_allowed("external_cloud") is False
    d = g.check(provider="external_cloud", model="gpt-4o")
    assert d.allowed is False
    assert "key" in d.reason.lower()

    # With a user-supplied key (env), allowed.
    g2 = _guard(reg, env={"ANION_CLOUD_ENABLED": "1", "OPENAI_API_KEY": "sk-user"})
    assert g2.cloud_allowed("external_cloud") is True


def test_refusal_recorded_as_would_have_happened(reg):
    g = _guard(reg)
    g.check(provider="ollama_cloud", model="m", intent="conversation")
    counters = reg.snapshot()["counters"]
    assert "anion_cloud_calls_refused_total" in counters
    assert counters["anion_cloud_calls_refused_total"][0]["value"] == 1.0


def test_allowed_recorded(reg):
    g = _guard(reg, env={"ANION_CLOUD_ENABLED": "1"})
    g.check(provider="ollama_cloud", model="m")
    assert "anion_cloud_calls_allowed_total" in reg.snapshot()["counters"]


def test_record_completion_emits_latency_and_tokens(reg):
    g = _guard(reg)
    g.record_completion(route="local", model="llama3.2:3b", latency_ms=42.0, tokens=128)
    snap = reg.snapshot()
    assert snap["histograms"]["anion_model_latency_ms"][0]["count"] == 1
    assert snap["counters"]["anion_model_tokens_total"][0]["value"] == 128.0


def test_publish_state_gauge(reg):
    _guard(reg, env={"ANION_CLOUD_ENABLED": "1"}).publish_state()
    assert "anion_cloud_enabled 1" in reg.render_prometheus()


# ── Router integration ──────────────────────────────────────────────


def test_router_cloud_off_by_default_records_refusal(reg, monkeypatch):
    import anion_cloud_guard as cg
    monkeypatch.setattr(cg, "_global_guard", CloudGuard(env={}, registry=reg))
    from assistant.model_router import ModelRouter, ProviderClass

    router = ModelRouter()  # no explicit cloud_enabled -> guard decides -> off
    assert router.cloud_enabled is False
    route = router.route("conversation")
    assert route.provider == ProviderClass.LOCAL_OLLAMA
    assert "anion_cloud_calls_refused_total" in reg.snapshot()["counters"]


def test_router_explicit_cloud_enabled_still_works(reg, monkeypatch):
    import anion_cloud_guard as cg
    monkeypatch.setattr(cg, "_global_guard", CloudGuard(env={}, registry=reg))
    from assistant.model_router import ModelRouter, ProviderClass

    router = ModelRouter(cloud_enabled=True)
    route = router.route("conversation")
    assert route.provider == ProviderClass.OLLAMA_CLOUD
    assert "anion_cloud_calls_allowed_total" in reg.snapshot()["counters"]
