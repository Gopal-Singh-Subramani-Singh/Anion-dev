#!/usr/bin/env python3
"""
manual_phaseK_validation.py — Phase K: Manual Validation Script

Run this to verify Phase K subsystems on a live system.
Tests real AT-SPI availability, resource state, snapshot workflows,
and end-to-end intent routing with live data.

Usage:
    python3 manual_phaseK_validation.py
"""

import json
import os
import shutil
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "system"))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "system", "assistant"))

PASS = "\033[92m✓\033[0m"
FAIL = "\033[91m✗\033[0m"
WARN = "\033[93m⚠\033[0m"
INFO = "\033[94mℹ\033[0m"
BOLD = "\033[1m"
RESET = "\033[0m"

results = {"pass": 0, "fail": 0, "warn": 0}


def check(label, condition, detail=""):
    if condition:
        results["pass"] += 1
        print(f"  {PASS} {label}")
    else:
        results["fail"] += 1
        print(f"  {FAIL} {label}")
    if detail:
        print(f"      {detail}")


def warn(label, detail=""):
    results["warn"] += 1
    print(f"  {WARN} {label}")
    if detail:
        print(f"      {detail}")


def info(label, detail=""):
    print(f"  {INFO} {label}")
    if detail:
        print(f"      {detail}")


def section(title):
    print(f"\n{BOLD}━━━ {title} ━━━{RESET}")


# ── 1. Module Imports ──

section("Module Imports")
try:
    from anion_deep_context import DeepContextEngine, compress_deep_context
    check("anion_deep_context imports", True)
except Exception as e:
    check("anion_deep_context imports", False, str(e))

try:
    from anion_resource_control import (
        ResourceMonitor, ResourcePolicyEngine, CgroupController,
        ActivePolicyTracker, _is_protected
    )
    check("anion_resource_control imports", True)
except Exception as e:
    check("anion_resource_control imports", False, str(e))

try:
    from anion_time_travel import TimeTravelEngine, ensure_snapshot_tables
    check("anion_time_travel imports", True)
except Exception as e:
    check("anion_time_travel imports", False, str(e))

try:
    from assistant.triage_suggestions import TriageSuggestionEngine
    from assistant.context_visibility import ContextVisibilityEngine
    from assistant.resource_policy import ResourcePolicyAssistant
    from assistant.recovery_assistant import RecoveryAssistant
    check("assistant modules import", True)
except Exception as e:
    check("assistant modules import", False, str(e))

try:
    from assistant.request_router import classify_request, RequestRouter, RequestClass
    check("request_router Phase K classes", True)
    check("TRIAGE_INTENT class exists", hasattr(RequestClass, "TRIAGE_INTENT"))
    check("DEEP_CONTEXT_QUERY class exists", hasattr(RequestClass, "DEEP_CONTEXT_QUERY"))
    check("RESOURCE_CONTROL_INTENT class exists", hasattr(RequestClass, "RESOURCE_CONTROL_INTENT"))
    check("TIME_TRAVEL_INTENT class exists", hasattr(RequestClass, "TIME_TRAVEL_INTENT"))
except Exception as e:
    check("request_router Phase K classes", False, str(e))


# ── 2. Deep Context ──

section("Deep Context Engine")
try:
    dc = DeepContextEngine()
    check("DeepContextEngine init", True)

    settings = dc.settings
    check("Settings loaded", settings.get("deep_context_enabled") is not None)
    check("OCR disabled by default", not settings.get("ocr_enabled", True))
    check("Excluded apps configured", len(settings.get("excluded_apps", [])) > 0)
    info("Excluded apps", ", ".join(settings.get("excluded_apps", [])[:5]))

    # AT-SPI availability
    from anion_deep_context import ATSPIProvider
    atspi = ATSPIProvider()
    if atspi.is_available():
        check("AT-SPI2 available", True)
        ctx = atspi.get_focused_app()
        check("Focused app detected", ctx.get("available", False),
              f"App: {ctx.get('app', '?')}")
    else:
        warn("AT-SPI2 not available", "Headless environment or no accessibility service")

    # Privacy
    check("KeePassXC excluded", dc._is_excluded_app("KeePassXC"))
    check("Firefox NOT excluded", not dc._is_excluded_app("Firefox"))

    # Context card
    card = dc.build_context_card()
    check("Context card generated", isinstance(card, dict))
    info("Card", json.dumps(card, indent=2)[:200])

    # Prompt context
    prompt = dc.get_prompt_context()
    check("Prompt context is string", isinstance(prompt, str))

