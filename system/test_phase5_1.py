#!/usr/bin/env python3
"""
Phase 5.1: Workspace Intelligence Refinement Tests

Tests:
- Schema upgrades (active_score, is_pinned, workspace_activity table)
- Workspace Active Scoring and Confidence tracking
- Manual Pinning / Unpinning
- Workspace Merging and Removal
- Workspace Preview and History
- Role assignment and Entity Scoring
"""

import os
import sys
import tempfile
import time
from unittest import mock

# Ensure system path
sys.path.insert(0, os.path.abspath(os.path.dirname(__file__)))

from anion_ct import EventLogger
from anion_graph import GraphEngine, EventIngester
from anion_workspace import WorkspaceEngine

# Create a temporary directory for tests
TEST_DB_DIR = tempfile.mkdtemp()
TEST_DB_PATH = os.path.join(TEST_DB_DIR, "test_events_5_1.db")

def get_test_logger():
    """Returns an EventLogger using a temporary DB."""
    return EventLogger(db_path=TEST_DB_PATH)


# ═══════════════════════════════════════════════════════
# Schema Verification
# ═══════════════════════════════════════════════════════

def test_schema_phase_5_1():
    """Verify Phase 5.1 columns and tables exist in the database."""
    logger = get_test_logger()
    with logger._lock:
        cur = logger._conn.cursor()
        
        # Check workspace_activity table
        cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='workspace_activity'")
        assert cur.fetchone() is not None, "Missing workspace_activity table"
        
        # Check workspaces columns
        cur.execute("PRAGMA table_info(workspaces)")
        cols = {r[1] for r in cur.fetchall()}
        assert "active_score" in cols, "Missing active_score column"
        assert "is_pinned" in cols, "Missing is_pinned column"
        assert "status" in cols, "Missing status column"
        
        # Check workspace_entities columns
        cur.execute("PRAGMA table_info(workspace_entities)")
        cols = {r[1] for r in cur.fetchall()}
        assert "score" in cols, "Missing score column"
        assert "role" in cols, "Missing role column"
        
    print("  ✓ test_schema_phase_5_1 PASSED")


# ═══════════════════════════════════════════════════════
# Domain Logic: Pinning & Resuming
# ═══════════════════════════════════════════════════════

def test_workspace_pinning():
    """Test pinning disables auto-switching."""
    logger = get_test_logger()
    graph = GraphEngine(logger)
    engine = WorkspaceEngine(logger, graph)

    ws1 = engine.create_workspace("WS 1")
    ws2 = engine.create_workspace("WS 2")

    assert engine.pin_workspace(ws1["id"])
    
    # Try to switch to WS2 normally
    assert not engine.activate_workspace(ws2["id"], force=False)
    
    active = engine.get_active_workspace()
    assert active["id"] == ws1["id"], "WS 1 should remain active due to pinning"
    
    # Unpin and try again
    assert engine.unpin_workspace()
    assert engine.activate_workspace(ws2["id"], force=True) # force ignores cooldown
    active = engine.get_active_workspace()
    assert active["id"] == ws2["id"]
    
    print("  ✓ test_workspace_pinning PASSED")


# ═══════════════════════════════════════════════════════
# Domain Logic: Scoring & Roles
# ═══════════════════════════════════════════════════════

def test_entity_scoring_and_roles():
    """Test that AddToWorkspace bumps score and updates roles."""
    logger = get_test_logger()
    graph = GraphEngine(logger)
    engine = WorkspaceEngine(logger, graph)

    ws = engine.create_workspace("Score WS")
    ws_id = ws["id"]
    
    # Add files
    for i in range(1, 8):
        engine.add_to_workspace(ws_id, f"/tmp/file{i}.py", "file", score=float(i))
        
    ws_data = engine.get_workspace(ws_id)
    entities = ws_data["entities"]
    
    assert len(entities) == 7
    # Top 5 should be primary
    primary_count = sum(1 for e in entities if e["role"] == "primary_file")
    assert primary_count == 5, f"Expected 5 primary files, got {primary_count}"
    
    top_entity = entities[0]
    assert top_entity["entity_id"] == "/tmp/file7.py"
    assert top_entity["score"] == 7.0
    
    print("  ✓ test_entity_scoring_and_roles PASSED")


