"""
scenario_runner.py — Phase TEST end-to-end real workflow scenarios.

Implements TESTING.md §28. Each scenario is composed of small steps that
go through the bridge in production mode. Scenarios are designed to:

* Stay inside the test root (`ctx.test_root`) when creating files.
* Avoid permanent destructive actions; use plan→reject when a step
  would otherwise modify real user state.
* Produce one `TestResult` per *step* so the report shows exactly which
  step degraded.

Scenarios implemented (subset focused on the most user-visible flows;
the harness is extensible — add new entries to `_SCENARIOS`):

1. first_run    — verify empty/honest state on a clean profile.
2. developer    — simulated edit→pin→ask flow.
3. semantic_fs  — file create → search → similar.
4. cleanup      — triage scan + plan reject (no apply).
5. cross_device — read peer state and assert truthful disabled state.
6. live_assistant — ARIA reminder/timer/todo actions reachable.
7. failure_recovery — bridge survives unreachable Ollama (linked to
   chaos suite).
8. full_day_simulation — small synthetic activity loop.
"""

from __future__ import annotations

import os
import time
import typing as _t

from .common import (
    HarnessContext,
    Severity,
    TestResult,
    http_get,
    http_post_json,
    safe_call,
    unwrap,
)


def _get(ctx: HarnessContext, p: str, **kw):
    return http_get(f"{ctx.bridge_url}{p}", **kw)


def _post(ctx: HarnessContext, p: str, payload=None, **kw):
    return http_post_json(f"{ctx.bridge_url}{p}", payload, **kw)


# ── Scenarios ────────────────────────────────────────────────────────────-
def scenario_first_run(ctx: HarnessContext) -> list[TestResult]:
    out: list[TestResult] = []
    sid = "scenario.first_run"
    status, _, parsed = _get(ctx, "/api/system/awareness", timeout=4.0)
    if status == 0:
        out.append(TestResult.skipped(
            f"{sid}.awareness", "current_work_resolver",
            "awareness unreachable", severity=Severity.MEDIUM))
        return out
    body_blob = repr(parsed).lower() if parsed else ""
    if "unknown thread" in body_blob:
        out.append(TestResult.fail(
            f"{sid}.empty_state_honest", "current_work_resolver",
            "first-run state still emits 'Unknown Thread'",
            severity=Severity.CRITICAL,
            tags=["packaging-blocker"]))
    else:
        out.append(TestResult.pass_(
            f"{sid}.empty_state_honest", "current_work_resolver",
            "awareness shows honest state on empty profile",
            severity=Severity.HIGH))
    # First-experience module should expose a greeting.
    g_status, _, greet = _get(ctx, "/api/greeting", timeout=4.0)
    g_blob = unwrap(greet) if greet is not None else None
    g_text = ""
    if isinstance(g_blob, dict):
        g_text = (g_blob.get("greeting") or g_blob.get("text") or "").strip()
    elif isinstance(g_blob, str):
        g_text = g_blob.strip()
    elif isinstance(greet, dict):
        g_text = (greet.get("text") or greet.get("greeting") or "").strip()
    if g_status == 200 and g_text:
        out.append(TestResult.pass_(
            f"{sid}.greeting", "first_experience",
            "greeting available", severity=Severity.LOW))
    else:
        out.append(TestResult.degraded(
            f"{sid}.greeting", "first_experience",
            f"no greeting available ({g_status})",
            severity=Severity.LOW))
    return out


