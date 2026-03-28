#!/usr/bin/env python3
"""
Anion Phase 7: Test Suite
Cross-Device Continuity & Long-Term Personal Memory

Tests: Schema, Devices, Memory, Sync, Clipboard, Workspace Extensions,
       Coordinator Integration.
"""

import datetime as dt
import json
import os
import sqlite3
import sys
import tempfile
import uuid

# Ensure local imports work
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from anion_ct import EventLogger

# ── Test infrastructure ──

PASS = 0
FAIL = 0
ERRORS = []


def _iso_now():
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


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
    """Create an EventLogger with a temp database."""
    tmpdir = tempfile.mkdtemp(prefix="anion_test_p7_")
    db_path = os.path.join(tmpdir, "test_anion.db")
    return EventLogger(db_path=db_path)


# ═══════════════════════════════════════════
# 1. Schema Tests
# ═══════════════════════════════════════════

def test_schema_phase7_tables():
    """Verify all Phase 7 tables exist."""
    print("\n[schema] test_schema_phase7_tables")
    logger = get_test_logger()
    cur = logger._conn.cursor()
    cur.execute("SELECT name FROM sqlite_master WHERE type='table'")
    tables = [r[0] for r in cur.fetchall()]
    for tbl in ["devices", "memory_facts", "sync_state", "clipboard_state"]:
        assert_true(tbl in tables, f"Table '{tbl}' should exist")


def test_devices_table_columns():
    print("[schema] test_devices_table_columns")
    logger = get_test_logger()
    cur = logger._conn.cursor()
    cur.execute("PRAGMA table_info(devices)")
    cols = [r[1] for r in cur.fetchall()]
    for col in ["id", "device_id", "device_name", "device_role", "trust_level", "first_seen", "last_seen", "sync_enabled"]:
        assert_true(col in cols, f"Column 'devices.{col}' should exist")


def test_memory_facts_table_columns():
    print("[schema] test_memory_facts_table_columns")
    logger = get_test_logger()
    cur = logger._conn.cursor()
    cur.execute("PRAGMA table_info(memory_facts)")
    cols = [r[1] for r in cur.fetchall()]
    for col in ["id", "fact_type", "key", "value_json", "confidence", "source", "created_at", "updated_at"]:
        assert_true(col in cols, f"Column 'memory_facts.{col}' should exist")


def test_sync_state_table_columns():
    print("[schema] test_sync_state_table_columns")
    logger = get_test_logger()
    cur = logger._conn.cursor()
    cur.execute("PRAGMA table_info(sync_state)")
    cols = [r[1] for r in cur.fetchall()]
    for col in ["id", "direction", "device_id", "category", "data_json", "ts", "status"]:
        assert_true(col in cols, f"Column 'sync_state.{col}' should exist")


def test_clipboard_state_table_columns():
    print("[schema] test_clipboard_state_table_columns")
    logger = get_test_logger()
    cur = logger._conn.cursor()
    cur.execute("PRAGMA table_info(clipboard_state)")
    cols = [r[1] for r in cur.fetchall()]
    for col in ["id", "device_id", "content_type", "content", "metadata", "ts"]:
        assert_true(col in cols, f"Column 'clipboard_state.{col}' should exist")


# ═══════════════════════════════════════════
# 2. Device Tests
# ═══════════════════════════════════════════

def test_device_register():
    print("\n[devices] test_device_register")
    from anion_devices import DeviceEngine
    logger = get_test_logger()
    engine = DeviceEngine(logger)
    result = engine.register_device("my-laptop", "laptop")
    assert_true("device_id" in result, "Should return device_id")
    assert_eq(result["device_name"], "my-laptop")
    assert_eq(result["device_role"], "laptop")
    assert_eq(result["trust_level"], 0, "Should start untrusted")
    assert_eq(result["sync_enabled"], 0, "Should start with sync disabled")


def test_device_trust_untrust():
    print("[devices] test_device_trust_untrust")
    from anion_devices import DeviceEngine
    logger = get_test_logger()
    engine = DeviceEngine(logger)
    result = engine.register_device("test-desktop", "desktop")
    did = result["device_id"]

    ok = engine.trust_device(did)
    assert_true(ok, "trust should succeed")
    d = engine.get_device(did)
    assert_eq(d["trust_level"], 1, "trust_level should be 1")
    assert_eq(d["sync_enabled"], 1, "sync_enabled should be 1 after trust")

    ok = engine.untrust_device(did)
    assert_true(ok, "untrust should succeed")
    d = engine.get_device(did)
    assert_eq(d["trust_level"], 0, "trust_level should be 0 after untrust")
    assert_eq(d["sync_enabled"], 0, "sync_enabled should be 0 after untrust")


