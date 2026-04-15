#!/usr/bin/env python3
"""
Phase 6: System Intelligence, Resource Control, and Time Travel Tests

Tests:
- Schema verification (new tables)
- Coordinator state aggregation and suggestions
- QoS engine safety constraints and config
- Snapshot CRUD, preview, restore safety
- Intent integration (snapshot tools in prompt)
"""

import json
import os
import shutil
import sys
import tempfile
from unittest import mock

# Ensure system path
sys.path.insert(0, os.path.abspath(os.path.dirname(__file__)))

from anion_ct import EventLogger

# Create a temporary directory for tests
TEST_DB_DIR = tempfile.mkdtemp()
TEST_DB_PATH = os.path.join(TEST_DB_DIR, "test_phase6.db")


def get_test_logger():
    """Returns an EventLogger using a temporary DB."""
    return EventLogger(db_path=TEST_DB_PATH)


# ═══════════════════════════════════════════════════════
# Schema Verification
# ═══════════════════════════════════════════════════════

def test_schema_phase6_tables():
    """Verify Phase 6 tables exist in the database."""
    logger = get_test_logger()
    with logger._lock:
        cur = logger._conn.cursor()
        cur.execute("SELECT name FROM sqlite_master WHERE type='table'")
        tables = {r[0] for r in cur.fetchall()}

    required = {"coordinator_state", "time_travel_snapshots"}
    missing = required - tables
    assert not missing, f"Missing tables: {missing}"
    print("  ✓ test_schema_phase6_tables PASSED")


def test_coordinator_state_columns():
    """Verify coordinator_state table has correct columns."""
    logger = get_test_logger()
    with logger._lock:
        cur = logger._conn.cursor()
        cur.execute("PRAGMA table_info(coordinator_state)")
        columns = {r[1] for r in cur.fetchall()}
    expected = {"id", "ts", "active_workspace_id", "active_app",
                "cpu_load", "memory_usage", "recent_activity_level", "metadata"}
    missing = expected - columns
    assert not missing, f"Missing columns in coordinator_state: {missing}"
    print("  ✓ test_coordinator_state_columns PASSED")


def test_snapshots_table_columns():
    """Verify time_travel_snapshots table has correct columns."""
    logger = get_test_logger()
    with logger._lock:
        cur = logger._conn.cursor()
        cur.execute("PRAGMA table_info(time_travel_snapshots)")
        columns = {r[1] for r in cur.fetchall()}
    expected = {"id", "path", "snapshot_path", "workspace_id",
                "created_at", "size_bytes", "metadata"}
    missing = expected - columns
    assert not missing, f"Missing columns in time_travel_snapshots: {missing}"
    print("  ✓ test_snapshots_table_columns PASSED")


# ═══════════════════════════════════════════════════════
# Coordinator Tests
# ═══════════════════════════════════════════════════════

def test_coordinator_state_aggregation():
    """Test that coordinator produces valid state snapshots."""
    from anion_coordinator import CoordinatorEngine

    logger = get_test_logger()
    # Use a mock bus that raises when services aren't available
    mock_bus = mock.MagicMock()
    mock_bus.get.side_effect = Exception("Service not available")

    engine = CoordinatorEngine(logger, mock_bus)
    state = engine.aggregate_state()

    # State should have all required keys even without services
    required_keys = {"ts", "active_workspace_id", "active_app",
                     "cpu_load", "memory_usage", "recent_activity_level"}
    missing = required_keys - set(state.keys())
    assert not missing, f"Missing state keys: {missing}"
    assert isinstance(state["cpu_load"], (int, float)), "cpu_load should be numeric"
    assert isinstance(state["memory_usage"], (int, float)), "memory_usage should be numeric"
    print("  ✓ test_coordinator_state_aggregation PASSED")


def test_coordinator_state_stored():
    """Test that state snapshots are persisted to SQLite."""
    from anion_coordinator import CoordinatorEngine

    logger = get_test_logger()
    mock_bus = mock.MagicMock()
    mock_bus.get.side_effect = Exception("Service not available")

    engine = CoordinatorEngine(logger, mock_bus)
    state = engine.aggregate_state()
    engine.store_state(state)

    # Verify it's stored
    stored = engine.get_latest_state()
    assert stored, "No stored state found"
    assert stored.get("ts") or stored.get("cpu_load") is not None, "Stored state is empty"
    print("  ✓ test_coordinator_state_stored PASSED")