except Exception as e:
    check("Deep context engine", False, str(e))


# ── 3. Resource Control ──

section("Resource Control")
try:
    from anion_ct import EventLogger
    logger = EventLogger()
    monitor = ResourceMonitor(logger)

    snap = monitor.snapshot()
    check("Resource snapshot", snap.get("cpu_percent", -1) >= 0)
    info("CPU", f"{snap['cpu_percent']:.1f}%")
    info("Memory", f"{snap['memory_percent']:.1f}% ({snap['memory_used_mb']}MB / {snap['memory_total_mb']}MB)")
    info("Load", str(snap.get("load_avg", [])))

    # Top processes
    top = monitor.top_processes(5)
    check("Top processes", len(top) > 0)
    for p in top[:3]:
        info("  Process", f"{p['name']} (PID {p['pid']}) CPU={p['cpu_percent']}% {'🛡️' if p['protected'] else ''}")

    # Pressure detection
    pressure = monitor.detect_pressure()
    if pressure:
        warn("System under pressure", pressure.get("severity", ""))
    else:
        check("System nominal", True)

    # Protected process checks
    check("systemd protected", _is_protected("systemd"))
    check("aniond protected", _is_protected("aniond"))
    check("firefox NOT protected", not _is_protected("firefox"))

    # Cgroup controller
    cgroup = CgroupController(logger)
    check("Cgroup controller init", True)
    check("Cgroup v2 available", cgroup.is_available(),
          "/sys/fs/cgroup/cgroup.controllers present" if cgroup.is_available() else "Not available")

    # Policy tracker
    tracker = ActivePolicyTracker(logger)
    check("Policy tracker init", True)
    check("No active policies", len(tracker.list_active()) == 0)

except Exception as e:
    check("Resource control", False, str(e))


# ── 4. Time Travel ──

section("Time Travel Engine")
try:
    from anion_ct import EventLogger
    logger = EventLogger()
    ensure_snapshot_tables(logger)
    tt = TimeTravelEngine(logger)

    # Backend detection
    backend = tt.detect_backend(os.path.expanduser("~"))
    check("Backend detection", backend in ("btrfs", "zfs", "file_copy"))
    info("Backend", backend)

    # Create test directory and snapshot
    test_dir = tempfile.mkdtemp(prefix="anion_phaseK_val_")
    test_file = os.path.join(test_dir, "test.txt")
    with open(test_file, "w") as f:
        f.write("Phase K validation content")

    result = tt.create_snapshot(
        scope={"scope_type": "file", "paths": [test_file], "trigger": "validation"},
        label="phaseK-validation",
    )
    check("Snapshot created", result.get("ok", False))
    info("Snapshot ID", result.get("snapshot_id", "?"))
    info("Method", result.get("method", "?"))

    # Modify and diff
    with open(test_file, "w") as f:
        f.write("Modified content")

    diff = tt.diff_snapshot(result["snapshot_id"])
    check("Diff detected changes", diff.get("total_changes", 0) > 0)
    info("Changes", f"{diff.get('total_changes', 0)} files changed")

    # Restore
    restore = tt.restore_snapshot(result["snapshot_id"])
    check("Restore succeeded", restore.get("ok", False))
    check("Safety backup created", restore.get("backup_id") is not None)

    with open(test_file, "r") as f:
        content = f.read()
    check("Content restored correctly", content == "Phase K validation content")

    # List snapshots
    snaps = tt.list_snapshots()
    check("Snapshots listed", len(snaps) > 0)
    info("Total snapshots", str(len(snaps)))

    # Cleanup
    shutil.rmtree(test_dir, ignore_errors=True)