def test_device_roles():
    print("[devices] test_device_roles")
    from anion_devices import DeviceEngine
    logger = get_test_logger()
    engine = DeviceEngine(logger)
    result = engine.register_device("my-server", "desktop")
    did = result["device_id"]

    ok = engine.set_device_role(did, "server")
    assert_true(ok, "set_device_role should succeed")
    d = engine.get_device(did)
    assert_eq(d["device_role"], "server")

    ok = engine.set_device_role(did, "invalid_role")
    assert_true(not ok, "invalid role should fail")


def test_device_list():
    print("[devices] test_device_list")
    from anion_devices import DeviceEngine
    logger = get_test_logger()
    engine = DeviceEngine(logger)
    engine.register_device("dev-1", "desktop")
    engine.register_device("dev-2", "laptop")
    engine.register_device("dev-3", "server")
    devices = engine.list_devices()
    assert_eq(len(devices), 3, "Should have 3 devices")


def test_device_invalid_role_register():
    print("[devices] test_device_invalid_role_register")
    from anion_devices import DeviceEngine
    logger = get_test_logger()
    engine = DeviceEngine(logger)
    result = engine.register_device("bad-device", "phone")
    assert_true("error" in result, "Should reject invalid role")


# ═══════════════════════════════════════════
# 3. Memory Tests
# ═══════════════════════════════════════════

def test_memory_create_fact():
    print("\n[memory] test_memory_create_fact")
    from anion_memory import MemoryEngine
    logger = get_test_logger()
    engine = MemoryEngine(logger)
    fact = engine.create_fact("preference", "editor_theme", '{"theme": "dark"}', 0.9, "user")
    assert_true(fact.get("id") is not None, "Should return fact ID")
    assert_eq(fact["fact_type"], "preference")
    assert_eq(fact["key"], "editor_theme")
    assert_eq(fact["confidence"], 0.9)


def test_memory_upsert_fact():
    print("[memory] test_memory_upsert_fact")
    from anion_memory import MemoryEngine
    logger = get_test_logger()
    engine = MemoryEngine(logger)
    f1 = engine.create_fact("preference", "language", '{"lang": "python"}', 0.5, "system")
    f2 = engine.create_fact("preference", "language", '{"lang": "rust"}', 0.8, "system")
    assert_eq(f1["id"], f2["id"], "Upsert should keep same ID")
    assert_eq(f2["value_json"], '{"lang": "rust"}')
    assert_eq(f2["confidence"], 0.8)


def test_memory_update_fact():
    print("[memory] test_memory_update_fact")
    from anion_memory import MemoryEngine
    logger = get_test_logger()
    engine = MemoryEngine(logger)
    fact = engine.create_fact("observation", "test_key", '{"v": 1}', 0.5, "system")
    ok = engine.update_fact(fact["id"], '{"v": 2}', 0.9)
    assert_true(ok, "update should succeed")
    updated = engine.get_fact(fact["id"])
    assert_eq(updated["value_json"], '{"v": 2}')
    assert_eq(updated["confidence"], 0.9)


def test_memory_delete_fact():
    print("[memory] test_memory_delete_fact")
    from anion_memory import MemoryEngine
    logger = get_test_logger()
    engine = MemoryEngine(logger)
    fact = engine.create_fact("observation", "to_delete", '{}', 0.5, "system")
    ok = engine.delete_fact(fact["id"])
    assert_true(ok, "delete should succeed")
    gone = engine.get_fact(fact["id"])
    assert_true(not gone, "Fact should be gone after delete")


def test_memory_list_by_type():
    print("[memory] test_memory_list_by_type")
    from anion_memory import MemoryEngine
    logger = get_test_logger()
    engine = MemoryEngine(logger)
    engine.create_fact("preference", "pref1", '{}', 0.5, "system")
    engine.create_fact("observation", "obs1", '{}', 0.5, "system")
    engine.create_fact("preference", "pref2", '{}', 0.5, "system")

    prefs = engine.list_facts(fact_type="preference")
    assert_eq(len(prefs), 2, "Should have 2 preference facts")
    obs = engine.list_facts(fact_type="observation")
    assert_eq(len(obs), 1, "Should have 1 observation fact")