def test_coordinator_tick():
    """Test full tick cycle."""
    from anion_coordinator import CoordinatorEngine

    logger = get_test_logger()
    mock_bus = mock.MagicMock()
    mock_bus.get.side_effect = Exception("Service not available")

    engine = CoordinatorEngine(logger, mock_bus)
    result = engine.tick()

    assert "state" in result, "Tick result missing 'state'"
    assert "suggestions" in result, "Tick result missing 'suggestions'"
    assert result["state"]["ts"], "State should have timestamp"
    print("  ✓ test_coordinator_tick PASSED")


def test_suggestion_idle_workspace():
    """Test suggestion generated for idle system with active workspace."""
    from anion_coordinator import CoordinatorEngine

    logger = get_test_logger()
    mock_bus = mock.MagicMock()
    mock_bus.get.side_effect = Exception("Service not available")

    engine = CoordinatorEngine(logger, mock_bus)
    engine._suggestion_cooldowns.clear()

    # Simulate idle state with active workspace
    state = {
        "ts": "2026-03-28T00:00:00Z",
        "active_workspace_id": 1,
        "active_workspace_name": "Test Project",
        "active_app": "",
        "cpu_load": 2.0,
        "memory_usage": 30.0,
        "recent_activity_level": 0,
    }

    # Mock the LLM having caught this state
    from anion_coordinator import Suggestion
    import uuid
    with engine._ai_lock:
        engine._ai_candidates.append(Suggestion(
            id=str(uuid.uuid4()),
            type="idle_workspace_resume",
            message="Resume your previous work?",
            confidence_score=0.9,
            source_rule="llm_generated",
            created_at=state["ts"],
            metadata={}
        ))

    suggestions = engine.evaluate_suggestions(state)
    assert len(suggestions) >= 1, f"Expected at least 1 suggestion, got {len(suggestions)}"
    assert any(s["type"] == "idle_workspace_resume" for s in suggestions), \
        "Expected idle_workspace_resume suggestion"
    print("  ✓ test_suggestion_idle_workspace PASSED")


def test_suggestion_repeated_switching():
    """Test suggestion for rapid focus changes."""
    from anion_coordinator import CoordinatorEngine

    logger = get_test_logger()
    mock_bus = mock.MagicMock()
    mock_bus.get.side_effect = Exception("Service not available")

    engine = CoordinatorEngine(logger, mock_bus)
    engine._suggestion_cooldowns.clear()

    # Simulate detecting many focus changes
    with mock.patch.object(engine, '_count_focus_changes', return_value=8):
        state = {
            "ts": "2026-03-28T00:00:00Z",
            "active_workspace_id": None,
            "active_workspace_name": "",
            "active_app": "code",
            "cpu_load": 50.0,
            "memory_usage": 60.0,
            "recent_activity_level": 20,
        }
        
        # Mock the LLM having caught this state
        from anion_coordinator import Suggestion
        import uuid
        with engine._ai_lock:
            engine._ai_candidates.append(Suggestion(
                id=str(uuid.uuid4()),
                type="repeated_switching",
                message="You are switching rapidly, create a workspace?",
                confidence_score=0.9,
                source_rule="llm_generated",
                created_at=state["ts"],
                metadata={}
            ))
            
        suggestions = engine.evaluate_suggestions(state)
        assert any(s["type"] == "repeated_switching" for s in suggestions), \
            "Expected repeated_switching suggestion"
    print("  ✓ test_suggestion_repeated_switching PASSED")


# ═══════════════════════════════════════════════════════
# QoS Tests
# ═══════════════════════════════════════════════════════

def test_qos_system_stats():
    """Test that QoS engine can read system stats."""
    from anion_qos import QoSEngine

    logger = get_test_logger()
    mock_bus = mock.MagicMock()
    mock_bus.get.side_effect = Exception("Service not available")

    engine = QoSEngine(logger, mock_bus)
    stats = engine.get_system_stats()

    assert "cpu_percent" in stats, "Missing cpu_percent"
    assert "memory_percent" in stats, "Missing memory_percent"
    assert isinstance(stats["cpu_percent"], (int, float))
    assert isinstance(stats["memory_percent"], (int, float))
    print("  ✓ test_qos_system_stats PASSED")


def test_qos_config_loading():
    """Test QoS config loading with defaults."""
    from anion_qos import load_qos_config, DEFAULT_CONFIG

    config = load_qos_config()
    assert config["enabled"] == DEFAULT_CONFIG["enabled"]
    assert config["max_boost"] == DEFAULT_CONFIG["max_boost"]
    assert config["max_throttle"] == DEFAULT_CONFIG["max_throttle"]
    print("  ✓ test_qos_config_loading PASSED")