# ═══════════════════════════════════════════════════════
# Domain Logic: Merge & Remove
# ═══════════════════════════════════════════════════════

def test_workspace_merge():
    """Test merging transfers entities and archives source."""
    logger = get_test_logger()
    graph = GraphEngine(logger)
    engine = WorkspaceEngine(logger, graph)

    ws1 = engine.create_workspace("Target WS", [{"entity_id": "/tmp/a.py", "entity_type": "file"}])
    ws2 = engine.create_workspace("Source WS", [{"entity_id": "/tmp/b.py", "entity_type": "file"}])

    merged = engine.merge_workspaces(ws1["id"], ws2["id"])
    
    entity_ids = {e["entity_id"] for e in merged["entities"]}
    assert "/tmp/a.py" in entity_ids
    assert "/tmp/b.py" in entity_ids
    
    # Check ws2 is archived
    ws2_data = engine.get_workspace(ws2["id"])
    assert ws2_data["status"] == "archived"
    assert not ws2_data["is_active"]
    
    print("  ✓ test_workspace_merge PASSED")

def test_workspace_remove():
    """Test removing an entity from a workspace."""
    logger = get_test_logger()
    graph = GraphEngine(logger)
    engine = WorkspaceEngine(logger, graph)

    ws = engine.create_workspace("Remove WS", [{"entity_id": "/tmp/drop.py", "entity_type": "file"}])
    assert engine.remove_from_workspace(ws["id"], "/tmp/drop.py", "file")
    
    ws_data = engine.get_workspace(ws["id"])
    assert len(ws_data["entities"]) == 0
    
    print("  ✓ test_workspace_remove PASSED")


# ═══════════════════════════════════════════════════════
# Domain Logic: History & Preview
# ═══════════════════════════════════════════════════════

def test_workspace_history():
    """Test logging and retrieving activity."""
    logger = get_test_logger()
    graph = GraphEngine(logger)
    engine = WorkspaceEngine(logger, graph)

    ws = engine.create_workspace("History WS")
    engine.log_activity(ws["id"], "search", "query about python")
    engine.log_activity(ws["id"], "open", "/tmp/file.py")
    
    history = engine.get_workspace_history(ws["id"], 50)
    assert len(history) == 2, f"Expected 2 events, got {len(history)}"
    types = {h["event_type"] for h in history}
    assert "open" in types, "Missing 'open' event"
    assert "search" in types, "Missing 'search' event"
    
    print("  ✓ test_workspace_history PASSED")

def test_workspace_preview():
    """Test that preview yields correct primary files."""
    logger = get_test_logger()
    graph = GraphEngine(logger)
    engine = WorkspaceEngine(logger, graph)

    # Use a real file so os.path.isfile passes
    import anion_ct
    real_file = anion_ct.__file__
    
    ws = engine.create_workspace("Preview WS", [{"entity_id": real_file, "entity_type": "file"}])
    
    preview = engine.preview_workspace(ws["id"], 10)
    assert real_file in preview["files"]
    assert "Ready to open" in preview["summary"]
    
    print("  ✓ test_workspace_preview PASSED")


# ═══════════════════════════════════════════════════════
# Runner
# ═══════════════════════════════════════════════════════

ALL_TESTS = [
    test_schema_phase_5_1,
    test_workspace_pinning,
    test_entity_scoring_and_roles,
    test_workspace_merge,
    test_workspace_remove,
    test_workspace_history,
    test_workspace_preview
]

if __name__ == "__main__":
    passed = 0
    failed = 0
    errors = []

    print("=" * 60)
    print("Phase 5.1: Workspace Intelligence Refinement Tests")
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
        print("\nAll Phase 5.1 tests passed! ✓")
