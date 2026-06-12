"""
test_registry.py — Phase TEST central feature → test registry.

Each entry maps a feature_id to:
* test categories required (`unit`, `integration`, `ui`, `e2e`,
  `degraded`),
* whether the feature is required for production readiness,
* a criticality tag inherited from `feature_discovery.KNOWN_FEATURES`.

The registry is consumed by:
* `report_generator.py` to compute the feature-test matrix and to mark
  any UNTESTED critical feature as a packaging blocker, and
* `test_runner.py` to decide which test modules to invoke for a given
  test mode.
"""

from __future__ import annotations

import typing as _t

from .feature_discovery import KNOWN_FEATURES

# Test categories understood by the harness.
TestKind = _t.Literal["unit", "integration", "ui", "e2e", "degraded",
                      "performance", "safety", "chaos", "scenario"]


def _entry(
    feature: str,
    *,
    tests: _t.Sequence[TestKind],
    required: bool = True,
    criticality: str | None = None,
) -> dict[str, _t.Any]:
    return {
        "feature": feature,
        "tests": list(tests),
        "required": required,
        "criticality": criticality
            or KNOWN_FEATURES.get(feature, {}).get("criticality", "medium"),
    }


# ── Registry ──────────────────────────────────────────────────────────────
REGISTRY: list[dict[str, _t.Any]] = [
    # Foundational
    _entry("aniond_daemon",        tests=["unit", "integration", "degraded"]),
    _entry("http_bridge",          tests=["integration", "ui", "degraded"]),
    _entry("ollama_routing",       tests=["integration", "degraded"]),
    _entry("model_hub",            tests=["unit", "integration", "ui"]),
    _entry("model_router",         tests=["unit", "integration", "safety"]),
    _entry("ai_policy",            tests=["unit", "integration", "safety"]),
    _entry("guardrail",            tests=["unit", "integration", "safety"]),
    _entry("cloud_guard",          tests=["unit", "integration", "safety"]),
    _entry("privacy_redactor",     tests=["unit", "integration", "safety"]),

    # Semantic / threads
    _entry("semantic_fs",          tests=["unit", "integration", "ui",
                                          "e2e", "degraded"]),
    _entry("semantic_threads",     tests=["unit", "integration", "ui",
                                          "e2e"]),
    _entry("semantic_fuse",        tests=["integration", "degraded"],
           required=False),

    # Memory / continuity / goals
    _entry("memory_engine",        tests=["unit", "integration", "ui"]),
    _entry("continuity",           tests=["integration", "ui"]),
    _entry("goals",                tests=["integration", "ui"]),
    _entry("decision_context",     tests=["unit", "integration"]),
    _entry("current_work_resolver",tests=["integration", "ui", "e2e"]),
    _entry("pinned_files",         tests=["integration", "ui"]),
    _entry("suggestions",          tests=["integration", "ui"]),
    _entry("suggestions_v2",       tests=["integration", "ui"]),

    # ARIA + voice
    _entry("aria_actions",         tests=["unit", "integration",
                                          "safety", "scenario"]),
    _entry("aria_tools",           tests=["unit", "integration"]),
    _entry("aria_agentic",         tests=["unit", "integration",
                                          "safety"]),
    _entry("aria_voice",           tests=["integration", "degraded"]),
    _entry("aria_scheduler",       tests=["unit", "integration"]),
    _entry("voice_pipeline",       tests=["unit", "integration",
                                          "degraded"]),
    _entry("tts_router",           tests=["unit", "integration",
                                          "degraded"]),
    _entry("stt",                  tests=["unit", "integration",
                                          "degraded"]),
    _entry("reminders",            tests=["unit", "integration", "ui"]),
    _entry("timers",               tests=["unit", "integration", "ui"]),
    _entry("todos",                tests=["unit", "integration", "ui"]),
    _entry("weather",              tests=["integration", "degraded"],
           required=False),
    _entry("smart_hub",            tests=["integration", "ui",
                                          "degraded"], required=False),

    # Brain / observability
    _entry("brain_health",         tests=["integration", "ui", "degraded"]),
    _entry("neural_activity",      tests=["integration", "performance"]),
    _entry("ui_state_aggregator",  tests=["unit", "ui", "performance"]),
    _entry("ui_truth_contract",    tests=["unit", "ui", "safety"]),
    _entry("doctor",               tests=["integration", "ui"]),
    _entry("audit",                tests=["unit", "integration", "safety"]),
    _entry("metrics",              tests=["unit", "integration"]),
    _entry("first_experience",     tests=["integration", "ui",
                                          "scenario"]),
    _entry("feedback",             tests=["unit", "integration"]),

    # Control plane
    _entry("resource_control",     tests=["unit", "integration", "safety",
                                          "scenario"]),
    _entry("triage",               tests=["unit", "integration", "safety",
                                          "scenario"]),
    _entry("time_travel",          tests=["unit", "integration", "safety",
                                          "scenario"]),
    _entry("snapshots",            tests=["unit", "integration"]),
    _entry("deep_context",         tests=["integration", "degraded"],
           required=False),

    # Cross-device
    _entry("cross_device",         tests=["unit", "integration", "degraded"]),
    _entry("cross_device_pair",    tests=["unit", "integration",
                                          "scenario"]),
    _entry("cross_device_timeline",tests=["unit", "integration"]),
    _entry("cross_device_settings",tests=["unit", "integration", "safety"]),
    _entry("cross_device_crypto",  tests=["unit", "safety"]),

    # Terminal
    _entry("anion_terminal",       tests=["unit", "integration",
                                          "scenario"]),
    _entry("super_terminal",       tests=["integration", "scenario"],
           required=False),
    _entry("terminal_streaming",   tests=["unit", "integration"]),
    _entry("terminal_history",     tests=["unit", "integration"]),
    _entry("terminal_recovery",    tests=["unit", "integration", "safety"]),
    _entry("terminal_continuity",  tests=["unit", "integration"]),
    _entry("terminal_intent",      tests=["unit", "integration"]),
    _entry("terminal_preview",     tests=["unit", "integration"]),

    # Other backends
    _entry("intent",               tests=["unit", "integration"]),
    _entry("workspace",            tests=["unit", "integration"]),
    _entry("ct",                   tests=["unit", "integration"],
           required=False),
    _entry("agentd",               tests=["integration"], required=False),
    _entry("exec",                 tests=["unit", "integration", "safety"]),
    _entry("sandbox",              tests=["unit", "safety"]),
    _entry("capability",           tests=["unit", "integration"]),
    _entry("message_bus",          tests=["unit", "integration"]),
    _entry("job_runner",           tests=["unit", "integration"]),
    _entry("os_observe",           tests=["unit", "integration"]),
    _entry("desktop_actions",      tests=["integration", "safety",
                                          "degraded"]),
    _entry("browser_actions",      tests=["unit", "integration", "safety"]),
    _entry("presence",             tests=["unit"], required=False),
    _entry("wow_engine",           tests=["unit"], required=False),
    _entry("trust_guard",          tests=["unit", "safety"]),
    _entry("session_metrics",      tests=["unit"], required=False),
    _entry("truth_guard",          tests=["unit", "ui", "safety"]),
    _entry("db_sanity",            tests=["unit", "integration", "safety"]),
]


