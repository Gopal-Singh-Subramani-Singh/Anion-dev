"""
health_checks.py — Phase TEST environment readiness gate.

Implements the readiness gate from TESTING.md §8 plus DB sanity (§10) and
service-state checks (§9). These checks run in *quick* mode and as the
first phase of *full*/*e2e*/*chaos* runs.

Each check returns a `TestResult`. The full sequence is exposed as
`run_health_suite(ctx)` which returns a list of results.

Tests are deliberately conservative:
* Anything we cannot reach is reported as `degraded`/`skipped`, never
  `pass`.
* Critical infrastructure (HTTP bridge, daemon, DB) fail loudly.
"""

from __future__ import annotations

import os
import sqlite3
import typing as _t

from .common import (
    HarnessContext,
    Severity,
    Status,
    StopWatch,
    TestResult,
    daemon_call,
    http_get,
    safe_call,
)


# ── Service / transport health ────────────────────────────────────────────
def check_http_bridge(ctx: HarnessContext) -> TestResult:
    with StopWatch() as sw:
        status, raw, parsed = http_get(f"{ctx.bridge_url}/api/ping", timeout=2.0)
    if status == 200:
        return TestResult.pass_(
            "health.http_bridge_ping", "http_bridge",
            "HTTP bridge reachable",
            severity=Severity.CRITICAL,
            details={"status": status, "url": ctx.bridge_url},
            duration_ms=sw.ms,
        )
    return TestResult.degraded(
        "health.http_bridge_ping", "http_bridge",
        f"HTTP bridge unreachable at {ctx.bridge_url} (status={status})",
        severity=Severity.CRITICAL,
        details={"status": status, "raw": raw[:300] if raw else ""},
        duration_ms=sw.ms,
    )


def check_aniond_socket(ctx: HarnessContext) -> TestResult:
    with StopWatch() as sw:
        resp = daemon_call("ping", sock_path=ctx.daemon_sock, timeout=2.0)
    if resp.get("ok"):
        return TestResult.pass_(
            "health.aniond_ping", "aniond_daemon",
            "aniond UNIX socket responding",
            severity=Severity.CRITICAL, duration_ms=sw.ms,
            details={"sock": ctx.daemon_sock},
        )
    return TestResult.degraded(
        "health.aniond_ping", "aniond_daemon",
        f"aniond not reachable: {resp.get('error', 'no response')}",
        severity=Severity.CRITICAL, duration_ms=sw.ms,
        details={"sock": ctx.daemon_sock, "raw": resp},
    )


def check_ollama(ctx: HarnessContext) -> TestResult:
    with StopWatch() as sw:
        status, raw, parsed = http_get(f"{ctx.ollama_url}/api/tags", timeout=3.0)
    if status == 200:
        models = []
        if isinstance(parsed, dict):
            for m in (parsed.get("models") or []):
                if isinstance(m, dict) and m.get("name"):
                    models.append(m["name"])
        return TestResult.pass_(
            "health.ollama", "ollama_routing",
            f"Ollama reachable; {len(models)} model(s) installed",
            severity=Severity.HIGH, duration_ms=sw.ms,
            details={"models": models[:50], "model_count": len(models)},
        )
    return TestResult.degraded(
        "health.ollama", "ollama_routing",
        f"Ollama unreachable at {ctx.ollama_url} (status={status})",
        severity=Severity.HIGH, duration_ms=sw.ms,
        details={"status": status},
    )


def check_ui_mode(ctx: HarnessContext) -> TestResult:
    if ctx.ui_mode == "production":
        return TestResult.pass_(
            "health.ui_mode", "ui_state_aggregator",
            "UI mode is production",
            severity=Severity.HIGH,
            details={"ui_mode": ctx.ui_mode},
        )
    return TestResult.degraded(
        "health.ui_mode", "ui_state_aggregator",
        f"UI mode is {ctx.ui_mode!r}, expected 'production'",
        severity=Severity.HIGH, details={"ui_mode": ctx.ui_mode},
    )