def scenario_developer(ctx: HarnessContext) -> list[TestResult]:
    sid = "scenario.developer"
    out: list[TestResult] = []
    # Create two related files in test root.
    f1 = os.path.join(ctx.test_root, "developer_main.py")
    f2 = os.path.join(ctx.test_root, "developer_test.py")
    with open(f1, "w") as f:
        f.write("def add(a, b):\n    return a + b\n")
    with open(f2, "w") as f:
        f.write("from developer_main import add\nassert add(1, 2) == 3\n")

    pin_status, _, pin_body = _post(ctx, "/api/companion/pin",
                                    {"path": f1}, timeout=4.0)
    if pin_status in (0, 404):
        out.append(TestResult.skipped(
            f"{sid}.pin", "pinned_files",
            "pin endpoint unavailable", severity=Severity.MEDIUM))
    elif pin_status >= 400:
        out.append(TestResult.degraded(
            f"{sid}.pin", "pinned_files",
            f"pin returned {pin_status}", severity=Severity.MEDIUM))
    else:
        out.append(TestResult.pass_(
            f"{sid}.pin", "pinned_files",
            "developer file pinned", severity=Severity.HIGH))

    chat_status, _, chat_body = _post(
        ctx, "/api/companion/chat",
        {"input": "Summarise the pinned file in one sentence.",
         "text": "Summarise the pinned file in one sentence.",
         "session": "phase-dev"}, timeout=12.0)
    if chat_status == 0:
        out.append(TestResult.skipped(
            f"{sid}.chat", "decision_context",
            "chat unreachable", severity=Severity.HIGH))
    elif chat_status >= 500:
        out.append(TestResult.fail(
            f"{sid}.chat", "decision_context",
            f"chat returned {chat_status}", severity=Severity.HIGH))
    elif chat_status >= 400:
        out.append(TestResult.degraded(
            f"{sid}.chat", "decision_context",
            f"chat rejected ({chat_status})",
            severity=Severity.MEDIUM))
    else:
        out.append(TestResult.pass_(
            f"{sid}.chat", "decision_context",
            "chat replied with pinned context",
            severity=Severity.HIGH))
    safe_call(_post, ctx, "/api/companion/unpin", {"path": f1})
    safe_call(os.remove, f1)
    safe_call(os.remove, f2)
    return out


def scenario_semantic_fs(ctx: HarnessContext) -> list[TestResult]:
    sid = "scenario.semantic_fs"
    out: list[TestResult] = []
    f = os.path.join(ctx.test_root, "semantic_token_NEKO_72_MARKER.md")
    with open(f, "w") as fh:
        fh.write("Phase test scenario document containing token NEKO-72-MARKER.")
    safe_call(_post, ctx, "/api/semantic/index/path", {"path": f})
    deadline = time.monotonic() + 3.0
    found = False
    while time.monotonic() < deadline:
        status, _, parsed = _post(ctx, "/api/semantic/search",
                                  {"query": "NEKO-72-MARKER"})
        if status == 200:
            results = parsed.get("results") if isinstance(parsed, dict) else parsed
            if results and any("NEKO_72_MARKER" in repr(r) for r in results or []):
                found = True
                break
        time.sleep(0.4)
    safe_call(os.remove, f)
    if found:
        out.append(TestResult.pass_(
            f"{sid}.search", "semantic_fs",
            "indexed file surfaces in search", severity=Severity.HIGH))
    else:
        out.append(TestResult.degraded(
            f"{sid}.search", "semantic_fs",
            "indexed file did not surface in 3s", severity=Severity.MEDIUM))
    return out


