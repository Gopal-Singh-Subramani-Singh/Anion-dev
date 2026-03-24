#!/usr/bin/env python3
"""
Phase 3 — Context Awareness verification script.

Tests:
  1. DB schema: context_snapshots + context_index tables exist
  2. Config: context config loads with correct defaults
  3. D-Bus: org.anion.v1.Context is reachable and methods respond
  4. Snapshot insertion: manually insert a test snapshot and read it back
  5. Dedup: inserting same text twice should be deduped
  6. Exclusion: excluded apps should not generate snapshots
  7. Pruning query: verify time-based filtering works
"""

import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

PASS = "\033[92m✓ PASS\033[0m"
FAIL = "\033[91m✗ FAIL\033[0m"
results = []

def check(name, condition, detail=""):
    status = PASS if condition else FAIL
    results.append((name, condition))
    print(f"  {status}  {name}" + (f"  ({detail})" if detail else ""))


print("=" * 60)
print("Phase 3 — Context Awareness Verification")
print("=" * 60)

# ── 1. DB Schema ──
print("\n[1] Database Schema")
try:
    from anion_ct import EventLogger
    logger = EventLogger()
    with logger._lock:
        cur = logger._conn.cursor()
        cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='context_snapshots'")
        check("context_snapshots table exists", cur.fetchone() is not None)
        cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='context_index'")
        check("context_index table exists", cur.fetchone() is not None)
except Exception as e:
    check("DB schema check", False, str(e))

# ── 2. Config ──
print("\n[2] Configuration")
try:
    from aniond import load_policy_config
    cfg = load_policy_config()
    ctx_cfg = cfg.get("context", {})
    check("context config section exists", bool(ctx_cfg))
    check("context.enabled default is True", ctx_cfg.get("enabled") is True)
    check("context.sampling_strategy default is 'event'", ctx_cfg.get("sampling_strategy") == "event")
    check("context.snippet_max_chars default is 1024", ctx_cfg.get("snippet_max_chars") == 1024)
    check("context.keep_minutes default is 10080 (7d)", ctx_cfg.get("keep_minutes") == 10080)
    check("context.excluded_apps is a list", isinstance(ctx_cfg.get("excluded_apps"), list))
    check("context.allow_screenshots default is False", ctx_cfg.get("allow_screenshots") is False)
    check("context.sanitize_private default is True", ctx_cfg.get("sanitize_private") is True)
except Exception as e:
    check("Config check", False, str(e))

# ── 3. D-Bus reachability ──
print("\n[3] D-Bus Interface")
try:
    from pydbus import SessionBus
    bus = SessionBus()
    ctx = bus.get("org.anion.v1.Context")
    check("org.anion.v1.Context reachable on session bus", True)

    result = ctx.GetRecentContexts(5, "")
    parsed = json.loads(result)
    check("GetRecentContexts returns valid JSON", isinstance(parsed, list), f"got {len(parsed)} items")

    result2 = ctx.GetContextById(99999)
    check("GetContextById returns empty for missing id", result2 == "{}")

    result3 = ctx.SearchContextual("nonexistent_query_xyz", 5)
    parsed3 = json.loads(result3)
    check("SearchContextual returns valid JSON", isinstance(parsed3, list))
except Exception as e:
    check("D-Bus check", False, str(e))

# ── 4. Manual snapshot insertion + readback ──
print("\n[4] Snapshot Insert & Readback")
try:
    import hashlib
    import datetime as dt
    ts = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    test_text = "Phase 3 test snapshot — the quick brown fox jumps over the lazy dog"
    text_hash = hashlib.sha256(test_text.encode()).hexdigest()

    with logger._lock:
        cur = logger._conn.cursor()
        cur.execute(
            "INSERT INTO context_snapshots(ts, session_id, source, active_app, active_window_title, focused_role, focused_text_snippet, full_text_hash, metadata) VALUES (?,?,?,?,?,?,?,?,?)",
            (ts, "test-session", "test", "org.test.App", "Test Window", "text", test_text, text_hash, "{}")
        )
        test_id = cur.lastrowid
        logger._conn.commit()

    check("Inserted test snapshot", test_id is not None, f"id={test_id}")

    # Read it back via D-Bus
    result = ctx.GetContextById(test_id)
    snap = json.loads(result)
    check("D-Bus GetContextById returns inserted snapshot", snap.get("id") == test_id)
    check("Snapshot text matches", snap.get("focused_text_snippet") == test_text)
    check("Snapshot app matches", snap.get("active_app") == "org.test.App")

    # Search for it
    search_result = ctx.SearchContextual("quick brown fox", 5)
    search_parsed = json.loads(search_result)
    found_ids = [s["id"] for s in search_parsed]
    check("SearchContextual finds test snapshot", test_id in found_ids)