# ── Lookup helpers ────────────────────────────────────────────────────────
_BY_FEATURE = {e["feature"]: e for e in REGISTRY}


def get(feature_id: str) -> dict[str, _t.Any] | None:
    return _BY_FEATURE.get(feature_id)


def all_features() -> list[str]:
    return [e["feature"] for e in REGISTRY]


def features_for_kind(kind: TestKind) -> list[str]:
    return [e["feature"] for e in REGISTRY if kind in e["tests"]]


def required_features() -> list[str]:
    return [e["feature"] for e in REGISTRY if e["required"]]


def critical_features() -> list[str]:
    return [e["feature"] for e in REGISTRY if e["criticality"] == "critical"]


def build_matrix(discovery: dict[str, _t.Any]) -> list[dict[str, _t.Any]]:
    """
    Cross-reference discovery output with the registry. Returns rows of:
        feature, criticality, required, tests_required, tests_found,
        endpoints, ui_surfaces, status, untested
    """
    discovered = {f["feature_id"]: f for f in discovery.get("features", [])}
    rows: list[dict[str, _t.Any]] = []
    seen: set[str] = set()
    for entry in REGISTRY:
        fid = entry["feature"]
        seen.add(fid)
        d = discovered.get(fid, {})
        rows.append({
            "feature": fid,
            "criticality": entry["criticality"],
            "required": entry["required"],
            "tests_required": entry["tests"],
            "tests_found": d.get("tests_found", []),
            "endpoints": d.get("endpoints", []),
            "ui_surfaces": d.get("ui_surfaces", []),
            "status": d.get("status", "missing"),
            "untested": not d.get("tests_found"),
        })
    # Add features discovered but not in the registry (unknowns).
    for fid, d in discovered.items():
        if fid in seen:
            continue
        rows.append({
            "feature": fid,
            "criticality": d.get("criticality", "medium"),
            "required": d.get("requires_test", False),
            "tests_required": [],
            "tests_found": d.get("tests_found", []),
            "endpoints": d.get("endpoints", []),
            "ui_surfaces": d.get("ui_surfaces", []),
            "status": d.get("status", "new"),
            "untested": not d.get("tests_found"),
        })
    rows.sort(key=lambda r: (
        {"critical": 0, "high": 1, "medium": 2, "low": 3}.get(
            r["criticality"], 9), r["feature"]))
    return rows


__all__ = [
    "REGISTRY",
    "get",
    "all_features",
    "features_for_kind",
    "required_features",
    "critical_features",
    "build_matrix",
]