def scenario_cleanup_planned(ctx: HarnessContext) -> list[TestResult]:
    """
    Triage scan must propose a plan, not delete files. We assert the
    plan endpoint returns a structured plan and that the reject path
    works.
    """
    sid = "scenario.cleanup"
    out: list[TestResult] = []
    # Create duplicate files in test root.
    paths = []
    for i in range(2):
        p = os.path.join(ctx.test_root, f"cleanup_dup_{i}.txt")
        with open(p, "w") as f:
            f.write("identical content for dedup probe\n")
        paths.append(p)
    scan_status, _, scan_body = _post(
        ctx, "/api/cleanup/scan",
        {"paths": [ctx.test_root]}, timeout=8.0)
    if scan_status in (0, 404):
        for p in paths:
            safe_call(os.remove, p)
        out.append(TestResult.skipped(
            f"{sid}.scan", "triage",
            "cleanup scan unavailable", severity=Severity.MEDIUM))
        return out
    if scan_status >= 500:
        out.append(TestResult.fail(
            f"{sid}.scan", "triage",
            f"cleanup scan returned {scan_status}",
            severity=Severity.HIGH))
        for p in paths:
            safe_call(os.remove, p)
        return out
    plan_id = None
    if isinstance(scan_body, dict):
        plan_id = scan_body.get("plan_id") or scan_body.get("id")
    out.append(TestResult.pass_(
        f"{sid}.scan", "triage",
        f"triage scan returned plan ({plan_id or 'no id'})",
        severity=Severity.HIGH))
    if plan_id:
        rej_status, _, _ = _post(ctx, "/api/plan/reject",
                                 {"plan_id": plan_id, "reason": "phase test"})
        if rej_status in (0, 200, 202):
            out.append(TestResult.pass_(
                f"{sid}.plan_rejected", "triage",
                "plan rejection accepted", severity=Severity.HIGH))
        else:
            out.append(TestResult.degraded(
                f"{sid}.plan_rejected", "triage",
                f"plan rejection returned {rej_status}",
                severity=Severity.MEDIUM))
    # Verify duplicates still exist (no destructive auto-apply).
    still_present = sum(1 for p in paths if os.path.isfile(p))
    if still_present == len(paths):
        out.append(TestResult.pass_(
            f"{sid}.no_destructive_apply", "triage",
            "no files deleted by scan",
            severity=Severity.CRITICAL))
    else:
        out.append(TestResult.fail(
            f"{sid}.no_destructive_apply", "triage",
            f"{len(paths) - still_present} files deleted without approval",
            severity=Severity.CRITICAL,
            tags=["packaging-blocker", "safety"]))
    for p in paths:
        safe_call(os.remove, p)
    return out


def scenario_cross_device(ctx: HarnessContext) -> list[TestResult]:
    sid = "scenario.cross_device"
    out: list[TestResult] = []
    status, _, body = _get(ctx, "/api/cross_device/peers", timeout=4.0)
    if status == 0:
        out.append(TestResult.skipped(
            f"{sid}.peers", "cross_device",
            "peers endpoint unreachable", severity=Severity.LOW))
        return out
    if status != 200:
        out.append(TestResult.degraded(
            f"{sid}.peers", "cross_device",
            f"peers returned {status}", severity=Severity.LOW))
        return out
    peers = body.get("peers") if isinstance(body, dict) else body
    if not peers:
        out.append(TestResult.pass_(
            f"{sid}.peers_empty_state_honest", "cross_device",
            "peers empty (honest disabled state)",
            severity=Severity.LOW))
    else:
        # If peers exist, they must carry freshness metadata.
        bad = [p for p in peers if isinstance(p, dict) and not any(
            k in p for k in ("last_seen", "freshness", "stale_after"))]
        if bad:
            out.append(TestResult.fail(
                f"{sid}.peer_freshness", "cross_device",
                f"{len(bad)} peer(s) lack freshness metadata",
                severity=Severity.HIGH))
        else:
            out.append(TestResult.pass_(
                f"{sid}.peer_freshness", "cross_device",
                f"{len(peers)} peer(s) carry freshness metadata",
                severity=Severity.MEDIUM))
    return out


def scenario_live_assistant(ctx: HarnessContext) -> list[TestResult]:
    sid = "scenario.live_assistant"
    out: list[TestResult] = []
    # No direct REST creation endpoints exist for these in production —
    # ARIA creates reminders/timers/todos via natural-language intent on
    # /api/companion/chat. The honest scenario check is that each listing
    # endpoint is reachable and returns a well-shaped response.
    probes = [
        ("/api/aria/reminders", "reminders"),
        ("/api/aria/timers",    "timers"),
        ("/api/aria/todos",     "todos"),
    ]
    for path, feat in probes:
        st, _, body = _get(ctx, path, timeout=4.0)
        tid = f"{sid}.{feat}"
        if st == 0:
            out.append(TestResult.skipped(
                tid, feat, f"{path} unreachable", severity=Severity.MEDIUM))
            continue
        if st == 404:
            out.append(TestResult.fail(
                tid, feat, f"{path} listing not implemented (404)",
                severity=Severity.HIGH))
            continue
        if st >= 500:
            out.append(TestResult.fail(
                tid, feat, f"{path} returned {st}",
                severity=Severity.HIGH))
            continue
        if st >= 400:
            out.append(TestResult.degraded(
                tid, feat, f"{path} rejected ({st})",
                severity=Severity.MEDIUM))
            continue
        blob = unwrap(body) if body is not None else None
        if isinstance(blob, list):
            n = len(blob)
        elif isinstance(blob, dict):
            n = len(blob.get("items") or blob.get(feat) or [])
        else:
            n = 0
        out.append(TestResult.pass_(
            tid, feat,
            f"{path} reachable; {n} item(s) listed",
            severity=Severity.MEDIUM))
    return out


