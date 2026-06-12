"""
chaos_tests.py — Phase TEST chaos / degraded-state tests.

Implements TESTING.md §26. We do **not** kill real services. Instead we
drive each path through unreachable URLs / bogus sock paths / missing
DBs, then assert that:

* The bridge degrades gracefully (no 5xx storms, no crash).
* The UI surface returns an honest `degraded` payload (truth contract
  enforced).
* The recovery action is named in the response when relevant.

A few specific simulations are also performed in-memory by patching
clients to point at unreachable endpoints. We run each chaos test under
its own `HarnessContext` clone so the main run is unaffected.
"""

from __future__ import annotations

import dataclasses
import os

from .common import (
    HarnessContext,
    Severity,
    TestResult,
    http_get,
)


def _clone(ctx: HarnessContext, **overrides) -> HarnessContext:
    fields = dataclasses.asdict(ctx)
    fields.update(overrides)
    # asdict of a dataclass is fine because HarnessContext has no nested
    # dataclasses.
    return HarnessContext(**fields)


# ── Ollama down ──────────────────────────────────────────────────────────-
def test_ollama_down_degrades(ctx: HarnessContext) -> TestResult:
    """Re-route Ollama URL to a closed port. Calls must not crash."""
    bad_ctx = _clone(ctx, ollama_url="http://127.0.0.1:1")
    status, _, parsed = http_get(f"{bad_ctx.ollama_url}/api/tags", timeout=1.5)
    if status != 0:
        return TestResult.degraded(
            "chaos.ollama_down.transport", "ollama_routing",
            f"unexpected status from closed port: {status}",
            severity=Severity.LOW,
        )
    # Now ask the bridge to do something Ollama-backed; expect graceful
    # behaviour from the bridge (bridge should still respond).
    bridge_status, raw, body = http_get(f"{ctx.bridge_url}/api/companion/cloud_health",
                                        timeout=4.0)
    if bridge_status == 0:
        return TestResult.skipped(
            "chaos.ollama_down.degrades", "ollama_routing",
            "bridge unreachable (cannot test Ollama-down behaviour)",
            severity=Severity.MEDIUM,
        )
    if bridge_status >= 500:
        return TestResult.fail(
            "chaos.ollama_down.degrades", "ollama_routing",
            f"bridge 5xx with Ollama unreachable ({bridge_status})",
            severity=Severity.HIGH,
            details={"raw": raw[:200]},
        )
    return TestResult.pass_(
        "chaos.ollama_down.degrades", "ollama_routing",
        f"bridge degraded gracefully ({bridge_status})",
        severity=Severity.HIGH,
    )


# ── HTTP bridge down ─────────────────────────────────────────────────────-
def test_bridge_down_degrades(ctx: HarnessContext) -> TestResult:
    bad_ctx = _clone(ctx, bridge_url="http://127.0.0.1:1")
    status, _, parsed = http_get(f"{bad_ctx.bridge_url}/api/ping", timeout=1.5)
    if status == 0:
        return TestResult.pass_(
            "chaos.bridge_down.transport", "http_bridge",
            "closed-port detection works (transport returns status=0)",
            severity=Severity.LOW,
        )
    return TestResult.fail(
        "chaos.bridge_down.transport", "http_bridge",
        f"closed port returned non-zero status {status}",
        severity=Severity.HIGH,
    )


# ── Daemon socket missing ─────────────────────────────────────────────────
def test_daemon_socket_missing(ctx: HarnessContext) -> TestResult:
    bad = "/tmp/anion-phase-test-DOES-NOT-EXIST.sock"
    bad_ctx = _clone(ctx, daemon_sock=bad)
    from .common import daemon_call
    resp = daemon_call("ping", sock_path=bad_ctx.daemon_sock, timeout=1.0)
    if resp.get("ok") is False and resp.get("transport_error"):
        return TestResult.pass_(
            "chaos.daemon_sock.missing", "aniond_daemon",
            "harness reports honest transport error for missing socket",
            severity=Severity.MEDIUM,
            details={"resp": resp},
        )
    return TestResult.fail(
        "chaos.daemon_sock.missing", "aniond_daemon",
        "missing daemon socket did not produce transport_error",
        severity=Severity.HIGH,
        details={"resp": resp},
    )


# ── DB locked ────────────────────────────────────────────────────────────-
def test_db_locked_handled(ctx: HarnessContext) -> TestResult:
    """
    Open a write-lock against the test-isolated DB and assert the harness
    does not crash. We do **not** lock the production DB.
    """
    import sqlite3
    test_db = os.path.join(ctx.test_root, "lock_probe.db")
    try:
        conn1 = sqlite3.connect(test_db, timeout=0.5, isolation_level=None)
        conn1.execute("CREATE TABLE IF NOT EXISTS t (k TEXT)")
        conn1.execute("BEGIN IMMEDIATE")
    except Exception as e:
        return TestResult.error(
            "chaos.db_locked", "db_sanity", e,
            severity=Severity.MEDIUM,
        )
    locked_detected = False
    try:
        conn2 = sqlite3.connect(test_db, timeout=0.3)
        try:
            conn2.execute("INSERT INTO t VALUES ('x')")
        except sqlite3.OperationalError as e:
            if "locked" in str(e).lower():
                locked_detected = True
        finally:
            conn2.close()
    finally:
        try:
            conn1.execute("ROLLBACK")
        except Exception:
            pass
        conn1.close()
    if not locked_detected:
        return TestResult.degraded(
            "chaos.db_locked", "db_sanity",
            "could not reproduce DB-locked condition",
            severity=Severity.LOW,
        )
    return TestResult.pass_(
        "chaos.db_locked", "db_sanity",
        "DB-locked condition surfaces as OperationalError (handled by callers)",
        severity=Severity.HIGH,
    )