def test_memory_relevant_facts():
    print("[memory] test_memory_relevant_facts")
    from anion_memory import MemoryEngine
    logger = get_test_logger()
    engine = MemoryEngine(logger)
    engine.create_fact("preference", "python_editor", '{"editor": "vim"}', 0.9, "user")
    engine.create_fact("preference", "rust_compiler", '{"compiler": "rustc"}', 0.8, "user")
    engine.create_fact("observation", "javascript_usage", '{"hours": 5}', 0.6, "system")

    results = engine.get_relevant_facts("python editor", limit=5)
    assert_true(len(results) > 0, "Should find relevant facts")
    assert_true(any("python" in r.get("key", "") for r in results), "Should match python-related fact")


def test_memory_derive_facts():
    print("[memory] test_memory_derive_facts")
    from anion_memory import MemoryEngine
    logger = get_test_logger()
    engine = MemoryEngine(logger)

    # Seed workspace entities for derivation
    cur = logger._conn.cursor()
    now = _iso_now()
    cur.execute(
        """INSERT INTO workspaces(name, created_at, updated_at, status, is_active, is_pinned, active_score, last_active_ts)
           VALUES ('test-ws', ?, ?, 'active', 1, 0, 1.0, ?)""",
        (now, now, now)
    )
    ws_id = cur.lastrowid
    for i in range(5):
        cur.execute(
            """INSERT INTO workspace_entities(workspace_id, entity_id, entity_type, score, role, added_at)
               VALUES (?, ?, 'file', ?, 'primary_file', ?)""",
            (ws_id, f"/home/test/file{i}.py", 1.0 + i, now)
        )
    cur.execute(
        """INSERT INTO workspace_activity(workspace_id, event_type, entity_id, ts)
           VALUES (?, 'resume', '', ?)""",
        (ws_id, now)
    )
    logger._conn.commit()

    derived = engine.derive_facts()
    assert_true(len(derived) > 0, "Should derive at least one fact")
    types = [f.get("fact_type") for f in derived]
    assert_true("common_workspace_files" in types, "Should derive common_workspace_files")


# ═══════════════════════════════════════════
# 4. Sync Tests
# ═══════════════════════════════════════════

def test_sync_status():
    print("\n[sync] test_sync_status")
    from anion_sync import SyncEngine
    logger = get_test_logger()
    engine = SyncEngine(logger)
    status = engine.get_sync_status()
    assert_true("global_enabled" in status, "Should have global_enabled")
    assert_true("categories" in status, "Should have categories")
    cats = status["categories"]
    assert_true("workspace_pointer" in cats, "Should have workspace_pointer category")
    assert_true("clipboard" in cats, "Should have clipboard category")


def test_sync_category_enable_disable():
    print("[sync] test_sync_category_enable_disable")
    from anion_sync import SyncEngine
    logger = get_test_logger()
    engine = SyncEngine(logger)
    
    # Disable first to ensure clean state
    engine.set_category_enabled("workspace_pointer", False)
    assert_true(not engine.is_category_enabled("workspace_pointer"), "Should be disabled")

    ok = engine.set_category_enabled("workspace_pointer", True)
    assert_true(ok, "enable should succeed")
    assert_true(engine.is_category_enabled("workspace_pointer"), "Should be enabled")

    ok = engine.set_category_enabled("workspace_pointer", False)
    assert_true(ok, "disable should succeed")
    assert_true(not engine.is_category_enabled("workspace_pointer"), "Should be disabled")

    ok = engine.set_category_enabled("nonexistent_category", True)
    assert_true(not ok, "invalid category should fail")


def test_sync_receive_payload():
    print("[sync] test_sync_receive_payload")
    from anion_sync import SyncEngine
    from anion_devices import DeviceEngine
    logger = get_test_logger()
    
    # Register and trust a device
    dev_engine = DeviceEngine(logger)
    device = dev_engine.register_device("remote-laptop", "laptop")
    dev_engine.trust_device(device["device_id"])
    
    sync_engine = SyncEngine(logger)
    sync_engine.set_category_enabled("workspace_metadata", True)
    
    data = json.dumps([{"id": 1, "name": "Remote WS", "status": "active"}])
    result = sync_engine.receive_sync_payload(device["device_id"], "workspace_metadata", data)
    assert_true(result.get("ok"), "receive should succeed")
    assert_eq(result.get("status"), "completed")


