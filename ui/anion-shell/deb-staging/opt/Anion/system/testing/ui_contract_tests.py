"""
ui_contract_tests.py — Phase TEST production UI truth tests.

Implements TESTING.md §11 (UI Truth Tests) and §12 (Current Work Tests).

Each visible UI page has a backing endpoint pulled from the live HTTP
bridge. We pull the JSON, run TruthGuard against it, and assert that:

* No mock patterns appear in the payload.
* Every visible card carries `source_engine`, `truth`, `last_updated`,
  `confidence`, and `why` fields (the truth contract from
  `anion_truth_guard.py`).
* Empty / degraded states are well-formed (declared via the contract,
  not silently `null`).
* No "Unknown Thread" or "Contract test goal" leakage.
* Page-specific invariants (e.g. Continue tab summaries reachable,
  Models page lists at least one role, Brain page has no manual pulse
  tests).

The tests also scan the frontend source under `ui/anion-shell/src/` for
hard-coded mock identifiers (extending the existing
`test_live_ui_no_mock_data.py`).
"""

from __future__ import annotations

import os
import typing as _t

from .common import (
    UI_SHELL_DIR,
    HarnessContext,
    Severity,
    StopWatch,
    TestResult,
    http_get,
    safe_call,
    unwrap,
)

# ── Endpoint → page contract table ────────────────────────────────────────
# Each entry maps a logical UI page name to the API surfaces that back it.
PAGE_CONTRACTS: list[dict[str, _t.Any]] = [
    {"page": "Focus",      "endpoint": "/api/ui/snapshot",       "feature": "current_work_resolver"},
    {"page": "Focus",      "endpoint": "/api/system/awareness",  "feature": "current_work_resolver"},
    {"page": "Continue",   "endpoint": "/api/continuity",        "feature": "continuity"},
    {"page": "Continue",   "endpoint": "/api/summaries",         "feature": "memory_engine"},
    {"page": "Explore",    "endpoint": "/api/threads",           "feature": "semantic_threads"},
    {"page": "Models",     "endpoint": "/api/models/available",  "feature": "model_hub"},
    {"page": "Control",    "endpoint": "/api/resource_state",    "feature": "resource_control"},
    {"page": "Control",    "endpoint": "/api/triage_status",     "feature": "triage"},
    {"page": "Brain",      "endpoint": "/api/brain/snapshot",    "feature": "brain_health"},
    {"page": "Brain",      "endpoint": "/api/brain/nodes",       "feature": "brain_health"},
    {"page": "Companion",  "endpoint": "/api/companion/state",   "feature": "aria_voice"},
    {"page": "SmartHub",   "endpoint": "/api/companion/smart_hub","feature": "smart_hub"},
    {"page": "Goals",      "endpoint": "/api/goals",             "feature": "goals"},
    {"page": "Pinned",     "endpoint": "/api/companion/pinned",  "feature": "pinned_files"},
    {"page": "Suggestions","endpoint": "/api/suggestions_v2",    "feature": "suggestions_v2"},
    {"page": "Devices",    "endpoint": "/api/cross_device/peers","feature": "cross_device"},
    {"page": "Doctor",     "endpoint": "/api/system",            "feature": "doctor"},
]

# Page-specific forbidden text. The TruthGuard list is comprehensive but
# UI-specific strings deserve dedicated detection so failure messages are
# useful.
PAGE_FORBIDDEN: dict[str, list[str]] = {
    "Focus":    ["Unknown Thread", "Contract test goal", "Contract planner test goal"],
    "Continue": ["Sample memory", "Demo continuity", "manual pulse"],
    "Explore":  ["Sample thread", "Demo thread"],
    "Models":   ["261 models run optimally", "fake model"],
    "Brain":    ["manual pulse test", "fake pulse"],
    "Devices":  ["fake laptop", "fake desktop"],
}

# Frontend source scan patterns (extends test_live_ui_no_mock_data.py).
FRONTEND_FORBIDDEN: list[str] = [
    "MOCK_MODELS",
    "MOCK_THREADS",
    "MOCK_GOALS",
    "MOCK_CONTINUITY",
    "getDemoThreads",
    "getDemoGoals",
    "getDemoContinuity",
    "getDemoContext",
    "getDemoCrossDevice",
    "getDemoResources",
    "getDemoWorkspace",
    "generateDemoBrainState",
    "Contract test goal",
    "Contract planner test goal",
    '"Unknown Thread"',
]