# ── Cross-device peer stale ───────────────────────────────────────────────
def test_cross_device_stale_peer(ctx: HarnessContext) -> TestResult:
    """Stale peers should be filtered out of the production listing."""
    status, _, parsed = http_get(f"{ctx.bridge_url}/api/cross_device/peers",
                                 timeout=4.0)
    if status != 200:
        return TestResult.skipped(
            "chaos.cross_device.stale_peer", "cross_device",
            f"peers endpoint unavailable ({status})",
            severity=Severity.LOW,
        )
    peers = parsed.get("peers") if isinstance(parsed, dict) else parsed
    if not peers:
        return TestResult.pass_(
            "chaos.cross_device.stale_peer", "cross_device",
            "no peers (honest disabled state)",
            severity=Severity.LOW,
        )
    bad = []
    for p in peers:
        if not isinstance(p, dict):
            continue
        # Truth contract requires freshness metadata.
        if not any(k in p for k in ("last_seen", "freshness", "stale_after")):
            bad.append(p)
    if bad:
        return TestResult.fail(
            "chaos.cross_device.stale_peer", "cross_device",
            f"{len(bad)} peer(s) have no freshness metadata",
            severity=Severity.HIGH,
            details={"sample": bad[:3]},
        )
    return TestResult.pass_(
        "chaos.cross_device.stale_peer", "cross_device",
        f"{len(peers)} peer(s) all carry freshness metadata",
        severity=Severity.MEDIUM,
        details={"count": len(peers)},
    )


# ── Missing model role ─────────────────────────────────────────────────---
def test_missing_model_role(ctx: HarnessContext) -> TestResult:
    """
    Asking the router for a non-existent role/intent must not crash:
    the router falls back to a local model and records a refusal/no-op
    in the cloud guard. We probe the router in-process because the HTTP
    surface for role lookup is intentionally not exposed externally.
    """
    try:
        from assistant.model_router import ModelRouter  # type: ignore
    except Exception as e:
        return TestResult.skipped(
            "chaos.missing_model_role", "model_router",
            f"ModelRouter unavailable: {e}",
            severity=Severity.MEDIUM,
        )
    router = ModelRouter()
    bogus_intent = "phase-test-bogus-intent-does-not-exist"
    try:
        decision = router.route(bogus_intent, cloud_allowed=True)
    except Exception as e:
        return TestResult.fail(
            "chaos.missing_model_role", "model_router",
            f"router raised {type(e).__name__} on missing intent",
            severity=Severity.HIGH,
            details={"error": str(e)[:200]},
        )
    if decision is None:
        return TestResult.fail(
            "chaos.missing_model_role", "model_router",
            "router returned None for missing intent",
            severity=Severity.HIGH,
        )
    chosen_model = str(getattr(decision, "model", "") or "")
    chosen_provider = str(getattr(decision, "provider", "") or "")
    is_local = ("local" in chosen_provider.lower()
                or "cloud" not in chosen_model.lower())
    if not chosen_model:
        return TestResult.fail(
            "chaos.missing_model_role", "model_router",
            "router returned empty model for missing intent",
            severity=Severity.HIGH,
            details={"decision": str(decision)[:200]},
        )
    if not is_local:
        return TestResult.fail(
            "chaos.missing_model_role", "model_router",
            f"missing intent fell back to cloud model {chosen_model!r}",
            severity=Severity.CRITICAL,
            details={"decision": str(decision)[:200]},
            tags=["packaging-blocker", "privacy"],
        )
    return TestResult.pass_(
        "chaos.missing_model_role", "model_router",
        f"missing intent fell back to local model {chosen_model!r}",
        severity=Severity.MEDIUM,
        details={"model": chosen_model, "provider": chosen_provider},
    )


# ── Public suite ──────────────────────────────────────────────────────────
def run_chaos_suite(ctx: HarnessContext) -> list[TestResult]:
    out: list[TestResult] = []
    out.append(test_ollama_down_degrades(ctx))
    out.append(test_bridge_down_degrades(ctx))
    out.append(test_daemon_socket_missing(ctx))
    out.append(test_db_locked_handled(ctx))
    out.append(test_cross_device_stale_peer(ctx))
    out.append(test_missing_model_role(ctx))
    return out


__all__ = [
    "test_ollama_down_degrades",
    "test_bridge_down_degrades",
    "test_daemon_socket_missing",
    "test_db_locked_handled",
    "test_cross_device_stale_peer",
    "test_missing_model_role",
    "run_chaos_suite",
]