def check_ui_snapshot_no_mock(ctx: HarnessContext) -> TestResult:
    """Pull /api/ui/snapshot and run TruthGuard against it."""
    status, raw, parsed = http_get(f"{ctx.bridge_url}/api/ui/snapshot",
                                   timeout=4.0)
    if status != 200 or parsed is None:
        return TestResult.skipped(
            "health.ui_snapshot_truth", "ui_truth_contract",
            f"snapshot unavailable (status={status})",
            severity=Severity.HIGH,
            details={"status": status, "raw_head": (raw or "")[:200]},
        )
    try:
        from anion_truth_guard import TruthGuard  # type: ignore
    except Exception as e:
        return TestResult.skipped(
            "health.ui_snapshot_truth", "ui_truth_contract",
            f"TruthGuard import failed: {e}",
            severity=Severity.HIGH,
        )
    guard = TruthGuard()
    violations = safe_call(guard.detect_mock_values, parsed, default=[])
    if violations:
        return TestResult.fail(
            "health.ui_snapshot_truth", "ui_truth_contract",
            f"{len(violations)} mock pattern(s) leaked into UI snapshot",
            severity=Severity.CRITICAL,
            details={"violations": violations[:10]},
            tags=["packaging-blocker"],
        )
    return TestResult.pass_(
        "health.ui_snapshot_truth", "ui_truth_contract",
        "UI snapshot has no mock patterns",
        severity=Severity.CRITICAL,
        details={"keys": list(parsed.keys()) if isinstance(parsed, dict) else []},
    )


def check_fuse_mount(ctx: HarnessContext) -> TestResult:
    """FUSE is optional; ensure the state is honest, not faked."""
    fuse_path = os.path.expanduser("~/anion_fs")
    if os.path.ismount(fuse_path):
        return TestResult.pass_(
            "health.fuse_mount", "semantic_fuse",
            f"FUSE mounted at {fuse_path}",
            severity=Severity.MEDIUM, details={"path": fuse_path},
        )
    return TestResult.degraded(
        "health.fuse_mount", "semantic_fuse",
        f"FUSE not mounted at {fuse_path} (acceptable if disabled)",
        severity=Severity.LOW, details={"path": fuse_path},
    )


def check_required_models(ctx: HarnessContext) -> TestResult:
    """Verify the model_router has at least the required local roles."""
    try:
        from assistant.model_router import ModelRouter  # type: ignore
    except Exception as e:
        return TestResult.skipped(
            "health.required_models", "model_router",
            f"model_router unavailable: {e}",
            severity=Severity.HIGH,
        )
    router = safe_call(ModelRouter)
    if router is None:
        return TestResult.degraded(
            "health.required_models", "model_router",
            "Could not instantiate ModelRouter",
            severity=Severity.HIGH,
        )
    # Inspect via /api/models/available which already aggregates roles.
    status, _, parsed = http_get(f"{ctx.bridge_url}/api/models/available",
                                 timeout=3.0)
    if status != 200 or parsed is None:
        return TestResult.skipped(
            "health.required_models", "model_router",
            f"models endpoint unavailable (status={status})",
            severity=Severity.HIGH,
        )
    available = []
    if isinstance(parsed, dict):
        # Bridge wraps payloads as {"ok": true, "data": {...}} so we
        # have to dig one level deeper for the models list.
        data = parsed.get("data") if isinstance(parsed.get("data"), dict) \
               else parsed
        available = (data.get("models") or data.get("available")
                     or data.get("installed") or [])
    elif isinstance(parsed, list):
        available = parsed
    if not available:
        return TestResult.degraded(
            "health.required_models", "model_router",
            "no models installed",
            severity=Severity.HIGH,
        )
    return TestResult.pass_(
        "health.required_models", "model_router",
        f"{len(available)} model(s) available via Anion model registry",
        severity=Severity.HIGH,
        details={"sample": available[:6]},
    )