def test_qos_safety_constraints():
    """Test that QoS never targets protected PIDs."""
    from anion_qos import PROTECTED_PIDS, MIN_PID

    # Protected PIDs should include init
    assert 0 in PROTECTED_PIDS, "PID 0 should be protected"
    assert 1 in PROTECTED_PIDS, "PID 1 should be protected"
    assert MIN_PID >= 100, "MIN_PID should be >= 100"
    print("  ✓ test_qos_safety_constraints PASSED")


def test_qos_enable_disable():
    """Test QoS enable/disable toggle."""
    from anion_qos import QoSEngine

    logger = get_test_logger()
    mock_bus = mock.MagicMock()
    mock_bus.get.side_effect = Exception("Service not available")

    engine = QoSEngine(logger, mock_bus)
    assert engine.enabled, "Should start enabled"

    engine.enabled = False
    assert not engine.enabled, "Should be disabled"

    # Tick should be a no-op when disabled
    engine.tick()  # Should not raise

    engine.enabled = True
    assert engine.enabled, "Should be re-enabled"
    print("  ✓ test_qos_enable_disable PASSED")


def test_qos_status():
    """Test QoS status reporting."""
    from anion_qos import QoSEngine

    logger = get_test_logger()
    mock_bus = mock.MagicMock()
    mock_bus.get.side_effect = Exception("Service not available")

    engine = QoSEngine(logger, mock_bus)
    status = engine.get_status()

    assert "enabled" in status
    assert "cgroup_available" in status
    assert "active_adjustments" in status
    assert "config" in status
    assert "system_stats" in status
    assert isinstance(status["active_adjustments"], list)
    print("  ✓ test_qos_status PASSED")


# ═══════════════════════════════════════════════════════
# Snapshot Tests
# ═══════════════════════════════════════════════════════

def test_snapshot_create_file():
    """Test creating a snapshot of a single file."""
    from anion_snapshots import SnapshotEngine

    logger = get_test_logger()
    engine = SnapshotEngine(logger)

    # Create a temp file
    tmp = tempfile.NamedTemporaryFile(mode="w", suffix=".py", delete=False)
    tmp.write("# test file\nprint('hello')\n")
    tmp.close()

    try:
        result = engine.create_snapshot(tmp.name)
        assert result["ok"], f"Snapshot creation failed: {result.get('error')}"
        assert result["snapshot_id"] > 0
        assert result["method"] in ("btrfs", "copy")
        assert os.path.exists(result["snapshot_path"])
    finally:
        os.unlink(tmp.name)
        if result.get("snapshot_path") and os.path.exists(result["snapshot_path"]):
            shutil.rmtree(result["snapshot_path"])

    print("  ✓ test_snapshot_create_file PASSED")


def test_snapshot_create_directory():
    """Test creating a snapshot of a directory."""
    from anion_snapshots import SnapshotEngine

    logger = get_test_logger()
    engine = SnapshotEngine(logger)

    # Create a temp directory with files
    tmp_dir = tempfile.mkdtemp()
    with open(os.path.join(tmp_dir, "main.py"), "w") as f:
        f.write("print('main')\n")
    with open(os.path.join(tmp_dir, "utils.py"), "w") as f:
        f.write("def helper(): pass\n")

    try:
        result = engine.create_snapshot(tmp_dir)
        assert result["ok"], f"Snapshot creation failed: {result.get('error')}"
        assert result["size_bytes"] > 0, "Size should be positive"
        # Verify snapshot contains files
        snap_files = os.listdir(result["snapshot_path"])
        assert "main.py" in snap_files, "main.py missing from snapshot"
        assert "utils.py" in snap_files, "utils.py missing from snapshot"
    finally:
        shutil.rmtree(tmp_dir)
        if result.get("snapshot_path") and os.path.exists(result["snapshot_path"]):
            shutil.rmtree(result["snapshot_path"])

    print("  ✓ test_snapshot_create_directory PASSED")