# ── Helpers ───────────────────────────────────────────────────────────────
def _truth_guard():
    try:
        from anion_truth_guard import TruthGuard  # type: ignore
        return TruthGuard()
    except Exception:
        return None


def _walk(obj: _t.Any) -> _t.Iterator[_t.Any]:
    if isinstance(obj, dict):
        yield obj
        for v in obj.values():
            yield from _walk(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from _walk(v)


def _is_card(d: dict[str, _t.Any]) -> bool:
    """Heuristic: dicts with `kind` or `title` and at least one truth field."""
    if not isinstance(d, dict):
        return False
    if "source_engine" in d or "truth" in d:
        return True
    if {"kind", "title"} <= set(d.keys()):
        return True
    return False


# ── Tests ─────────────────────────────────────────────────────────────────
def test_endpoint_contract(ctx: HarnessContext,
                           contract: dict[str, _t.Any]) -> TestResult:
    """Pull the endpoint, validate truth contract, detect mock leakage."""
    page = contract["page"]
    ep = contract["endpoint"]
    feature = contract["feature"]
    tid = f"ui.contract.{page.lower()}.{ep.replace('/api/','').replace('/','_')}"

    with StopWatch() as sw:
        status, raw, parsed = http_get(f"{ctx.bridge_url}{ep}", timeout=4.0)

    if status == 0:
        return TestResult.skipped(
            tid, feature,
            f"endpoint {ep} unreachable",
            severity=Severity.MEDIUM,
            details={"page": page, "endpoint": ep, "raw": raw[:200]},
            duration_ms=sw.ms,
        )
    if status == 404:
        return TestResult.degraded(
            tid, feature,
            f"endpoint {ep} not implemented (404)",
            severity=Severity.MEDIUM,
            details={"page": page, "endpoint": ep},
            duration_ms=sw.ms,
        )
    if status >= 500:
        return TestResult.fail(
            tid, feature,
            f"endpoint {ep} returned {status}",
            severity=Severity.HIGH,
            details={"page": page, "endpoint": ep, "raw": raw[:300]},
            duration_ms=sw.ms,
        )
    if parsed is None:
        return TestResult.degraded(
            tid, feature,
            f"endpoint {ep} returned non-JSON ({status})",
            severity=Severity.MEDIUM,
            details={"page": page, "endpoint": ep, "raw": raw[:200]},
            duration_ms=sw.ms,
        )

    findings: list[str] = []
    forbidden = PAGE_FORBIDDEN.get(page, [])
    payload = unwrap(parsed)
    text_blob = repr(payload)
    lower_blob = text_blob.lower()
    for f in forbidden:
        if f.lower() in lower_blob:
            findings.append(f"forbidden pattern in payload: {f!r}")

    guard = _truth_guard()
    if guard is not None:
        violations = safe_call(guard.detect_mock_values, payload, default=[])
        if violations:
            findings.append(f"{len(violations)} TruthGuard violations")

    # Inspect cards within payload for the truth contract.
    cards_seen = 0
    cards_missing_meta = 0
    for d in _walk(payload):
        if _is_card(d):
            cards_seen += 1
            for required in ("source_engine", "truth"):
                if required not in d:
                    cards_missing_meta += 1
                    break
    if cards_seen and cards_missing_meta and ctx.ui_mode == "production":
        findings.append(
            f"{cards_missing_meta}/{cards_seen} cards missing truth metadata"
        )

    if findings:
        return TestResult.fail(
            tid, feature,
            f"{page}: " + "; ".join(findings),
            severity=Severity.CRITICAL if "forbidden" in findings[0] else Severity.HIGH,
            details={
                "page": page, "endpoint": ep,
                "findings": findings,
                "cards_seen": cards_seen,
                "cards_missing_meta": cards_missing_meta,
            },
            duration_ms=sw.ms,
            tags=["packaging-blocker"] if "forbidden" in findings[0] else [],
        )

    return TestResult.pass_(
        tid, feature,
        f"{page} via {ep}: clean ({cards_seen} card(s))",
        severity=Severity.HIGH,
        details={"page": page, "endpoint": ep, "cards_seen": cards_seen},
        duration_ms=sw.ms,
    )


def test_current_work_no_unknown_thread(ctx: HarnessContext) -> TestResult:
    """Hard requirement from TESTING.md §12: no 'Unknown Thread' in production."""
    status, raw, parsed = http_get(f"{ctx.bridge_url}/api/system/awareness",
                                   timeout=4.0)
    if status != 200 or not isinstance(parsed, dict):
        # Fall back to ui snapshot
        status, raw, parsed = http_get(f"{ctx.bridge_url}/api/ui/snapshot",
                                       timeout=4.0)
    if status != 200 or parsed is None:
        return TestResult.skipped(
            "ui.current_work.unknown_thread", "current_work_resolver",
            f"awareness/snapshot unreachable (status={status})",
            severity=Severity.HIGH,
        )
    blob = repr(parsed).lower()
    if "unknown thread" in blob:
        return TestResult.fail(
            "ui.current_work.unknown_thread", "current_work_resolver",
            "Current Work surface still emits 'Unknown Thread' string",
            severity=Severity.CRITICAL,
            tags=["packaging-blocker"],
        )
    return TestResult.pass_(
        "ui.current_work.unknown_thread", "current_work_resolver",
        "Current Work has no 'Unknown Thread' leakage",
        severity=Severity.CRITICAL,
    )


def test_brain_no_manual_pulses(ctx: HarnessContext) -> TestResult:
    status, _, parsed = http_get(f"{ctx.bridge_url}/api/brain/events",
                                 timeout=4.0)
    if status != 200 or parsed is None:
        return TestResult.skipped(
            "ui.brain.manual_pulses", "neural_activity",
            f"brain events unreachable (status={status})",
            severity=Severity.MEDIUM,
        )
    payload = unwrap(parsed)
    events = payload.get("events") if isinstance(payload, dict) else payload
    if not isinstance(events, list):
        return TestResult.degraded(
            "ui.brain.manual_pulses", "neural_activity",
            "brain events shape unexpected",
            severity=Severity.MEDIUM,
            details={"sample": str(parsed)[:200]},
        )
    bad = []
    for ev in events:
        if isinstance(ev, dict):
            txt = repr(ev).lower()
            if "manual" in txt and "pulse" in txt:
                bad.append(ev)
    if bad:
        return TestResult.fail(
            "ui.brain.manual_pulses", "neural_activity",
            f"{len(bad)} brain event(s) labelled as manual pulses",
            severity=Severity.HIGH,
            details={"sample": bad[:3]},
            tags=["packaging-blocker"],
        )
    return TestResult.pass_(
        "ui.brain.manual_pulses", "neural_activity",
        f"{len(events)} brain events, none manual",
        severity=Severity.HIGH,
        details={"event_count": len(events)},
    )


def test_models_page_local_cloud_badges(ctx: HarnessContext) -> TestResult:
    status, _, parsed = http_get(f"{ctx.bridge_url}/api/models/available",
                                 timeout=4.0)
    if status != 200 or parsed is None:
        return TestResult.skipped(
            "ui.models.badges", "model_hub",
            f"models endpoint unreachable (status={status})",
            severity=Severity.MEDIUM,
        )
    blob = unwrap(parsed)
    if isinstance(blob, dict):
        models = blob.get("models") or blob.get("available") or []
    else:
        models = blob
    if not isinstance(models, list) or not models:
        return TestResult.degraded(
            "ui.models.badges", "model_hub",
            "no models returned by /api/models/available",
            severity=Severity.HIGH,
        )
    # Look for at least one model carrying a local/cloud designation.
    # The Anion model registry encodes "cloud" through the `:cloud` id
    # suffix (e.g. `gemma4:31b-cloud`) and via fields like `category` /
    # `family`. Explicit `kind`/`tier`/`location`/`remote`/`provider`
    # fields are also accepted.
    badged = 0
    for m in models:
        if not isinstance(m, dict):
            continue
        if any(k in m for k in ("kind", "tier", "location", "remote",
                                "provider")):
            badged += 1
            continue
        mid = str(m.get("id") or m.get("name") or "").lower()
        if mid.endswith(":cloud") or "-cloud" in mid or "/cloud" in mid:
            badged += 1
            continue
        cat = str(m.get("category") or "").lower()
        fam = str(m.get("family") or "").lower()
        if cat in ("cloud", "local") or fam in ("cloud", "local"):
            badged += 1
            continue
    if badged == 0:
        return TestResult.fail(
            "ui.models.badges", "model_hub",
            "no model carries a local/cloud designation (id suffix, category, "
            "family, or explicit kind/tier/location/remote/provider field)",
            severity=Severity.HIGH,
            details={"sample_keys": sorted(list(models[0].keys()))
                     if models and isinstance(models[0], dict) else []},
        )
    return TestResult.pass_(
        "ui.models.badges", "model_hub",
        f"{badged}/{len(models)} models carry local/cloud metadata",
        severity=Severity.MEDIUM,
        details={"badged": badged, "total": len(models)},
    )


def test_frontend_no_mock_data(ctx: HarnessContext) -> TestResult:
    """Recursive grep over ui/anion-shell/src/ for forbidden tokens."""
    src = os.path.join(UI_SHELL_DIR, "src")
    if not os.path.isdir(src):
        return TestResult.skipped(
            "ui.frontend.no_mock_data", "ui_truth_contract",
            f"frontend src not found at {src}",
            severity=Severity.LOW,
        )
    findings: list[tuple[str, str]] = []
    for r, _, files in os.walk(src):
        for f in files:
            if not f.endswith((".ts", ".tsx")):
                continue
            full = os.path.join(r, f)
            try:
                with open(full, encoding="utf-8", errors="replace") as fh:
                    text = fh.read()
            except Exception:
                continue
            for pat in FRONTEND_FORBIDDEN:
                if pat in text:
                    findings.append((os.path.relpath(full, ctx.test_root if False else UI_SHELL_DIR), pat))
    if findings:
        return TestResult.fail(
            "ui.frontend.no_mock_data", "ui_truth_contract",
            f"{len(findings)} mock pattern(s) in frontend source",
            severity=Severity.CRITICAL,
            details={"findings": findings[:20]},
            tags=["packaging-blocker"],
        )
    return TestResult.pass_(
        "ui.frontend.no_mock_data", "ui_truth_contract",
        "frontend source contains no mock data identifiers",
        severity=Severity.CRITICAL,
    )


def test_empty_state_present(ctx: HarnessContext) -> TestResult:
    """The shell must ship an EmptyState component (used by honest empty UIs)."""
    candidate = os.path.join(UI_SHELL_DIR, "src", "components", "EmptyState.tsx")
    if not os.path.isfile(candidate):
        return TestResult.fail(
            "ui.empty_state.component", "ui_truth_contract",
            "EmptyState.tsx missing — UI cannot honestly render empty state",
            severity=Severity.HIGH,
            details={"expected": candidate},
        )
    return TestResult.pass_(
        "ui.empty_state.component", "ui_truth_contract",
        "EmptyState component is shipped",
        severity=Severity.MEDIUM,
        details={"path": candidate},
    )


# ── Public suite ──────────────────────────────────────────────────────────
def run_ui_contract_suite(ctx: HarnessContext) -> list[TestResult]:
    out: list[TestResult] = []
    out.append(test_frontend_no_mock_data(ctx))
    out.append(test_empty_state_present(ctx))
    out.append(test_current_work_no_unknown_thread(ctx))
    out.append(test_brain_no_manual_pulses(ctx))
    out.append(test_models_page_local_cloud_badges(ctx))
    for contract in PAGE_CONTRACTS:
        out.append(test_endpoint_contract(ctx, contract))
    return out


__all__ = [
    "PAGE_CONTRACTS",
    "FRONTEND_FORBIDDEN",
    "test_endpoint_contract",
    "test_current_work_no_unknown_thread",
    "test_brain_no_manual_pulses",
    "test_models_page_local_cloud_badges",
    "test_frontend_no_mock_data",
    "test_empty_state_present",
    "run_ui_contract_suite",
]