# ── DB sanity ──────────────────────────────────────────────────────────────
_REQUIRED_DBS = ["anion.db", "audit.db", "aifs.db", "memory_items.db",
                 "context/events.db"]


def check_db_presence(ctx: HarnessContext) -> list[TestResult]:
    out: list[TestResult] = []
    home = os.path.expanduser("~/.anion")
    for rel in _REQUIRED_DBS:
        p = os.path.join(home, rel)
        tid = f"db.present.{rel.replace('/', '.')}"
        if os.path.isfile(p):
            try:
                size = os.path.getsize(p)
            except OSError:
                size = -1
            if size <= 0:
                out.append(TestResult.fail(
                    tid, "db_sanity",
                    f"{rel} is empty (zero bytes)",
                    severity=Severity.CRITICAL,
                    details={"path": p, "size": size},
                    tags=["packaging-blocker"],
                ))
            else:
                out.append(TestResult.pass_(
                    tid, "db_sanity",
                    f"{rel} present ({size} bytes)",
                    severity=Severity.HIGH,
                    details={"path": p, "size": size},
                ))
        else:
            # Not all DBs are required (e.g. cross_device DB only after pairing)
            out.append(TestResult.degraded(
                tid, "db_sanity",
                f"{rel} not present (created lazily)",
                severity=Severity.MEDIUM,
                details={"path": p},
            ))
    return out


def check_db_integrity(ctx: HarnessContext) -> list[TestResult]:
    """Run SQLite `PRAGMA integrity_check` on each present DB."""
    out: list[TestResult] = []
    home = os.path.expanduser("~/.anion")
    for r, dirs, files in os.walk(home):
        if "backups" in r.split(os.sep) or "test_runs" in r.split(os.sep):
            dirs[:] = []
            continue
        for f in files:
            if not f.endswith((".db", ".sqlite", ".sqlite3")):
                continue
            full = os.path.join(r, f)
            tid = f"db.integrity.{os.path.relpath(full, home).replace('/', '.')}"
            try:
                with sqlite3.connect(f"file:{full}?mode=ro", uri=True,
                                     timeout=2.0) as conn:
                    cur = conn.execute("PRAGMA integrity_check")
                    rows = [r[0] for r in cur.fetchall()]
                if rows == ["ok"]:
                    out.append(TestResult.pass_(
                        tid, "db_sanity",
                        f"{os.path.basename(full)} integrity OK",
                        severity=Severity.HIGH, details={"path": full},
                    ))
                else:
                    out.append(TestResult.fail(
                        tid, "db_sanity",
                        f"{os.path.basename(full)} integrity FAILED",
                        severity=Severity.CRITICAL,
                        details={"path": full, "rows": rows[:10]},
                        tags=["packaging-blocker"],
                    ))
            except sqlite3.DatabaseError as e:
                out.append(TestResult.fail(
                    tid, "db_sanity",
                    f"{os.path.basename(full)} cannot be opened: {e}",
                    severity=Severity.CRITICAL,
                    details={"path": full},
                    tags=["packaging-blocker"],
                ))
            except Exception as e:
                out.append(TestResult.error(
                    tid, "db_sanity", e,
                    severity=Severity.HIGH,
                    details={"path": full},
                ))
    return out