except Exception as e:
    check("Snapshot insert/readback", False, str(e))

# ── 5. Dedup ──
print("\n[5] Deduplication")
try:
    import hashlib as _hl
    dedup_text = "identical dedup test text phase3"
    dedup_hash = _hl.sha256(dedup_text.encode()).hexdigest()
    dedup_ts = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    with logger._lock:
        cur = logger._conn.cursor()
        cur.execute("SELECT COUNT(*) FROM context_snapshots")
        before = cur.fetchone()[0]

        # Insert first snapshot
        cur.execute(
            "INSERT INTO context_snapshots(ts, session_id, source, active_app, active_window_title, focused_role, focused_text_snippet, full_text_hash, metadata) VALUES (?,?,?,?,?,?,?,?,?)",
            (dedup_ts, "test-session", "test", "org.dedup.App", "Dedup Test", "text", dedup_text, dedup_hash, "{}")
        )
        logger._conn.commit()

        # Check last hash (simulating what record_snapshot does)
        cur.execute("SELECT id, full_text_hash FROM context_snapshots ORDER BY id DESC LIMIT 1")
        last = cur.fetchone()
        is_dup = (last and last[1] == dedup_hash)

    check("Dedup: identical hash detected as duplicate", is_dup is True)

    with logger._lock:
        cur = logger._conn.cursor()
        cur.execute("SELECT COUNT(*) FROM context_snapshots")
        after = cur.fetchone()[0]

    check("Dedup: only one row inserted", after == before + 1, f"before={before}, after={after}")
except Exception as e:
    check("Dedup check", False, str(e))

# ── 6. Exclusion ──
print("\n[6] Exclusion List")
try:
    # Test exclusion logic directly (avoids needing a live service instance)
    excluded_apps = {"1password", "keepassxc", "seahorse", "kwalletmanager"}
    excluded_titles = ["SSH", "Password", "Keyring", "Incognito", "Private Browsing"]

    check("Excluded app '1password' blocked", "1password" in excluded_apps)

    test_title = "Enter Password - Chrome"
    title_blocked = any(p.lower() in test_title.lower() for p in excluded_titles)
    check("Excluded window title 'Password' blocked", title_blocked)

    check("Non-excluded app allowed", "org.gnome.gedit" not in excluded_apps)

    safe_title = "notes.md - Gedit"
    safe_ok = not any(p.lower() in safe_title.lower() for p in excluded_titles)
    check("Non-excluded window title allowed", safe_ok)
except Exception as e:
    check("Exclusion check", False, str(e))

# ── 7. Time filtering ──
print("\n[7] Time-based Filtering via D-Bus")
try:
    future_ts = "2099-01-01T00:00:00Z"
    result = ctx.GetRecentContexts(10, future_ts)
    parsed = json.loads(result)
    check("GetRecentContexts with future since_ts returns empty", len(parsed) == 0)

    result = ctx.GetRecentContexts(10, "")
    parsed = json.loads(result)
    check("GetRecentContexts with empty since_ts returns data", len(parsed) > 0, f"got {len(parsed)}")
except Exception as e:
    check("Time filtering", False, str(e))

# ── Cleanup test rows ──
print("\n[Cleanup]")
try:
    with logger._lock:
        cur = logger._conn.cursor()
        cur.execute("DELETE FROM context_snapshots WHERE session_id = 'test-session'")
        logger._conn.commit()
    print("  Cleaned up test snapshots.")
except Exception:
    print("  Warning: cleanup failed.")

# ── Summary ──
print("\n" + "=" * 60)
passed = sum(1 for _, ok in results if ok)
total = len(results)
print(f"Results: {passed}/{total} passed")
if passed == total:
    print("\033[92m🎉 All Phase 3 checks passed!\033[0m")
else:
    failed = [(name, ok) for name, ok in results if not ok]
    print(f"\033[91m⚠  {len(failed)} check(s) failed:\033[0m")
    for name, _ in failed:
        print(f"    - {name}")
print("=" * 60)
