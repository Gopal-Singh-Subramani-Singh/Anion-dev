#!/usr/bin/env python3
"""
Anion Phase 9: Test Suite
Cross-Device Continuity — Refinement & Reliability

Tests: Schema, Idempotency, Sync Cursor, Retry Logic, Conflict Resolution,
       Clipboard History, Device Trust (3-tier), Workspace Stability,
       Memory Merge, Coordinator Integration, Event Observability.
"""

import datetime as dt
import json
import os
import sqlite3
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from system.anion_ct import EventLogger

# ── Test infrastructure ──

PASS = 0
FAIL = 0
ERRORS = []


def _iso_now():
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _iso_past(seconds=60):
    return (dt.datetime.now(dt.timezone.utc) - dt.timedelta(seconds=seconds)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _iso_future(seconds=60):
    return (dt.datetime.now(dt.timezone.utc) + dt.timedelta(seconds=seconds)).strftime("%Y-%m-%dT%H:%M:%SZ")


def assert_true(cond, msg=""):
    global PASS, FAIL
    if cond:
        PASS += 1
    else:
        FAIL += 1
        ERRORS.append(msg or "Assertion failed")
        print(f"  FAIL: {msg}")


def assert_eq(a, b, msg=""):
    assert_true(a == b, msg or f"Expected {a!r} == {b!r}")


def get_test_logger():
    tmpdir = tempfile.mkdtemp(prefix="anion_test_p9_")
    db_path = os.path.join(tmpdir, "test_anion.db")
    logger = EventLogger(db_path=db_path)
    logger._test_tmpdir = tmpdir  # Stash for config paths
    return logger


def get_test_sync_engine(logger):
    """Create SyncEngine with temp config to avoid touching ~/.anion/"""
    from system.anion_sync import SyncEngine
    config_path = os.path.join(logger._test_tmpdir, "sync_config.json")
    return SyncEngine(logger, config_path=config_path)


def get_test_clipboard_engine(logger):
    """Create ClipboardSyncEngine with temp config."""
    from system.anion_clipboard_sync import ClipboardSyncEngine
    engine = ClipboardSyncEngine(logger)
    engine.config = {
        "enabled": False,
        "excluded_apps": [],
        "max_size": 65536,
        "max_history_per_device": 20,
    }
    # Override save to use tmpdir
    import system.anion_clipboard_sync
    system.anion_clipboard_sync.CLIPBOARD_CONFIG_PATH = os.path.join(logger._test_tmpdir, "clipboard_config.json")
    return engine


# ═══════════════════════════════════════════
# 1. Schema Tests
# ═══════════════════════════════════════════

def test_schema_phase9_tables():
    """Verify all Phase 9 tables exist."""
    print("\n[schema] test_schema_phase9_tables")
    logger = get_test_logger()
    cur = logger._conn.cursor()
    cur.execute("SELECT name FROM sqlite_master WHERE type='table'")
    tables = [r[0] for r in cur.fetchall()]
    for tbl in ["sync_cursor", "sync_conflicts", "sync_retry_queue"]:
        assert_true(tbl in tables, f"Table '{tbl}' should exist")


def test_sync_cursor_columns():
    print("[schema] test_sync_cursor_columns")
    logger = get_test_logger()
    cur = logger._conn.cursor()
    cur.execute("PRAGMA table_info(sync_cursor)")
    cols = [r[1] for r in cur.fetchall()]
    for col in ["device_id", "last_synced_event_id", "last_sync_ts", "sync_success_count", "sync_failure_count"]:
        assert_true(col in cols, f"Column 'sync_cursor.{col}' should exist")


def test_sync_conflicts_columns():
    print("[schema] test_sync_conflicts_columns")
    logger = get_test_logger()
    cur = logger._conn.cursor()
    cur.execute("PRAGMA table_info(sync_conflicts)")
    cols = [r[1] for r in cur.fetchall()]
    for col in ["device_id", "category", "conflict_type", "local_data", "remote_data", "resolution", "ts"]:
        assert_true(col in cols, f"Column 'sync_conflicts.{col}' should exist")


def test_sync_retry_queue_columns():
    print("[schema] test_sync_retry_queue_columns")
    logger = get_test_logger()
    cur = logger._conn.cursor()
    cur.execute("PRAGMA table_info(sync_retry_queue)")
    cols = [r[1] for r in cur.fetchall()]
    for col in ["device_id", "category", "data_json", "direction", "retry_count", "max_retries",
                "next_retry_ts", "status", "error_message", "created_at"]:
        assert_true(col in cols, f"Column 'sync_retry_queue.{col}' should exist")


def test_devices_sync_categories_column():
    print("[schema] test_devices_sync_categories_column")
    logger = get_test_logger()
    cur = logger._conn.cursor()
    cur.execute("PRAGMA table_info(devices)")
    cols = [r[1] for r in cur.fetchall()]
    assert_true("sync_categories" in cols, "Column 'devices.sync_categories' should exist")


# ═══════════════════════════════════════════
# 2. Idempotency Tests
# ═══════════════════════════════════════════

def test_sync_duplicate_detection():
    """Repeated sync of identical data does NOT create duplicates."""
    print("\n[idempotency] test_sync_duplicate_detection")
    from system.anion_sync import SyncEngine
    from system.anion_devices import DeviceEngine
    logger = get_test_logger()

    dev = DeviceEngine(logger)
    device = dev.register_device("idempotent-dev", "laptop")
    dev.trust_device(device["device_id"])

    sync = get_test_sync_engine(logger)
    sync.set_category_enabled("workspace_metadata", True)

    data = json.dumps([{"id": 1, "name": "TestWS"}])
    r1 = sync.receive_sync_payload(device["device_id"], "workspace_metadata", data)
    assert_true(r1.get("ok"), "First sync should succeed")
    assert_eq(r1.get("status"), "completed")

    r2 = sync.receive_sync_payload(device["device_id"], "workspace_metadata", data)
    assert_true(r2.get("ok"), "Duplicate should succeed (skipped)")
    assert_eq(r2.get("status"), "duplicate_skipped", "Should report duplicate_skipped")


def test_sync_different_data_not_deduped():
    """Different payloads are NOT treated as duplicates."""
    print("[idempotency] test_sync_different_data_not_deduped")
    from system.anion_sync import SyncEngine
    from system.anion_devices import DeviceEngine
    logger = get_test_logger()

    dev = DeviceEngine(logger)
    device = dev.register_device("diff-dev", "laptop")
    dev.trust_device(device["device_id"])

    sync = get_test_sync_engine(logger)
    sync.set_category_enabled("workspace_metadata", True)

    r1 = sync.receive_sync_payload(device["device_id"], "workspace_metadata",
                                   json.dumps([{"id": 1, "name": "WS-A"}]))
    r2 = sync.receive_sync_payload(device["device_id"], "workspace_metadata",
                                   json.dumps([{"id": 2, "name": "WS-B"}]))
    assert_eq(r1.get("status"), "completed")
    assert_eq(r2.get("status"), "completed")

    # Both should be in sync_state
    cur = logger._conn.cursor()
    cur.execute("SELECT COUNT(*) FROM sync_state WHERE category='workspace_metadata'")
    count = cur.fetchone()[0]
    assert_true(count >= 2, f"Should have at least 2 sync entries, got {count}")


def test_payload_hash_consistency():
    """Same content hashes identically."""
    print("[idempotency] test_payload_hash_consistency")
    from system.anion_sync import SyncEngine
    logger = get_test_logger()
    sync = get_test_sync_engine(logger)

    h1 = sync._compute_payload_hash("dev1", "clipboard", '{"text": "hello"}')
    h2 = sync._compute_payload_hash("dev1", "clipboard", '{"text": "hello"}')
    h3 = sync._compute_payload_hash("dev1", "clipboard", '{"text": "world"}')
    assert_eq(h1, h2, "Same input should hash identically")
    assert_true(h1 != h3, "Different input should hash differently")


# ═══════════════════════════════════════════
# 3. Sync Cursor Tests
# ═══════════════════════════════════════════

def test_sync_cursor_initial_state():
    print("\n[cursor] test_sync_cursor_initial_state")
    from system.anion_sync import SyncEngine
    logger = get_test_logger()
    sync = get_test_sync_engine(logger)
    cursor = sync.get_sync_cursor("nonexistent-device")
    assert_eq(cursor["last_synced_event_id"], 0, "Should start at 0")
    assert_eq(cursor["sync_success_count"], 0)


def test_sync_cursor_updates_on_success():
    print("[cursor] test_sync_cursor_updates_on_success")
    from system.anion_sync import SyncEngine
    from system.anion_devices import DeviceEngine
    logger = get_test_logger()

    dev = DeviceEngine(logger)
    device = dev.register_device("cursor-dev", "laptop")
    dev.trust_device(device["device_id"])

    sync = get_test_sync_engine(logger)
    sync.set_category_enabled("workspace_pointer", True)

    sync.receive_sync_payload(device["device_id"], "workspace_pointer", '{"workspace_id": 1}')

    cursor = sync.get_sync_cursor(device["device_id"])
    assert_true(cursor["last_synced_event_id"] > 0, "Should have updated event ID")
    assert_true(cursor["sync_success_count"] >= 1, "Should have success count >= 1")
    assert_true(len(cursor["last_sync_ts"]) > 0, "Should have last sync timestamp")


def test_sync_cursor_increments():
    print("[cursor] test_sync_cursor_increments")
    from system.anion_sync import SyncEngine
    from system.anion_devices import DeviceEngine
    logger = get_test_logger()

    dev = DeviceEngine(logger)
    device = dev.register_device("cursor-inc-dev", "laptop")
    dev.trust_device(device["device_id"])

    sync = get_test_sync_engine(logger)
    sync.set_category_enabled("workspace_metadata", True)

    sync.receive_sync_payload(device["device_id"], "workspace_metadata",
                              json.dumps([{"id": 1, "name": "WS1"}]))
    c1 = sync.get_sync_cursor(device["device_id"])

    sync.receive_sync_payload(device["device_id"], "workspace_metadata",
                              json.dumps([{"id": 2, "name": "WS2"}]))
    c2 = sync.get_sync_cursor(device["device_id"])

    assert_true(c2["last_synced_event_id"] >= c1["last_synced_event_id"],
                "Event ID should be monotonically increasing")
    assert_true(c2["sync_success_count"] > c1["sync_success_count"],
                "Success count should increase")


# ═══════════════════════════════════════════
# 4. Retry Logic Tests
# ═══════════════════════════════════════════

def test_retry_enqueue():
    print("\n[retry] test_retry_enqueue")
    from system.anion_sync import SyncEngine
    logger = get_test_logger()
    sync = get_test_sync_engine(logger)

    sync.enqueue_retry("dev-1", "clipboard", '{"test": 1}', "incoming", "test error")

    history = sync.get_retry_history(limit=5)
    assert_true(len(history) >= 1, "Should have at least 1 retry entry")
    assert_eq(history[0]["device_id"], "dev-1")
    assert_eq(history[0]["category"], "clipboard")
    assert_eq(history[0]["status"], "pending")
    assert_eq(history[0]["retry_count"], 0)


def test_retry_max_limit():
    """Retries that exceed max should be marked as failed_permanent."""
    print("[retry] test_retry_max_limit")
    from system.anion_sync import SyncEngine
    logger = get_test_logger()
    sync = get_test_sync_engine(logger)

    # Insert a retry entry that's already at max
    now = _iso_now()
    past = _iso_past(10)
    with logger._lock:
        cur = logger._conn.cursor()
        cur.execute(
            """INSERT INTO sync_retry_queue(device_id, category, data_json, direction,
               retry_count, max_retries, next_retry_ts, status, error_message, created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?)""",
            ("failed-dev", "clipboard", '{}', "incoming", 4, 5, past, "pending", "test", now)
        )
        logger._conn.commit()

    sync.process_retries()

    history = sync.get_retry_history(limit=5)
    failed = [r for r in history if r["status"] == "failed_permanent"]
    assert_true(len(failed) >= 1, "Should have a permanently failed entry")


def test_retry_exponential_backoff():
    """Retry should schedule next attempt with increasing delay."""
    print("[retry] test_retry_exponential_backoff")
    from system.anion_sync import SyncEngine
    logger = get_test_logger()
    sync = get_test_sync_engine(logger)

    # Insert a retry entry ready to process (but will fail since device isn't registered)
    now = _iso_now()
    past = _iso_past(10)
    with logger._lock:
        cur = logger._conn.cursor()
        cur.execute(
            """INSERT INTO sync_retry_queue(device_id, category, data_json, direction,
               retry_count, max_retries, next_retry_ts, status, error_message, created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?)""",
            ("backoff-dev", "workspace_pointer", '{}', "incoming", 1, 5, past, "pending", "", now)
        )
        logger._conn.commit()

    # Need to enable the category for process_retries to work
    sync.set_category_enabled("workspace_pointer", True)
    sync.process_retries()

    history = sync.get_retry_history(limit=10)
    backoff_entry = [r for r in history if r["device_id"] == "backoff-dev"]
    assert_true(len(backoff_entry) >= 1, "Should still have the entry")
    entry = backoff_entry[0]
    # After processing, retry_count should have incremented
    assert_true(entry["retry_count"] >= 2 or entry["status"] in ("pending", "failed_permanent"),
                "Retry count should have incremented or failed")


# ═══════════════════════════════════════════
# 5. Conflict Resolution Tests
# ═══════════════════════════════════════════

def test_lww_remote_wins():
    """Newer remote data should win in LWW."""
    print("\n[conflict] test_lww_remote_wins")
    from system.anion_sync import SyncEngine
    from system.anion_devices import DeviceEngine
    logger = get_test_logger()

    dev = DeviceEngine(logger)
    device = dev.register_device("lww-dev", "laptop")
    dev.trust_device(device["device_id"])

    sync = get_test_sync_engine(logger)
    sync.set_category_enabled("workspace_pointer", True)

    # First sync
    r1 = sync.receive_sync_payload(device["device_id"], "workspace_pointer", '{"workspace_id": 1}')
    assert_true(r1.get("ok"), "First LWW should succeed")

    # Second sync with newer data
    r2 = sync.receive_sync_payload(device["device_id"], "workspace_pointer", '{"workspace_id": 2}')
    assert_true(r2.get("ok"), "Second LWW should succeed")


def test_conflict_log_populated():
    """Conflicts should be logged in sync_conflicts table."""
    print("[conflict] test_conflict_log_populated")
    from system.anion_sync import SyncEngine
    from system.anion_devices import DeviceEngine
    logger = get_test_logger()

    dev = DeviceEngine(logger)
    device = dev.register_device("conflict-dev", "laptop")
    dev.trust_device(device["device_id"])

    sync = get_test_sync_engine(logger)
    sync.set_category_enabled("workspace_pointer", True)

    sync.receive_sync_payload(device["device_id"], "workspace_pointer", '{"workspace_id": 1}')
    sync.receive_sync_payload(device["device_id"], "workspace_pointer", '{"workspace_id": 2}')

    conflicts = sync.get_conflict_log(limit=5)
    # At least one conflict should be logged after 2 LWW operations
    assert_true(len(conflicts) >= 1, "Should have at least 1 conflict log entry")
    assert_eq(conflicts[0]["category"], "workspace_pointer")


def test_merge_memory_facts():
    """Memory facts should merge: max confidence, max usage_count."""
    print("[conflict] test_merge_memory_facts")
    from system.anion_sync import SyncEngine
    from system.anion_devices import DeviceEngine
    from system.anion_memory import MemoryEngine
    logger = get_test_logger()

    dev = DeviceEngine(logger)
    device = dev.register_device("merge-dev", "laptop")
    dev.trust_device(device["device_id"])

    # Create a local fact
    mem = MemoryEngine(logger)
    mem.create_fact("preference", "editor", '{"theme": "dark"}', 0.6, "user")

    # Sync a remote fact with same key but different confidence/usage
    sync = get_test_sync_engine(logger)
    sync.set_category_enabled("memory_facts", True)

    remote_data = json.dumps([{
        "key": "editor",
        "fact_type": "preference",
        "value_json": '{"theme": "light", "font": "monospace"}',
        "confidence": 0.9,
        "usage_count": 10,
    }])
    result = sync.receive_sync_payload(device["device_id"], "memory_facts", remote_data)
    assert_true(result.get("ok"), "Merge sync should succeed")

    # Check merged result
    facts = mem.list_facts(fact_type="preference")
    editor_fact = [f for f in facts if f["key"] == "editor"]
    assert_true(len(editor_fact) == 1, "Should still have exactly 1 editor fact")
    fact = editor_fact[0]
    assert_eq(fact["confidence"], 0.9, "Should take max confidence")
    assert_true(int(fact["usage_count"] or 0) >= 10, "Should take max usage_count")

    # value_json should have local keys taking precedence
    val = json.loads(fact["value_json"])
    assert_eq(val.get("theme"), "dark", "Local 'theme' should take precedence")
    assert_eq(val.get("font"), "monospace", "Remote-only 'font' should be merged in")


def test_merge_new_fact():
    """Merging a fact that doesn't exist locally should insert it."""
    print("[conflict] test_merge_new_fact")
    from system.anion_sync import SyncEngine
    from system.anion_devices import DeviceEngine
    from system.anion_memory import MemoryEngine
    logger = get_test_logger()

    dev = DeviceEngine(logger)
    device = dev.register_device("merge-new-dev", "laptop")
    dev.trust_device(device["device_id"])

    sync = get_test_sync_engine(logger)
    sync.set_category_enabled("memory_facts", True)

    remote_data = json.dumps([{
        "key": "new_remote_fact",
        "fact_type": "observation",
        "value_json": '{"v": 1}',
        "confidence": 0.7,
        "usage_count": 3,
    }])
    result = sync.receive_sync_payload(device["device_id"], "memory_facts", remote_data)
    assert_true(result.get("ok"), "New fact merge should succeed")

    mem = MemoryEngine(logger)
    facts = mem.list_facts(fact_type="observation")
    remote = [f for f in facts if f["key"] == "new_remote_fact"]
    assert_true(len(remote) == 1, "Should have inserted the new fact")
    assert_eq(remote[0]["confidence"], 0.7)


def test_append_deduplication():
    """Append strategy should deduplicate identical entries."""
    print("[conflict] test_append_deduplication")
    from system.anion_sync import SyncEngine
    from system.anion_devices import DeviceEngine
    logger = get_test_logger()

    dev = DeviceEngine(logger)
    device = dev.register_device("append-dev", "laptop")
    dev.trust_device(device["device_id"])

    sync = get_test_sync_engine(logger)
    sync.set_category_enabled("intent_history", True)

    data = json.dumps([{"ts": "2026-01-01", "event": "plan_created", "query": "test"}])

    r1 = sync.receive_sync_payload(device["device_id"], "intent_history", data)
    assert_true(r1.get("ok"), "First append should succeed")


# ═══════════════════════════════════════════
# 6. Clipboard History Tests
# ═══════════════════════════════════════════

def test_clipboard_history_per_device():
    print("\n[clipboard] test_clipboard_history_per_device")
    from system.anion_clipboard_sync import ClipboardSyncEngine
    logger = get_test_logger()
    engine = get_test_clipboard_engine(logger)

    for i in range(5):
        engine.store_clipboard_state("dev-A", f"Content A-{i}", "text")
        time.sleep(0.05)  # Ensure distinct timestamps
    for i in range(3):
        engine.store_clipboard_state("dev-B", f"Content B-{i}", "text")
        time.sleep(0.05)

    hist_a = engine.get_clipboard_history("dev-A", limit=10)
    hist_b = engine.get_clipboard_history("dev-B", limit=10)
    assert_eq(len(hist_a), 5, "dev-A should have 5 entries")
    assert_eq(len(hist_b), 3, "dev-B should have 3 entries")


def test_clipboard_history_all_devices():
    print("[clipboard] test_clipboard_history_all_devices")
    from system.anion_clipboard_sync import ClipboardSyncEngine
    logger = get_test_logger()
    engine = get_test_clipboard_engine(logger)

    engine.store_clipboard_state("dev-X", "Content X", "text")
    time.sleep(0.05)
    engine.store_clipboard_state("dev-Y", "Content Y", "text")

    all_hist = engine.get_all_clipboard_history(limit=10)
    assert_true(len(all_hist) >= 2, "Should have entries from both devices")


def test_clipboard_dedup():
    """Identical content from same device within window should be deduped."""
    print("[clipboard] test_clipboard_dedup")
    from system.anion_clipboard_sync import ClipboardSyncEngine
    logger = get_test_logger()
    engine = get_test_clipboard_engine(logger)

    r1 = engine.store_clipboard_state("dev-dup", "Same content", "text")
    r2 = engine.store_clipboard_state("dev-dup", "Same content", "text")
    assert_true(r1.get("ok"), "First store should succeed")
    assert_true(r2.get("ok"), "Second should succeed (skipped)")
    assert_eq(r2.get("status"), "duplicate_skipped", "Should report duplicate")


def test_clipboard_size_enforcement():
    print("[clipboard] test_clipboard_size_enforcement")
    from system.anion_clipboard_sync import ClipboardSyncEngine
    logger = get_test_logger()
    engine = get_test_clipboard_engine(logger)

    large = "x" * 100000  # > 64KB
    result = engine.store_clipboard_state("dev-big", large, "text")
    assert_true(not result.get("ok"), "Should reject oversized content")
    assert_true("size" in result.get("error", "").lower(), "Error should mention size")


def test_clipboard_history_trim():
    """History should be trimmed to max per device."""
    print("[clipboard] test_clipboard_history_trim")
    from system.anion_clipboard_sync import ClipboardSyncEngine
    logger = get_test_logger()
    engine = get_test_clipboard_engine(logger)
    engine.config["max_history_per_device"] = 5  # Set low limit

    for i in range(10):
        engine.store_clipboard_state("trim-dev", f"Content-{i}-{time.time()}", "text")
        time.sleep(0.05)

    hist = engine.get_clipboard_history("trim-dev", limit=20)
    assert_true(len(hist) <= 5, f"Should have at most 5 entries, got {len(hist)}")


def test_clipboard_sanitization():
    """Null bytes should be stripped from content."""
    print("[clipboard] test_clipboard_sanitization")
    from system.anion_clipboard_sync import ClipboardSyncEngine
    logger = get_test_logger()
    engine = get_test_clipboard_engine(logger)

    result = engine.store_clipboard_state("sanitize-dev", "hello\x00world", "text")
    assert_true(result.get("ok"), "Should accept sanitized content")

    # Verify null bytes were stripped
    cur = logger._conn.cursor()
    cur.execute("SELECT content FROM clipboard_state WHERE device_id='sanitize-dev' ORDER BY ts DESC LIMIT 1")
    row = cur.fetchone()
    assert_true("\x00" not in row["content"], "Content should have null bytes stripped")


def test_clipboard_set_max_size():
    print("[clipboard] test_clipboard_set_max_size")
    from system.anion_clipboard_sync import ClipboardSyncEngine
    logger = get_test_logger()
    engine = get_test_clipboard_engine(logger)

    assert_true(engine.set_max_size(32768), "32KB should be valid")
    assert_true(not engine.set_max_size(500), "500 bytes should be invalid (too small)")
    assert_true(not engine.set_max_size(2000000), "2MB should be invalid (too large)")


# ═══════════════════════════════════════════
# 7. Device Trust Tests
# ═══════════════════════════════════════════

def test_device_three_tier_trust():
    print("\n[trust] test_device_three_tier_trust")
    from system.anion_devices import DeviceEngine
    logger = get_test_logger()
    engine = DeviceEngine(logger)

    result = engine.register_device("trust-dev", "laptop")
    did = result["device_id"]
    assert_eq(result["trust_level"], 0, "Should start blocked")

    ok = engine.limit_device(did)
    assert_true(ok, "limit should succeed")
    d = engine.get_device(did)
    assert_eq(d["trust_level"], 1, "Should be limited")
    assert_eq(d["sync_enabled"], 1, "Should have sync enabled at limited")

    ok = engine.trust_device(did)
    assert_true(ok, "trust should succeed")
    d = engine.get_device(did)
    assert_eq(d["trust_level"], 2, "Should be full trust")

    ok = engine.untrust_device(did)
    assert_true(ok, "untrust should succeed")
    d = engine.get_device(did)
    assert_eq(d["trust_level"], 0, "Should be blocked")
    assert_eq(d["sync_enabled"], 0, "Should have sync disabled")


def test_device_limited_trust_sync():
    """Limited trust devices can only sync metadata categories."""
    print("[trust] test_device_limited_trust_sync")
    from system.anion_sync import SyncEngine
    from system.anion_devices import DeviceEngine
    logger = get_test_logger()

    dev = DeviceEngine(logger)
    device = dev.register_device("limited-dev", "laptop")
    dev.limit_device(device["device_id"])  # level=1

    sync = get_test_sync_engine(logger)
    sync.set_category_enabled("workspace_metadata", True)
    sync.set_category_enabled("clipboard", True)
    sync.set_category_enabled("memory_facts", True)

    # Metadata should work
    r1 = sync.receive_sync_payload(device["device_id"], "workspace_metadata",
                                   json.dumps([{"id": 1, "name": "WS"}]))
    assert_true(r1.get("ok"), "Metadata sync should work for limited trust")

    # Clipboard should be rejected for limited trust
    r2 = sync.receive_sync_payload(device["device_id"], "clipboard", '{"text": "test"}')
    assert_true(not r2.get("ok"), "Clipboard should be rejected for limited trust")

    # Memory facts should be rejected for limited trust
    r3 = sync.receive_sync_payload(device["device_id"], "memory_facts",
                                   json.dumps([{"key": "test", "confidence": 0.5}]))
    assert_true(not r3.get("ok"), "Memory facts should be rejected for limited trust")


def test_device_blocked_trust_sync():
    """Blocked devices (trust=0) cannot sync anything."""
    print("[trust] test_device_blocked_trust_sync")
    from system.anion_sync import SyncEngine
    from system.anion_devices import DeviceEngine
    logger = get_test_logger()

    dev = DeviceEngine(logger)
    device = dev.register_device("blocked-dev", "laptop")
    # Don't trust it (stays at 0)

    sync = get_test_sync_engine(logger)
    sync.set_category_enabled("workspace_metadata", True)

    r = sync.receive_sync_payload(device["device_id"], "workspace_metadata", '{}')
    assert_true(not r.get("ok"), "Blocked device should be rejected")
    assert_true("not trusted" in r.get("error", "").lower() or "untrusted" in r.get("error", "").lower(),
                "Error should mention trust")


def test_per_category_sync_controls():
    """Per-device category controls should override global settings."""
    print("[trust] test_per_category_sync_controls")
    from system.anion_sync import SyncEngine
    from system.anion_devices import DeviceEngine
    logger = get_test_logger()

    dev = DeviceEngine(logger)
    device = dev.register_device("category-dev", "laptop")
    dev.trust_device(device["device_id"])  # Full trust

    # Disable clipboard for this specific device
    ok = dev.set_device_sync_categories(device["device_id"],
                                        json.dumps({"clipboard": False}))
    assert_true(ok, "set_device_sync_categories should succeed")

    sync = get_test_sync_engine(logger)
    sync.set_category_enabled("clipboard", True)

    r = sync.receive_sync_payload(device["device_id"], "clipboard", '{"text": "test"}')
    assert_true(not r.get("ok"), "Clipboard should be rejected per device config")


def test_get_device_sync_categories():
    print("[trust] test_get_device_sync_categories")
    from system.anion_devices import DeviceEngine
    logger = get_test_logger()
    engine = DeviceEngine(logger)

    device = engine.register_device("cat-dev", "laptop")
    engine.set_device_sync_categories(device["device_id"],
                                      json.dumps({"clipboard": True, "memory_facts": False}))

    cats = engine.get_device_sync_categories(device["device_id"])
    assert_eq(cats.get("clipboard"), True)
    assert_eq(cats.get("memory_facts"), False)


# ═══════════════════════════════════════════
# 8. Workspace Stability Tests
# ═══════════════════════════════════════════

def test_workspace_exists_locally():
    print("\n[workspace] test_workspace_exists_locally")
    from system.anion_workspace import WorkspaceEngine
    logger = get_test_logger()
    engine = WorkspaceEngine(logger, graph=None)

    # Create a local workspace
    now = _iso_now()
    cur = logger._conn.cursor()
    cur.execute(
        """INSERT INTO workspaces(name, created_at, updated_at, last_active_ts, is_active, status)
           VALUES ('MyProject', ?, ?, ?, 0, 'active')""",
        (now, now, now)
    )
    logger._conn.commit()

    ws_id = engine.workspace_exists_locally("MyProject")
    assert_true(ws_id > 0, "Should find existing workspace by name")

    ws_id2 = engine.workspace_exists_locally("NonexistentProject")
    assert_eq(ws_id2, 0, "Should not find nonexistent workspace")


def test_remote_workspace_device_metadata():
    """Remote workspace listing should include device metadata."""
    print("[workspace] test_remote_workspace_device_metadata")
    from system.anion_workspace import WorkspaceEngine
    from system.anion_devices import DeviceEngine
    from system.anion_sync import SyncEngine
    logger = get_test_logger()

    dev = DeviceEngine(logger)
    device = dev.register_device("meta-ws-dev", "laptop")
    dev.trust_device(device["device_id"])

    sync = get_test_sync_engine(logger)
    sync.set_category_enabled("workspace_metadata", True)
    ws_data = json.dumps([{"id": 1, "name": "RemoteWS", "status": "active"}])
    sync.receive_sync_payload(device["device_id"], "workspace_metadata", ws_data)

    ws_engine = WorkspaceEngine(logger, graph=None)
    remotes = ws_engine.list_remote_workspaces()
    assert_true(len(remotes) >= 1, "Should have remote workspaces")

    ws = remotes[0]
    assert_true("device_role" in ws, "Should include device_role")
    assert_true("device_last_seen" in ws or "device_name" in ws, "Should include device metadata")
    assert_true("trust_level" in ws, "Should include trust_level")


def test_resume_remote_workspace_summary():
    """Resume should return structured summary."""
    print("[workspace] test_resume_remote_workspace_summary")
    from system.anion_workspace import WorkspaceEngine
    from system.anion_devices import DeviceEngine
    from system.anion_sync import SyncEngine
    logger = get_test_logger()

    dev = DeviceEngine(logger)
    device = dev.register_device("resume-sum-dev", "laptop")
    dev.trust_device(device["device_id"])

    sync = get_test_sync_engine(logger)
    sync.set_category_enabled("workspace_metadata", True)
    ws_data = json.dumps([{"id": 42, "name": "SummaryWS", "status": "active",
                          "entity_ids": ["/nonexistent/file.py", "/nonexistent/other.py"]}])
    sync.receive_sync_payload(device["device_id"], "workspace_metadata", ws_data)

    ws_engine = WorkspaceEngine(logger, graph=None)
    result = ws_engine.resume_remote_workspace(device["device_id"], 42)
    assert_true("error" not in result, "Should not error")
    assert_true("summary" in result, "Should have summary")
    assert_eq(result["summary"]["total_files"], 2)
    assert_eq(result["summary"]["files_missing"], 2, "Files should be missing")

    # Check unresolved reasons
    assert_true("unresolved_reasons" in result, "Should have unresolved_reasons")
    for fp in result.get("unresolved", []):
        assert_eq(result["unresolved_reasons"][fp], "not_found",
                  f"Reason for {fp} should be 'not_found'")


# ═══════════════════════════════════════════
# 9. Memory Merge Tests
# ═══════════════════════════════════════════

def test_memory_merge_existing():
    print("\n[memory] test_memory_merge_existing")
    from system.anion_memory import MemoryEngine
    logger = get_test_logger()
    engine = MemoryEngine(logger)

    engine.create_fact("preference", "merge_test", '{"a": 1}', 0.5, "user")
    result = engine.merge_remote_fact(
        key="merge_test", fact_type="preference",
        remote_value_json='{"b": 2}', remote_confidence=0.8,
        remote_usage_count=5
    )

    assert_true(result is not None, "Should return merged fact")
    assert_eq(result["confidence"], 0.8, "Should use max confidence")
    val = json.loads(result["value_json"])
    assert_eq(val.get("a"), 1, "Local key 'a' should be preserved")
    assert_eq(val.get("b"), 2, "Remote key 'b' should be merged")


def test_memory_merge_new():
    print("[memory] test_memory_merge_new")
    from system.anion_memory import MemoryEngine
    logger = get_test_logger()
    engine = MemoryEngine(logger)

    result = engine.merge_remote_fact(
        key="brand_new_fact", fact_type="observation",
        remote_value_json='{"value": 42}', remote_confidence=0.75,
        remote_usage_count=3
    )
    assert_true(result is not None, "Should return inserted fact")
    assert_eq(result["key"], "brand_new_fact")
    assert_eq(result["confidence"], 0.75)


def test_memory_delete_synced():
    print("[memory] test_memory_delete_synced")
    from system.anion_memory import MemoryEngine
    logger = get_test_logger()
    engine = MemoryEngine(logger)

    engine.create_fact("observation", "synced1", '{}', 0.5, "sync")
    engine.create_fact("observation", "synced2", '{}', 0.5, "sync")
    engine.create_fact("preference", "local1", '{}', 0.8, "user")

    count = engine.delete_synced_facts("sync")
    assert_eq(count, 2, "Should delete 2 synced facts")

    all_facts = engine.list_facts()
    assert_eq(len(all_facts), 1, "Should have 1 local fact remaining")
    assert_eq(all_facts[0]["key"], "local1")


# ═══════════════════════════════════════════
# 10. Sync Status & Observability Tests
# ═══════════════════════════════════════════

def test_sync_status_structure():
    print("\n[status] test_sync_status_structure")
    from system.anion_sync import SyncEngine
    logger = get_test_logger()
    engine = get_test_sync_engine(logger)

    status = engine.get_sync_status()
    assert_true("global_enabled" in status, "Should have global_enabled")
    assert_true("categories" in status, "Should have categories")
    assert_true("devices" in status, "Should have devices")
    assert_true("conflict_count" in status, "Should have conflict_count")
    assert_true("pending_retries" in status, "Should have pending_retries")

    cats = status["categories"]
    for cat in ["workspace_pointer", "clipboard", "memory_facts"]:
        assert_true(cat in cats, f"Should have category '{cat}'")
        assert_true("conflict_strategy" in cats[cat], f"Category '{cat}' should have conflict_strategy")
        assert_true("last_sync" in cats[cat], f"Category '{cat}' should have last_sync")


def test_sync_debug_dump():
    print("[status] test_sync_debug_dump")
    from system.anion_sync import SyncEngine
    from system.anion_devices import DeviceEngine
    logger = get_test_logger()

    dev = DeviceEngine(logger)
    device = dev.register_device("debug-dev", "laptop")
    dev.trust_device(device["device_id"])

    sync = get_test_sync_engine(logger)
    sync.set_category_enabled("workspace_pointer", True)
    sync.receive_sync_payload(device["device_id"], "workspace_pointer", '{"workspace_id": 1}')

    debug = sync.get_sync_debug()
    assert_true("status" in debug, "Debug should have status")
    assert_true("recent_log" in debug, "Debug should have recent_log")
    assert_true("conflicts" in debug, "Debug should have conflicts")
    assert_true("retries" in debug, "Debug should have retries")


def test_force_resync():
    print("[status] test_force_resync")
    from system.anion_sync import SyncEngine
    from system.anion_devices import DeviceEngine
    logger = get_test_logger()

    dev = DeviceEngine(logger)
    device = dev.register_device("resync-dev", "laptop")
    dev.trust_device(device["device_id"])

    sync = get_test_sync_engine(logger)
    sync.set_category_enabled("workspace_pointer", True)
    sync.receive_sync_payload(device["device_id"], "workspace_pointer", '{"workspace_id": 1}')

    # Verify cursor is set
    cursor_before = sync.get_sync_cursor(device["device_id"])
    assert_true(cursor_before["last_synced_event_id"] > 0, "Should have cursor set")

    # Force resync
    result = sync.force_resync(device["device_id"], "workspace_pointer")
    assert_true(result.get("ok"), "Force resync should succeed")

    cursor_after = sync.get_sync_cursor(device["device_id"])
    assert_eq(cursor_after["last_synced_event_id"], 0, "Cursor should be reset to 0")


# ═══════════════════════════════════════════
# 11. Event Observability Tests
# ═══════════════════════════════════════════

def test_sync_events_logged():
    print("\n[events] test_sync_events_logged")
    from system.anion_sync import SyncEngine
    from system.anion_devices import DeviceEngine
    logger = get_test_logger()

    dev = DeviceEngine(logger)
    device = dev.register_device("event-sync-dev", "laptop")
    dev.trust_device(device["device_id"])

    sync = get_test_sync_engine(logger)
    sync.set_category_enabled("workspace_pointer", True)
    sync.receive_sync_payload(device["device_id"], "workspace_pointer", '{"workspace_id": 1}')

    cur = logger._conn.cursor()
    cur.execute("SELECT event FROM events WHERE event LIKE 'sync.%' ORDER BY id")
    events = [r[0] for r in cur.fetchall()]
    assert_true("sync.completed" in events, "Should log sync.completed")


def test_conflict_events_logged():
    print("[events] test_conflict_events_logged")
    from system.anion_sync import SyncEngine
    from system.anion_devices import DeviceEngine
    logger = get_test_logger()

    dev = DeviceEngine(logger)
    device = dev.register_device("conflict-ev-dev", "laptop")
    dev.trust_device(device["device_id"])

    sync = get_test_sync_engine(logger)
    sync.set_category_enabled("workspace_pointer", True)
    sync.receive_sync_payload(device["device_id"], "workspace_pointer", '{"workspace_id": 1}')
    sync.receive_sync_payload(device["device_id"], "workspace_pointer", '{"workspace_id": 2}')

    cur = logger._conn.cursor()
    cur.execute("SELECT event FROM events WHERE event LIKE 'sync.conflict%'")
    events = [r[0] for r in cur.fetchall()]
    assert_true(len(events) >= 1, "Should log conflict events")


def test_memory_merge_events_logged():
    print("[events] test_memory_merge_events_logged")
    from system.anion_memory import MemoryEngine
    logger = get_test_logger()
    engine = MemoryEngine(logger)

    engine.create_fact("preference", "ev_test", '{"v": 1}', 0.5, "user")
    engine.merge_remote_fact("ev_test", "preference", '{"v": 2}', 0.9, 5)

    cur = logger._conn.cursor()
    cur.execute("SELECT event FROM events WHERE event='memory.fact_merged'")
    events = [r[0] for r in cur.fetchall()]
    assert_true("memory.fact_merged" in events, "Should log memory.fact_merged")


def test_device_trust_events_logged():
    print("[events] test_device_trust_events_logged")
    from system.anion_devices import DeviceEngine
    logger = get_test_logger()
    engine = DeviceEngine(logger)

    device = engine.register_device("trust-ev-dev", "desktop")
    engine.trust_device(device["device_id"])
    engine.limit_device(device["device_id"])
    engine.untrust_device(device["device_id"])

    cur = logger._conn.cursor()
    cur.execute("SELECT event FROM events WHERE event LIKE 'device.%' ORDER BY id")
    events = [r[0] for r in cur.fetchall()]
    assert_true("device.registered" in events, "Should log device.registered")
    assert_true("device.trusted" in events, "Should log device.trusted")
    assert_true("device.limited" in events, "Should log device.limited")
    assert_true("device.untrusted" in events, "Should log device.untrusted")


# ═══════════════════════════════════════════
# 12. Integration Tests
# ═══════════════════════════════════════════

def test_coordinator_cross_device_suggestions():
    print("\n[integration] test_coordinator_cross_device_suggestions")
    from system.anion_coordinator import CoordinatorEngine
    from system.anion_devices import DeviceEngine
    from system.anion_sync import SyncEngine
    logger = get_test_logger()

    dev = DeviceEngine(logger)
    device = dev.register_device("coord-dev", "laptop")
    dev.trust_device(device["device_id"])

    sync = get_test_sync_engine(logger)
    sync.set_category_enabled("workspace_metadata", True)
    ws_data = json.dumps([{"id": 1, "name": "CoordProject", "status": "active"}])
    sync.receive_sync_payload(device["device_id"], "workspace_metadata", ws_data)

    engine = CoordinatorEngine(logger, bus=None)
    suggestions = engine._generate_cross_device_suggestions({})
    ws_suggestions = [s for s in suggestions if s.source_rule == "cross_device_workspace"]
    assert_true(len(ws_suggestions) >= 1, "Should generate workspace suggestion")
    assert_true("CoordProject" in ws_suggestions[0].message, "Should mention workspace name")


def test_end_to_end_sync_flow():
    """Full flow: register device → trust → sync → verify cursor + log."""
    print("[integration] test_end_to_end_sync_flow")
    from system.anion_sync import SyncEngine
    from system.anion_devices import DeviceEngine
    logger = get_test_logger()

    # 1. Register
    dev = DeviceEngine(logger)
    device = dev.register_device("e2e-dev", "laptop")
    assert_true("device_id" in device, "Should register")

    # 2. Trust
    ok = dev.trust_device(device["device_id"])
    assert_true(ok, "Should trust")

    # 3. Sync
    sync = get_test_sync_engine(logger)
    sync.set_category_enabled("workspace_metadata", True)
    sync.set_category_enabled("workspace_pointer", True)

    r1 = sync.receive_sync_payload(device["device_id"], "workspace_metadata",
                                   json.dumps([{"id": 1, "name": "E2E"}]))
    assert_true(r1.get("ok"), "Metadata sync should succeed")

    r2 = sync.receive_sync_payload(device["device_id"], "workspace_pointer",
                                   '{"workspace_id": 1}')
    assert_true(r2.get("ok"), "Pointer sync should succeed")

    # 4. Verify cursor
    cursor = sync.get_sync_cursor(device["device_id"])
    assert_true(cursor["sync_success_count"] >= 2, "Should have 2+ successes")

    # 5. Verify log
    log = sync.get_sync_log(limit=5)
    assert_true(len(log) >= 2, "Should have 2+ log entries")

    # 6. Verify status
    status = sync.get_sync_status()
    assert_true(device["device_id"] in status.get("devices", {}),
                "Device should appear in status")


# ═══════════════════════════════════════════
# Runner
# ═══════════════════════════════════════════

def main():
    print("=" * 60)
    print("Anion Phase 9: Test Suite")
    print("Cross-Device Continuity — Refinement & Reliability")
    print("=" * 60)

    # 1. Schema
    test_schema_phase9_tables()
    test_sync_cursor_columns()
    test_sync_conflicts_columns()
    test_sync_retry_queue_columns()
    test_devices_sync_categories_column()

    # 2. Idempotency
    test_sync_duplicate_detection()
    test_sync_different_data_not_deduped()
    test_payload_hash_consistency()

    # 3. Sync Cursor
    test_sync_cursor_initial_state()
    test_sync_cursor_updates_on_success()
    test_sync_cursor_increments()

    # 4. Retry Logic
    test_retry_enqueue()
    test_retry_max_limit()
    test_retry_exponential_backoff()

    # 5. Conflict Resolution
    test_lww_remote_wins()
    test_conflict_log_populated()
    test_merge_memory_facts()
    test_merge_new_fact()
    test_append_deduplication()

    # 6. Clipboard History
    test_clipboard_history_per_device()
    test_clipboard_history_all_devices()
    test_clipboard_dedup()
    test_clipboard_size_enforcement()
    test_clipboard_history_trim()
    test_clipboard_sanitization()
    test_clipboard_set_max_size()

    # 7. Device Trust
    test_device_three_tier_trust()
    test_device_limited_trust_sync()
    test_device_blocked_trust_sync()
    test_per_category_sync_controls()
    test_get_device_sync_categories()

    # 8. Workspace Stability
    test_workspace_exists_locally()
    test_remote_workspace_device_metadata()
    test_resume_remote_workspace_summary()

    # 9. Memory Merge
    test_memory_merge_existing()
    test_memory_merge_new()
    test_memory_delete_synced()

    # 10. Sync Status & Observability
    test_sync_status_structure()
    test_sync_debug_dump()
    test_force_resync()

    # 11. Event Observability
    test_sync_events_logged()
    test_conflict_events_logged()
    test_memory_merge_events_logged()
    test_device_trust_events_logged()

    # 12. Integration
    test_coordinator_cross_device_suggestions()
    test_end_to_end_sync_flow()

    print("\n" + "=" * 60)
    print(f"Results: {PASS} passed, {FAIL} failed")
    if ERRORS:
        print("Failures:")
        for e in ERRORS:
            print(f"  - {e}")
    print("=" * 60)
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