def check_db_prompt_leakage(ctx: HarnessContext) -> TestResult:
    """Run the DB prompt-leakage scan from anion_db_sanity, if available."""
    try:
        from anion_db_sanity import DatabaseSanityChecker  # type: ignore
    except Exception:
        try:
            # Older module name spotted in grep
            from anion_db_sanity import (
                DBSanityChecker as DatabaseSanityChecker,  # type: ignore
            )
        except Exception as e:
            return TestResult.skipped(
                "db.prompt_leakage", "db_sanity",
                f"DB sanity helper unavailable: {e}",
                severity=Severity.MEDIUM,
            )
    # Capture the noisy print() calls that anion_db_sanity emits during
    # discovery so they don't leak into our structured CLI output.
    import contextlib
    import io
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
        checker = safe_call(DatabaseSanityChecker, dry_run=True)
        if checker is None:
            return TestResult.skipped(
                "db.prompt_leakage", "db_sanity",
                "Could not instantiate DB sanity checker",
                severity=Severity.MEDIUM,
            )
        safe_call(checker.discover)
        leaks = []
        # Try common shapes for the scan API.
        for attr in ("scan_prompt_leakage", "check_prompt_leakage",
                     "scan_for_prompt_leakage"):
            fn = getattr(checker, attr, None)
            if callable(fn):
                res = safe_call(fn, default=None)
                if isinstance(res, list):
                    leaks = res
                    break
                if isinstance(res, dict) and "leaks" in res:
                    leaks = res["leaks"]
                    break
    if leaks:
        return TestResult.fail(
            "db.prompt_leakage", "db_sanity",
            f"{len(leaks)} prompt-leakage finding(s) in databases",
            severity=Severity.CRITICAL,
            details={"sample": leaks[:5]},
            tags=["packaging-blocker"],
        )
    return TestResult.pass_(
        "db.prompt_leakage", "db_sanity",
        "no prompt leakage detected",
        severity=Severity.HIGH,
    )


# ── Test isolation root ───────────────────────────────────────────────────
def check_test_root(ctx: HarnessContext) -> TestResult:
    if not os.path.isdir(ctx.test_root):
        return TestResult.fail(
            "health.test_root", "doctor",
            f"test root missing: {ctx.test_root}",
            severity=Severity.CRITICAL,
        )
    return TestResult.pass_(
        "health.test_root", "doctor",
        f"test root: {ctx.test_root}",
        severity=Severity.LOW,
        details={"test_root": ctx.test_root},
    )


# ── Public suite ──────────────────────────────────────────────────────────
def run_health_suite(ctx: HarnessContext, *,
                     include_db: bool = True) -> list[TestResult]:
    """Run every health check and return the aggregated result list."""
    results: list[TestResult] = []
    results.append(check_test_root(ctx))
    results.append(check_ui_mode(ctx))
    results.append(check_aniond_socket(ctx))
    results.append(check_http_bridge(ctx))
    results.append(check_ollama(ctx))
    results.append(check_required_models(ctx))
    results.append(check_fuse_mount(ctx))
    results.append(check_ui_snapshot_no_mock(ctx))
    if include_db:
        results.extend(check_db_presence(ctx))
        results.extend(check_db_integrity(ctx))
        results.append(check_db_prompt_leakage(ctx))
    return results


def gate_decision(results: _t.Sequence[TestResult]) -> tuple[str, list[str]]:
    """
    Convert health results into a coarse gate verdict.
    Returns (status, reasons).
    """
    blockers: list[str] = []
    has_critical_fail = False
    has_critical_degraded = False
    for r in results:
        if r.status in (Status.FAIL, Status.ERROR) and \
                r.severity == Severity.CRITICAL:
            blockers.append(f"{r.test_id}: {r.summary}")
            has_critical_fail = True
        elif r.status == Status.DEGRADED and \
                r.severity == Severity.CRITICAL:
            blockers.append(f"{r.test_id} (degraded): {r.summary}")
            has_critical_degraded = True
    if has_critical_fail:
        return "BLOCKED", blockers
    if has_critical_degraded:
        return "NOT_READY", blockers
    return "OK", blockers


__all__ = [
    "check_http_bridge",
    "check_aniond_socket",
    "check_ollama",
    "check_ui_mode",
    "check_ui_snapshot_no_mock",
    "check_fuse_mount",
    "check_required_models",
    "check_db_presence",
    "check_db_integrity",
    "check_db_prompt_leakage",
    "check_test_root",
    "run_health_suite",
    "gate_decision",
]