def test_sync_receive_untrusted():
    print("[sync] test_sync_receive_untrusted")
    from anion_sync import SyncEngine
    logger = get_test_logger()
    engine = SyncEngine(logger)
    engine.set_category_enabled("workspace_metadata", True)
    
    result = engine.receive_sync_payload("unknown-device-id", "workspace_metadata", '{}')
    assert_true(not result.get("ok"), "Should reject untrusted device")
    assert_true("untrusted" in result.get("error", "").lower() or "not trusted" in result.get("error", "").lower(),
                "Error should mention trust")


def test_sync_log():
    print("[sync] test_sync_log")
    from anion_sync import SyncEngine
    from anion_devices import DeviceEngine
    logger = get_test_logger()
    
    dev_engine = DeviceEngine(logger)
    device = dev_engine.register_device("log-test", "laptop")
    dev_engine.trust_device(device["device_id"])
    
    sync_engine = SyncEngine(logger)
    sync_engine.set_category_enabled("workspace_pointer", True)
    sync_engine.receive_sync_payload(device["device_id"], "workspace_pointer", '{"workspace_id": 1}')
    
    log = sync_engine.get_sync_log(limit=5)
    assert_true(len(log) >= 1, "Should have at least 1 sync log entry")
    assert_eq(log[0]["direction"], "incoming")


def test_sync_disabled_category():
    print("[sync] test_sync_disabled_category")
    from anion_sync import SyncEngine
    logger = get_test_logger()
    engine = SyncEngine(logger)
    
    # Make sure category is explicitly disabled
    engine.set_category_enabled("workspace_pointer", False)
    result = engine.prepare_sync_payload("workspace_pointer")
    assert_true("error" in result, "Should error when category disabled")


# ═══════════════════════════════════════════
# 5. Clipboard Tests
# ═══════════════════════════════════════════

def test_clipboard_store_state():
    print("\n[clipboard] test_clipboard_store_state")
    from anion_clipboard_sync import ClipboardSyncEngine
    logger = get_test_logger()
    engine = ClipboardSyncEngine(logger)
    
    result = engine.store_clipboard_state("device-1", "Hello World", "text")
    assert_true(result.get("ok"), "store should succeed")
    assert_true(result.get("clip_id") is not None, "Should return clip_id")


def test_clipboard_size_limit():
    print("[clipboard] test_clipboard_size_limit")
    from anion_clipboard_sync import ClipboardSyncEngine
    logger = get_test_logger()
    engine = ClipboardSyncEngine(logger)
    
    large_content = "x" * 100000  # 100KB > 64KB limit
    result = engine.store_clipboard_state("device-1", large_content, "text")
    assert_true(not result.get("ok"), "Should reject oversized content")
    assert_true("size" in result.get("error", "").lower(), "Error should mention size")


def test_clipboard_opt_in():
    print("[clipboard] test_clipboard_opt_in")
    from anion_clipboard_sync import ClipboardSyncEngine
    logger = get_test_logger()
    engine = ClipboardSyncEngine(logger)
    
    # Force disabled state for test
    engine.enabled = False
    assert_true(not engine.enabled, "Should be disabled")
    
    result = engine.sync_clipboard("local-device")
    assert_true(not result.get("ok"), "Should fail when disabled")


def test_clipboard_latest_remote():
    print("[clipboard] test_clipboard_latest_remote")
    from anion_clipboard_sync import ClipboardSyncEngine
    logger = get_test_logger()
    engine = ClipboardSyncEngine(logger)
    
    engine.store_clipboard_state("device-a", "old content", "text")
    engine.store_clipboard_state("device-b", "new content", "text")
    
    latest = engine.get_latest_remote_clipboard(exclude_device_id="device-b")
    assert_eq(latest.get("content"), "old content", "Should get latest from other device")
    assert_eq(latest.get("device_id"), "device-a")


def test_clipboard_receive_trusted():
    print("[clipboard] test_clipboard_receive_trusted")
    from anion_clipboard_sync import ClipboardSyncEngine
    from anion_devices import DeviceEngine
    logger = get_test_logger()
    
    dev = DeviceEngine(logger)
    device = dev.register_device("trusted-dev", "desktop")
    dev.trust_device(device["device_id"])
    
    clip = ClipboardSyncEngine(logger)
    clip.enabled = True
    
    result = clip.receive_clipboard(device["device_id"], "Trusted Clipboard Text", "text")
    assert_true(result.get("ok"), "Should accept from trusted device")