except Exception as e:
    check("Time travel engine", False, str(e))


# ── 5. Intent Classification ──

section("Intent Classification")
try:
    test_cases = [
        ("find duplicates", RequestClass.TRIAGE_INTENT, "find_duplicates"),
        ("clean up downloads", RequestClass.TRIAGE_INTENT, "clean_downloads"),
        ("what do you see", RequestClass.DEEP_CONTEXT_QUERY, "screen_summary"),
        ("what is selected", RequestClass.DEEP_CONTEXT_QUERY, "selected_text"),
        ("focus compute", RequestClass.RESOURCE_CONTROL_INTENT, "focus_compute"),
        ("throttle background apps", RequestClass.RESOURCE_CONTROL_INTENT, "throttle_background"),
        ("take a snapshot", RequestClass.TIME_TRAVEL_INTENT, "create_snapshot"),
        ("list snapshots", RequestClass.TIME_TRAVEL_INTENT, "list_snapshots"),
        ("restore snapshot", RequestClass.TIME_TRAVEL_INTENT, "restore_snapshot"),
        ("what files changed", RequestClass.GROUNDED_SYSTEM, "changed_files"),
        ("continue where i left off", RequestClass.MEMORY_CONTINUITY, "continuity_resume"),
    ]

    for query, expected_class, expected_sub in test_cases:
        cls, sub, method = classify_request(query)
        ok = cls == expected_class and sub == expected_sub
        check(f'"{query}" → {expected_sub}', ok,
              f"Got: {cls}/{sub}" if not ok else "")

except Exception as e:
    check("Intent classification", False, str(e))


# ── 6. Router Integration ──

section("Router Integration")
try:
    dc_engine = DeepContextEngine()
    logger2 = EventLogger()
    ensure_snapshot_tables(logger2)
    tt2 = TimeTravelEngine(logger2)
    recovery = RecoveryAssistant(time_travel_engine=tt2)

    router = RequestRouter(
        deep_context_engine=dc_engine,
        recovery_assistant=recovery,
    )

    # Triage route
    r = router.route("find duplicates", {}, {})
    check("Triage route deterministic", not r.get("needs_llm", True))
    check("Triage route class", r["meta"]["request_class"] == "triage_intent")

    # Deep context route
    r = router.route("what do you see", {}, {})
    check("Deep context route", r["meta"]["request_class"] == "deep_context_query")

    # Time travel route
    r = router.route("list snapshots", {}, {})
    check("Time travel route deterministic", not r.get("needs_llm", True))

    # LLM fallback
    r = router.route("explain quantum computing", {}, {})
    check("Generic query falls through to LLM", r.get("needs_llm", False))

except Exception as e:
    check("Router integration", False, str(e))


# ── 7. DB Tables ──

section("Database Tables")
try:
    from anion_ct import EventLogger
    logger3 = EventLogger()
    with logger3._lock:
        cur = logger3._conn.cursor()

        for table in ["deep_context_events", "resource_policies", "snapshots"]:
            cur.execute(f"SELECT name FROM sqlite_master WHERE type='table' AND name='{table}'")
            check(f"Table '{table}' exists", cur.fetchone() is not None)

except Exception as e:
    check("Database tables", False, str(e))


# ── Summary ──

section("Summary")
total = results["pass"] + results["fail"]
print(f"\n  {PASS} {results['pass']} passed")
if results["fail"]:
    print(f"  {FAIL} {results['fail']} failed")
if results["warn"]:
    print(f"  {WARN} {results['warn']} warnings")
print(f"  Total: {total} checks")

if results["fail"] == 0:
    print(f"\n  {BOLD}✅ Phase K validation PASSED{RESET}")
else:
    print(f"\n  {BOLD}❌ Phase K validation FAILED ({results['fail']} failures){RESET}")

sys.exit(0 if results["fail"] == 0 else 1)