def test_snapshot_list():
    """Test listing snapshots."""
    from anion_snapshots import SnapshotEngine

    logger = get_test_logger()
    engine = SnapshotEngine(logger)

    tmp = tempfile.NamedTemporaryFile(mode="w", suffix=".txt", delete=False)
    tmp.write("test content\n")
    tmp.close()

    snap_path = None
    try:
        result = engine.create_snapshot(tmp.name)
        assert result["ok"]
        snap_path = result["snapshot_path"]

        snapshots = engine.list_snapshots(tmp.name)
        assert len(snapshots) >= 1, f"Expected at least 1 snapshot, got {len(snapshots)}"
        assert any(s["path"] == os.path.abspath(tmp.name) for s in snapshots)
    finally:
        os.unlink(tmp.name)
        if snap_path and os.path.exists(snap_path):
            shutil.rmtree(snap_path)

    print("  ✓ test_snapshot_list PASSED")


def test_snapshot_preview():
    """Test preview without modifying files."""
    from anion_snapshots import SnapshotEngine

    logger = get_test_logger()
    engine = SnapshotEngine(logger)

    # Create temp dir, snapshot, then modify
    tmp_dir = tempfile.mkdtemp()
    main_file = os.path.join(tmp_dir, "app.py")
    with open(main_file, "w") as f:
        f.write("v1\n")

    snap_path = None
    try:
        result = engine.create_snapshot(tmp_dir)
        assert result["ok"]
        snap_path = result["snapshot_path"]
        snap_id = result["snapshot_id"]

        # Modify original
        with open(main_file, "w") as f:
            f.write("v2 modified\n")

        # Add a new file
        with open(os.path.join(tmp_dir, "new_file.py"), "w") as f:
            f.write("new\n")

        preview = engine.preview_restore(snap_id)
        assert preview["ok"], f"Preview failed: {preview.get('error')}"
        assert preview["total_changes"] > 0, "Should detect changes"

        # Verify original is NOT modified by preview
        with open(main_file, "r") as f:
            assert f.read() == "v2 modified\n", "Preview should not modify files"
    finally:
        shutil.rmtree(tmp_dir)
        if snap_path and os.path.exists(snap_path):
            shutil.rmtree(snap_path)

    print("  ✓ test_snapshot_preview PASSED")


def test_snapshot_restore_creates_backup():
    """Test that restore ALWAYS creates a backup first."""
    from anion_snapshots import SnapshotEngine

    logger = get_test_logger()
    engine = SnapshotEngine(logger)

    tmp_dir = tempfile.mkdtemp()
    main_file = os.path.join(tmp_dir, "data.txt")
    with open(main_file, "w") as f:
        f.write("original\n")

    snap_paths = []
    try:
        # Create snapshot of original
        result = engine.create_snapshot(tmp_dir)
        assert result["ok"]
        snap_paths.append(result["snapshot_path"])
        snap_id = result["snapshot_id"]

        # Modify the directory
        with open(main_file, "w") as f:
            f.write("modified\n")

        # Restore should create a backup
        restore_result = engine.restore_snapshot(snap_id)
        assert restore_result["ok"], f"Restore failed: {restore_result.get('error')}"
        assert restore_result.get("backup_id") is not None, "Restore should create a backup"

        # Verify content is restored
        with open(main_file, "r") as f:
            content = f.read()
        assert content == "original\n", f"Content not restored, got: {content}"

        # Get backup snapshot path for cleanup
        backup = engine.get_snapshot(restore_result["backup_id"])
        if backup:
            snap_paths.append(backup["snapshot_path"])
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
        for sp in snap_paths:
            if sp and os.path.exists(sp):
                shutil.rmtree(sp, ignore_errors=True)

    print("  ✓ test_snapshot_restore_creates_backup PASSED")


def test_snapshot_delete():
    """Test snapshot deletion cleans up files and DB."""
    from anion_snapshots import SnapshotEngine

    logger = get_test_logger()
    engine = SnapshotEngine(logger)

    tmp = tempfile.NamedTemporaryFile(mode="w", suffix=".txt", delete=False)
    tmp.write("delete test\n")
    tmp.close()

    try:
        result = engine.create_snapshot(tmp.name)
        assert result["ok"]
        snap_id = result["snapshot_id"]
        snap_path = result["snapshot_path"]

        # Verify exists
        assert os.path.exists(snap_path), "Snapshot should exist"
        assert engine.get_snapshot(snap_id) is not None, "Snapshot should be in DB"

        # Delete
        del_result = engine.delete_snapshot(snap_id)
        assert del_result["ok"], f"Delete failed: {del_result.get('error')}"
        assert not os.path.exists(snap_path), "Snapshot data should be removed"
        assert engine.get_snapshot(snap_id) is None, "Snapshot should be removed from DB"
    finally:
        os.unlink(tmp.name)

    print("  ✓ test_snapshot_delete PASSED")