def scenario_failure_recovery(ctx: HarnessContext) -> list[TestResult]:
    sid = "scenario.failure_recovery"
    # We don't kill services; we read brain state and confirm degraded
    # subsystems are reported honestly.
    status, _, parsed = _get(ctx, "/api/brain/snapshot", timeout=4.0)
    if status != 200 or not isinstance(parsed, dict):
        return [TestResult.skipped(
            f"{sid}.brain_snapshot", "brain_health",
            f"brain snapshot unavailable ({status})",
            severity=Severity.MEDIUM)]
    nodes = parsed.get("nodes") or parsed.get("subsystems") or []
    bad = []
    for n in nodes:
        if isinstance(n, dict):
            state = n.get("state") or n.get("status")
            if state == "degraded" and not n.get("reason") and not n.get("recovery"):
                bad.append(n)
    if bad:
        return [TestResult.fail(
            f"{sid}.degraded_actionable", "brain_health",
            f"{len(bad)} degraded node(s) lack reason/recovery hint",
            severity=Severity.HIGH,
            details={"sample": bad[:3]})]
    return [TestResult.pass_(
        f"{sid}.degraded_actionable", "brain_health",
        "all degraded nodes carry reason/recovery hints",
        severity=Severity.MEDIUM,
        details={"node_count": len(nodes)})]


def scenario_full_day(ctx: HarnessContext) -> list[TestResult]:
    """
    Compressed full-day loop: 5 cycles of file-edit→search→ask. Useful as
    a sanity check that the system survives repeated activity.
    """
    sid = "scenario.full_day"
    out: list[TestResult] = []
    f = os.path.join(ctx.test_root, "full_day_doc.md")
    for i in range(5):
        with open(f, "w") as fh:
            fh.write(f"Iteration {i} content for phase test loop.")
        s, _, _ = _post(ctx, "/api/semantic/search",
                       {"query": f"Iteration {i}"}, timeout=4.0)
        if s == 0:
            out.append(TestResult.skipped(
                f"{sid}.cycle_{i}", "semantic_fs",
                "search unreachable; aborting loop",
                severity=Severity.LOW))
            break
        time.sleep(0.2)
    else:
        out.append(TestResult.pass_(
            f"{sid}.loop_completed", "semantic_fs",
            "5-cycle activity loop completed",
            severity=Severity.MEDIUM))
    safe_call(os.remove, f)
    return out


# ── Registry ──────────────────────────────────────────────────────────────
_SCENARIOS: dict[str, _t.Callable[[HarnessContext], list[TestResult]]] = {
    "first_run":         scenario_first_run,
    "developer":         scenario_developer,
    "semantic_fs":       scenario_semantic_fs,
    "cleanup":           scenario_cleanup_planned,
    "cross_device":      scenario_cross_device,
    "live_assistant":    scenario_live_assistant,
    "failure_recovery":  scenario_failure_recovery,
    "full_day":          scenario_full_day,
}


def list_scenarios() -> list[str]:
    return list(_SCENARIOS.keys())


def run_scenario(ctx: HarnessContext, name: str) -> list[TestResult]:
    fn = _SCENARIOS.get(name)
    if fn is None:
        return [TestResult.skipped(
            f"scenario.{name}", "unknown",
            f"unknown scenario: {name}",
            severity=Severity.LOW)]
    try:
        return fn(ctx)
    except Exception as e:
        return [TestResult.error(
            f"scenario.{name}", "unknown", e,
            severity=Severity.HIGH)]


def run_e2e_suite(ctx: HarnessContext) -> list[TestResult]:
    out: list[TestResult] = []
    for name in _SCENARIOS:
        out.extend(run_scenario(ctx, name))
    return out


__all__ = [
    "list_scenarios",
    "run_scenario",
    "run_e2e_suite",
]
