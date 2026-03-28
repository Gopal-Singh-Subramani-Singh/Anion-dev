#!/usr/bin/env python3
"""
Anion Phase 8A: Test Suite
Unified UI/UX Integration Layer

Tests: DBusBridge responses, new QML Models (WorkspaceListModel, WorkspaceEntityModel, etc.)
"""

import sys
import os

# Ensure local imports work
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from anion_ui_qt.backend import (
    WorkspaceListModel,
    WorkspaceEntityModel,
    SuggestionListModel,
    IntentPlanModel,
    ContextSnapshotModel
)

from anion_dbus_bridge import DBusBridge

PASS = 0
FAIL = 0
ERRORS = []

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

# ═══════════════════════════════════════════
# 1. QML Model Data Tests
# ═══════════════════════════════════════════

def test_workspace_list_model():
    print("\n[models] test_workspace_list_model")
    model = WorkspaceListModel()
    
    items = [
        {"id": 1, "name": "Python Dev", "is_active": True, "score": 9.5, "entity_count": 10},
        {"id": 2, "name": "Rust UI", "is_active": False, "score": 8.0}
    ]
    model.set_items(items)
    assert_eq(model.rowCount(), 2, "Row count should be 2")
    
    # Test role data manually since data() requires QModelIndex which needs PySide6 running full Qt
    assert_eq(len(model._items), 2, "Items should be stored")
    assert_eq(model._items[0].name, "Python Dev")
    assert_eq(model._items[0].is_active, True)

def test_workspace_entity_model():
    print("[models] test_workspace_entity_model")
    model = WorkspaceEntityModel()
    
    items = [
        {"entity_id": "/path/to/file.py", "role": "primary_file", "score": 1.0},
        {"entity_id": "bash_session_123", "role": "terminal", "score": 0.5}
    ]
    model.set_items(items)
    assert_eq(model.rowCount(), 2, "Row count should be 2")
    assert_eq(model._items[0].role, "primary_file")

def test_suggestion_feed_model():
    print("[models] test_suggestion_feed_model")
    model = SuggestionListModel()
    
    items = [
        {"type": "workspace_resume", "message": "Resume Python dev?", "workspace_id": 1},
        {"type": "clipboard", "message": "Synced from remote", "device_id": "phone-1"}
    ]
    model.set_items(items)
    assert_eq(model.rowCount(), 2, "Should have 2 suggestions")
    
    # Test dismiss
    model.dismiss_at(0)
    assert_eq(model.rowCount(), 1, "Should have 1 suggestion after dismiss")
    assert_eq(model._items[0].suggestion_type, "clipboard")

def test_intent_plan_model():
    print("[models] test_intent_plan_model")
    model = IntentPlanModel()
    
    # Emulate the structure returned by intent_v1 and plans_list
    items = [
        {"intent": "search", "query": "find files", "status": "APPROVED"}
    ]
    model.set_items(items)
    assert_eq(model.rowCount(), 1)
    assert_eq(model._items[0].status, "APPROVED")

def test_context_snapshot_model():
    print("[models] test_context_snapshot_model")
    model = ContextSnapshotModel()
    
    items = [
        {"id": 100, "active_app": "Code", "active_window_title": "Project", "ts": "2024-01-01T12:00:00Z"},
    ]
    model.set_items(items)
    assert_eq(model.rowCount(), 1)
    assert_eq(model._items[0].snapshot_id, 100)

# ═══════════════════════════════════════════
# 2. DBusBridge Tests
# ═══════════════════════════════════════════

def test_dbus_bridge_init():
    print("\n[bridge] test_dbus_bridge_init")
    bridge = DBusBridge()
    # It shouldn't crash
    assert_true(bridge is not None, "DBusBridge instantiated")

# ═══════════════════════════════════════════
# Main Runner
# ═══════════════════════════════════════════

if __name__ == "__main__":
    test_workspace_list_model()
    test_workspace_entity_model()
    test_suggestion_feed_model()
    test_intent_plan_model()
    test_context_snapshot_model()
    test_dbus_bridge_init()

    print("\n══════════════════════════════════════")
    if FAIL > 0:
        print(f"❌ FAIL: {FAIL} tests failed.")
        sys.exit(1)
    else:
        print(f"✅ PASS: All {PASS} tests passed.")
        sys.exit(0)