def test_snapshot_filesystem_detection():
    """Test filesystem type detection."""
    from anion_snapshots import SnapshotEngine

    logger = get_test_logger()
    engine = SnapshotEngine(logger)

    result = engine.detect_filesystem("/tmp")
    assert "fs_type" in result, "Should have fs_type"
    assert "btrfs" in result, "Should have btrfs flag"
    assert isinstance(result["btrfs"], bool)
    print(f"  ✓ test_snapshot_filesystem_detection PASSED (fs_type: {result['fs_type']}, btrfs: {result['btrfs']})")


def test_snapshot_nonexistent_path():
    """Test snapshot of nonexistent path returns error."""
    from anion_snapshots import SnapshotEngine

    logger = get_test_logger()
    engine = SnapshotEngine(logger)

    result = engine.create_snapshot("/nonexistent/path/to/file.txt")
    assert not result["ok"], "Should fail for nonexistent path"
    assert "error" in result
    print("  ✓ test_snapshot_nonexistent_path PASSED")


# ═══════════════════════════════════════════════════════
# Intent Integration Tests
# ═══════════════════════════════════════════════════════

def test_intent_prompt_has_snapshot_tools():
    """Test that the intent SYSTEM_PROMPT includes snapshot tools."""
    from anion_intent import SYSTEM_PROMPT

    assert "snapshot.create" in SYSTEM_PROMPT, "SYSTEM_PROMPT missing snapshot.create"
    assert "snapshot.restore" in SYSTEM_PROMPT, "SYSTEM_PROMPT missing snapshot.restore"
    assert "snapshot.list" in SYSTEM_PROMPT, "SYSTEM_PROMPT missing snapshot.list"
    print("  ✓ test_intent_prompt_has_snapshot_tools PASSED")


# ═══════════════════════════════════════════════════════
# Event Observability Tests
# ═══════════════════════════════════════════════════════

def test_events_emitted():
    """Test that Phase 6 services emit proper events."""
    from anion_coordinator import CoordinatorEngine

    logger = get_test_logger()
    mock_bus = mock.MagicMock()
    mock_bus.get.side_effect = Exception("Service not available")

    engine = CoordinatorEngine(logger, mock_bus)
    engine.tick()

    # Check for system.state_updated event
    with logger._lock:
        cur = logger._conn.cursor()
        cur.execute("SELECT COUNT(*) FROM events WHERE event='system.state_updated'")
        count = cur.fetchone()[0]
    assert count >= 1, "Expected system.state_updated event"
    print("  ✓ test_events_emitted PASSED")


# ═══════════════════════════════════════════════════════
# Runner
# ═══════════════════════════════════════════════════════

ALL_TESTS = [
    # Schema
    test_schema_phase6_tables,
    test_coordinator_state_columns,
    test_snapshots_table_columns,
    # Coordinator
    test_coordinator_state_aggregation,
    test_coordinator_state_stored,
    test_coordinator_tick,
    test_suggestion_idle_workspace,
    test_suggestion_repeated_switching,
    # QoS
    test_qos_system_stats,
    test_qos_config_loading,
    test_qos_safety_constraints,
    test_qos_enable_disable,
    test_qos_status,
    # Snapshots
    test_snapshot_create_file,
    test_snapshot_create_directory,
    test_snapshot_list,
    test_snapshot_preview,
    test_snapshot_restore_creates_backup,
    test_snapshot_delete,
    test_snapshot_filesystem_detection,
    test_snapshot_nonexistent_path,
    # Intent Integration
    test_intent_prompt_has_snapshot_tools,
    # Observability
    test_events_emitted,
]


if __name__ == "__main__":
    passed = 0
    failed = 0
    errors = []

    print("=" * 60)
    print("Phase 6: System Intelligence, Resource Control, Time Travel")
    print("=" * 60)

    for test_fn in ALL_TESTS:
        try:
            test_fn()
            passed += 1
        except Exception as e:
            failed += 1
            errors.append((test_fn.__name__, str(e)))
            print(f"  ✗ {test_fn.__name__} FAILED: {e}")

    print("=" * 60)
    print(f"Results: {passed} passed, {failed} failed, {passed + failed} total")

    if errors:
        print("\nFailures:")
        for name, err in errors:
            print(f"  - {name}: {err}")
        sys.exit(1)
    else:
        print("\nAll tests passed! ✓")

    # Cleanup
    try:
        shutil.rmtree(TEST_DB_DIR, ignore_errors=True)
    except Exception:
        pass