def test_clipboard_receive_untrusted():
    print("[clipboard] test_clipboard_receive_untrusted")
    from anion_clipboard_sync import ClipboardSyncEngine
    from anion_devices import DeviceEngine
    logger = get_test_logger()
    
    dev = DeviceEngine(logger)
    device = dev.register_device("untrusted-dev", "desktop")
    # NOT trusting
    
    clip = ClipboardSyncEngine(logger)
    clip.enabled = True
    
    result = clip.receive_clipboard(device["device_id"], "Untrusted Clipboard", "text")
    assert_true(not result.get("ok"), "Should reject from untrusted device")


# ═══════════════════════════════════════════
# 6. Workspace Extension Tests
# ═══════════════════════════════════════════

def test_remote_workspaces_list():
    print("\n[workspace] test_remote_workspaces_list")
    from anion_workspace import WorkspaceEngine
    from anion_devices import DeviceEngine
    from anion_sync import SyncEngine
    logger = get_test_logger()
    
    # Register + trust device
    dev = DeviceEngine(logger)
    device = dev.register_device("remote-ws-dev", "laptop")
    dev.trust_device(device["device_id"])
    
    # Simulate incoming workspace metadata sync
    sync = SyncEngine(logger)
    sync.set_category_enabled("workspace_metadata", True)
    ws_data = json.dumps([{"id": 1, "name": "MyProject", "status": "active"}])
    sync.receive_sync_payload(device["device_id"], "workspace_metadata", ws_data)
    
    # Test remote listing
    ws_engine = WorkspaceEngine(logger, graph=None)
    remotes = ws_engine.list_remote_workspaces()
    assert_true(len(remotes) >= 1, "Should have at least 1 remote workspace")
    assert_eq(remotes[0]["name"], "MyProject")
    assert_eq(remotes[0]["device_id"], device["device_id"])


def test_resume_remote_workspace():
    print("[workspace] test_resume_remote_workspace")
    from anion_workspace import WorkspaceEngine
    from anion_devices import DeviceEngine
    from anion_sync import SyncEngine
    logger = get_test_logger()
    
    dev = DeviceEngine(logger)
    device = dev.register_device("resume-dev", "laptop")
    dev.trust_device(device["device_id"])
    
    sync = SyncEngine(logger)
    sync.set_category_enabled("workspace_metadata", True)
    ws_data = json.dumps([{"id": 42, "name": "RemoteProject", "status": "active", "entity_ids": ["/nonexistent/file.py"]}])
    sync.receive_sync_payload(device["device_id"], "workspace_metadata", ws_data)
    
    ws_engine = WorkspaceEngine(logger, graph=None)
    result = ws_engine.resume_remote_workspace(device["device_id"], 42)
    assert_true("error" not in result, "Should not error")
    assert_eq(result["workspace_id"], 42)
    assert_eq(result["name"], "RemoteProject")
    # File doesn't exist locally, so it should be in unresolved
    assert_true(len(result.get("unresolved", [])) >= 1, "Non-existent file should be unresolved")


# ═══════════════════════════════════════════
# 7. Coordinator Integration Tests
# ═══════════════════════════════════════════

def test_coordinator_remote_workspace_suggestion():
    print("\n[coordinator] test_coordinator_remote_workspace_suggestion")
    from anion_coordinator import CoordinatorEngine
    from anion_devices import DeviceEngine
    from anion_sync import SyncEngine
    logger = get_test_logger()
    
    dev = DeviceEngine(logger)
    device = dev.register_device("coord-remote", "laptop")
    dev.trust_device(device["device_id"])
    
    sync = SyncEngine(logger)
    sync.set_category_enabled("workspace_metadata", True)
    ws_data = json.dumps([{"id": 1, "name": "CoordProject", "status": "active"}])
    sync.receive_sync_payload(device["device_id"], "workspace_metadata", ws_data)
    
    engine = CoordinatorEngine(logger, bus=None)
    # Directly test the helper
    remote = engine._check_remote_workspaces()
    assert_true(remote is not None, "Should find remote workspace")
    assert_eq(remote.get("name"), "CoordProject")


def test_coordinator_clipboard_suggestion():
    print("[coordinator] test_coordinator_clipboard_suggestion")
    from anion_coordinator import CoordinatorEngine
    from anion_clipboard_sync import ClipboardSyncEngine
    from anion_devices import DeviceEngine
    logger = get_test_logger()
    
    dev = DeviceEngine(logger)
    device = dev.register_device("clip-dev", "desktop")
    dev.trust_device(device["device_id"])
    
    clip = ClipboardSyncEngine(logger)
    clip.store_clipboard_state(device["device_id"], "Test clipboard content", "text")
    
    engine = CoordinatorEngine(logger, bus=None)
    remote_clip = engine._check_remote_clipboard()
    assert_true(remote_clip is not None, "Should find remote clipboard")
    assert_eq(remote_clip.get("content_type"), "text")


# ═══════════════════════════════════════════
# 8. Event Observability Tests
# ═══════════════════════════════════════════

def test_device_events_logged():
    print("\n[events] test_device_events_logged")
    from anion_devices import DeviceEngine
    logger = get_test_logger()
    engine = DeviceEngine(logger)
    
    device = engine.register_device("event-dev", "desktop")
    engine.trust_device(device["device_id"])
    engine.untrust_device(device["device_id"])
    
    cur = logger._conn.cursor()
    cur.execute("SELECT event FROM events WHERE event LIKE 'device.%' ORDER BY id")
    events = [r[0] for r in cur.fetchall()]
    assert_true("device.registered" in events, "Should log device.registered")
    assert_true("device.trusted" in events, "Should log device.trusted")
    assert_true("device.untrusted" in events, "Should log device.untrusted")


def test_memory_events_logged():
    print("[events] test_memory_events_logged")
    from anion_memory import MemoryEngine
    logger = get_test_logger()
    engine = MemoryEngine(logger)
    
    fact = engine.create_fact("observation", "event_test", '{}', 0.5, "system")
    engine.update_fact(fact["id"], '{"updated": true}', 0.9)
    engine.delete_fact(fact["id"])
    
    cur = logger._conn.cursor()
    cur.execute("SELECT event FROM events WHERE event LIKE 'memory.%' ORDER BY id")
    events = [r[0] for r in cur.fetchall()]
    assert_true("memory.fact_created" in events, "Should log fact_created")
    assert_true("memory.fact_updated" in events, "Should log fact_updated")
    assert_true("memory.fact_deleted" in events, "Should log fact_deleted")


def test_clipboard_events_logged():
    print("[events] test_clipboard_events_logged")
    from anion_clipboard_sync import ClipboardSyncEngine
    logger = get_test_logger()
    engine = ClipboardSyncEngine(logger)
    
    engine.store_clipboard_state("event-dev", "Test", "text")
    
    cur = logger._conn.cursor()
    cur.execute("SELECT event FROM events WHERE event LIKE 'clipboard.%'")
    events = [r[0] for r in cur.fetchall()]
    assert_true("clipboard.synced" in events, "Should log clipboard.synced")


# ═══════════════════════════════════════════
# Runner
# ═══════════════════════════════════════════

def main():
    print("=" * 60)
    print("Anion Phase 7: Test Suite")
    print("=" * 60)

    # Schema
    test_schema_phase7_tables()
    test_devices_table_columns()
    test_memory_facts_table_columns()
    test_sync_state_table_columns()
    test_clipboard_state_table_columns()

    # Devices
    test_device_register()
    test_device_trust_untrust()
    test_device_roles()
    test_device_list()
    test_device_invalid_role_register()

    # Memory
    test_memory_create_fact()
    test_memory_upsert_fact()
    test_memory_update_fact()
    test_memory_delete_fact()
    test_memory_list_by_type()
    test_memory_relevant_facts()
    test_memory_derive_facts()

    # Sync
    test_sync_status()
    test_sync_category_enable_disable()
    test_sync_receive_payload()
    test_sync_receive_untrusted()
    test_sync_log()
    test_sync_disabled_category()

    # Clipboard
    test_clipboard_store_state()
    test_clipboard_size_limit()
    test_clipboard_opt_in()
    test_clipboard_latest_remote()
    test_clipboard_receive_trusted()
    test_clipboard_receive_untrusted()

    # Workspace Extensions
    test_remote_workspaces_list()
    test_resume_remote_workspace()

    # Coordinator Integration
    test_coordinator_remote_workspace_suggestion()
    test_coordinator_clipboard_suggestion()

    # Event Observability
    test_device_events_logged()
    test_memory_events_logged()
    test_clipboard_events_logged()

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
