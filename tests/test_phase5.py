#!/usr/bin/env python3
"""
Phase 5: Workspace & Graph Intelligence Tests

Tests:
- Graph edge CRUD (add, increment, query)
- Workspace CRUD (create, list, get, rename, add entity)
- Workspace clustering (connected components)
- Auto-naming from file paths
- Resume logic (mock xdg-open)
"""

import os
import sys
import tempfile
from unittest import mock

# Ensure system path
sys.path.insert(0, os.path.abspath(os.path.dirname(__file__)))

from anion_ct import EventLogger
from anion_graph import EventIngester, GraphEngine
from anion_workspace import WorkspaceEngine

# Create a temporary directory for tests
TEST_DB_DIR = tempfile.mkdtemp()
TEST_DB_PATH = os.path.join(TEST_DB_DIR, "test_events.db")

def get_test_logger():
    """Returns an EventLogger using a temporary DB."""
    return EventLogger(db_path=TEST_DB_PATH)


# ═══════════════════════════════════════════════════════
# Graph Edge CRUD
# ═══════════════════════════════════════════════════════

def test_add_edge_basic():
    """Test basic edge creation."""
    logger = get_test_logger()
    graph = GraphEngine(logger)

    edge_id = graph.add_edge("/tmp/a.py", "file", "/tmp/b.py", "file", "co_opened")
    assert edge_id > 0, f"Expected positive edge id, got {edge_id}"

    # Verify edge exists
    edges = graph.get_related("/tmp/a.py")
    assert len(edges) >= 1, f"Expected at least 1 edge, got {len(edges)}"
    assert any(e["dst_id"] == "/tmp/b.py" for e in edges), "Edge target not found"
    print("  ✓ test_add_edge_basic PASSED")


def test_edge_weight_increment():
    """Test that adding the same edge increments weight."""
    logger = get_test_logger()
    graph = GraphEngine(logger)

    graph.add_edge("/tmp/x.py", "file", "/tmp/y.py", "file", "co_opened", weight=1.0)
    graph.add_edge("/tmp/x.py", "file", "/tmp/y.py", "file", "co_opened", weight=1.0)
    graph.add_edge("/tmp/x.py", "file", "/tmp/y.py", "file", "co_opened", weight=1.0)

    edges = graph.get_related("/tmp/x.py", relation_type="co_opened")
    matching = [e for e in edges if e["dst_id"] == "/tmp/y.py"]
    assert len(matching) == 1, f"Expected 1 edge (merged), got {len(matching)}"
    assert matching[0]["weight"] == 3.0, f"Expected weight 3.0, got {matching[0]['weight']}"
    print("  ✓ test_edge_weight_increment PASSED")


def test_get_edges_filtered():
    """Test edge retrieval with filters."""
    logger = get_test_logger()
    graph = GraphEngine(logger)

    graph.add_edge("q1", "query", "/tmp/result.py", "file", "search_result")
    graph.add_edge("plan-1", "plan", "/tmp/target.py", "file", "plan_target")

    # Filter by relation type
    search_edges = graph.get_edges(relation_type="search_result")
    assert any(e["src_id"] == "q1" for e in search_edges), "Search edge not found"

    plan_edges = graph.get_edges(relation_type="plan_target")
    assert any(e["src_id"] == "plan-1" for e in plan_edges), "Plan edge not found"
    print("  ✓ test_get_edges_filtered PASSED")


def test_connected_entities():
    """Test connected components retrieval."""
    logger = get_test_logger()
    graph = GraphEngine(logger)

    # Create a small connected graph: A-B, B-C
    graph.add_edge("A", "file", "B", "file", "co_opened")
    graph.add_edge("B", "file", "C", "file", "co_opened")

    adj = graph.get_connected_entities()
    assert "file:A" in adj, "Node A not in adjacency"
    assert "file:B" in adj["file:A"], "B not connected to A"
    assert "file:C" in adj["file:B"], "C not connected to B"
    print("  ✓ test_connected_entities PASSED")


# ═══════════════════════════════════════════════════════
# Workspace CRUD
# ═══════════════════════════════════════════════════════

def test_create_workspace():
    """Test workspace creation."""
    logger = get_test_logger()
    graph = GraphEngine(logger)
    engine = WorkspaceEngine(logger, graph)

    result = engine.create_workspace("Test Project", [
        {"entity_id": "/tmp/main.py", "entity_type": "file"},
        {"entity_id": "/tmp/utils.py", "entity_type": "file"},
    ])
    assert result["name"] == "Test Project"
    assert result["id"] > 0
    print("  ✓ test_create_workspace PASSED")


def test_list_workspaces():
    """Test workspace listing."""
    logger = get_test_logger()
    graph = GraphEngine(logger)
    engine = WorkspaceEngine(logger, graph)

    engine.create_workspace("Project A")
    engine.create_workspace("Project B")

    workspaces = engine.list_workspaces()
    names = [ws["name"] for ws in workspaces]
    assert "Project A" in names, f"Project A not found in {names}"
    assert "Project B" in names, f"Project B not found in {names}"
    print("  ✓ test_list_workspaces PASSED")


def test_get_workspace_with_entities():
    """Test getting workspace with its entities."""
    logger = get_test_logger()
    graph = GraphEngine(logger)
    engine = WorkspaceEngine(logger, graph)

    result = engine.create_workspace("Full WS", [
        {"entity_id": "/tmp/app.py", "entity_type": "file"},
    ])
    ws = engine.get_workspace(result["id"])
    assert ws["name"] == "Full WS"
    assert len(ws["entities"]) == 1
    assert ws["entities"][0]["entity_id"] == "/tmp/app.py"
    print("  ✓ test_get_workspace_with_entities PASSED")


def test_rename_workspace():
    """Test workspace renaming."""
    logger = get_test_logger()
    graph = GraphEngine(logger)
    engine = WorkspaceEngine(logger, graph)

    result = engine.create_workspace("Old Name")
    assert engine.rename_workspace(result["id"], "New Name")

    ws = engine.get_workspace(result["id"])
    assert ws["name"] == "New Name"
    print("  ✓ test_rename_workspace PASSED")


def test_add_to_workspace():
    """Test adding entities to a workspace."""
    logger = get_test_logger()
    graph = GraphEngine(logger)
    engine = WorkspaceEngine(logger, graph)

    result = engine.create_workspace("Small WS")
    engine.add_to_workspace(result["id"], "/tmp/new_file.py", "file")

    ws = engine.get_workspace(result["id"])
    entity_ids = [e["entity_id"] for e in ws["entities"]]
    assert "/tmp/new_file.py" in entity_ids
    print("  ✓ test_add_to_workspace PASSED")


def test_activate_workspace():
    """Test workspace activation/deactivation."""
    logger = get_test_logger()
    graph = GraphEngine(logger)
    engine = WorkspaceEngine(logger, graph)

    ws1 = engine.create_workspace("WS 1")
    ws2 = engine.create_workspace("WS 2")

    engine.activate_workspace(ws1["id"], force=True)
    active = engine.get_active_workspace()
    assert active["id"] == ws1["id"]

    engine.activate_workspace(ws2["id"], force=True)
    active = engine.get_active_workspace()
    assert active["id"] == ws2["id"]

    # ws1 should no longer be active
    ws1_data = engine.get_workspace(ws1["id"])
    assert not ws1_data.get("is_active")
    print("  ✓ test_activate_workspace PASSED")


# ═══════════════════════════════════════════════════════
# Workspace Clustering
# ═══════════════════════════════════════════════════════

def test_clustering_connected_components():
    """Test that clustering finds connected components."""
    logger = get_test_logger()
    graph = GraphEngine(logger)
    engine = WorkspaceEngine(logger, graph)

    # Create two distinct clusters
    # Cluster 1: file1 <-> file2, file2 <-> file3
    graph.add_edge("/tmp/project/a.py", "file", "/tmp/project/b.py", "file", "co_opened", 2.0)
    graph.add_edge("/tmp/project/b.py", "file", "/tmp/project/c.py", "file", "co_opened", 2.0)

    # Cluster 2: file4 <-> file5
    graph.add_edge("/tmp/other/x.py", "file", "/tmp/other/y.py", "file", "co_opened", 2.0)

    # Force detection cache to be stale
    engine._detect_cache_ts = 0

    workspaces = engine.detect_workspaces(hours=24, min_weight=1.0, min_cluster_size=2)
    assert len(workspaces) >= 2, f"Expected >= 2 workspaces, got {len(workspaces)}"
    print("  ✓ test_clustering_connected_components PASSED")


# ═══════════════════════════════════════════════════════
# Auto-Naming
# ═══════════════════════════════════════════════════════

def test_auto_name_from_files():
    """Test auto-naming generates reasonable names."""
    entity_ids = [
        "/home/user/fastapi_project/main.py",
        "/home/user/fastapi_project/routes.py",
        "/home/user/fastapi_project/models.py",
    ]
    name = WorkspaceEngine.auto_name(entity_ids)
    assert name, "Auto-name should not be empty"
    assert len(name) > 0
    # Should contain common keywords from paths
    name_lower = name.lower()
    assert "fastapi_project" in name_lower or "main" in name_lower or "python" in name_lower, \
        f"Name '{name}' doesn't reflect file content"
    print(f"  ✓ test_auto_name_from_files PASSED (name: '{name}')")


def test_auto_name_empty():
    """Test auto-naming with no files."""
    name = WorkspaceEngine.auto_name([])
    assert name == "Workspace"
    print("  ✓ test_auto_name_empty PASSED")


def test_auto_name_mixed_types():
    """Test auto-naming with mixed entity types."""
    entity_ids = [
        "/home/user/ml_research/train.py",
        "/home/user/ml_research/data.csv",
        "search query about neural networks",
    ]
    name = WorkspaceEngine.auto_name(entity_ids)
    assert name, "Auto-name should not be empty"
    print(f"  ✓ test_auto_name_mixed_types PASSED (name: '{name}')")


# ═══════════════════════════════════════════════════════
# Resume
# ═══════════════════════════════════════════════════════

def test_resume_opens_files():
    """Test that resume calls xdg-open for workspace files."""
    logger = get_test_logger()
    graph = GraphEngine(logger)
    engine = WorkspaceEngine(logger, graph)

    # Create temp files
    tmp1 = tempfile.NamedTemporaryFile(suffix=".py", delete=False)
    tmp2 = tempfile.NamedTemporaryFile(suffix=".py", delete=False)
    tmp1.close()
    tmp2.close()

    try:
        result = engine.create_workspace("Resume Test", [
            {"entity_id": tmp1.name, "entity_type": "file"},
            {"entity_id": tmp2.name, "entity_type": "file"},
        ])

        with mock.patch("subprocess.Popen") as mock_popen:
            resume_result = engine.resume_workspace(result["id"])
            assert len(resume_result["opened"]) == 2, f"Expected 2 opened, got {len(resume_result['opened'])}"
            assert mock_popen.call_count == 2, f"Expected 2 xdg-open calls, got {mock_popen.call_count}"
    finally:
        os.unlink(tmp1.name)
        os.unlink(tmp2.name)

    print("  ✓ test_resume_opens_files PASSED")


# ═══════════════════════════════════════════════════════
# Event Ingestion
# ═══════════════════════════════════════════════════════

def test_event_ingestion_search():
    """Test that search events create graph edges."""
    logger = get_test_logger()
    graph = GraphEngine(logger)
    ingester = EventIngester(graph, logger)

    # Simulate a search event
    logger.log_event("system", "search_executed", {
        "query": "fastapi routes",
        "result_count": 3,
    })

    count = ingester.poll_and_ingest()
    assert count >= 1, f"Expected at least 1 edge created from search event, got {count}"
    print("  ✓ test_event_ingestion_search PASSED")


def test_event_ingestion_context():
    """Test that context snapshot events create graph edges."""
    logger = get_test_logger()
    graph = GraphEngine(logger)
    ingester = EventIngester(graph, logger)

    # Simulate a context snapshot event
    logger.log_event("system", "ctx.snapshot_created", {
        "snapshot_id": 42,
        "active_app": "code",
        "linked_file_id": 7,
    })

    count = ingester.poll_and_ingest()
    assert count >= 1, f"Expected at least 1 edge from ctx event, got {count}"
    print("  ✓ test_event_ingestion_context PASSED")


# ═══════════════════════════════════════════════════════
# Schema Verification
# ═══════════════════════════════════════════════════════

def test_schema_tables_exist():
    """Verify Phase 5 tables exist in the database."""
    logger = get_test_logger()
    with logger._lock:
        cur = logger._conn.cursor()
        cur.execute("SELECT name FROM sqlite_master WHERE type='table'")
        tables = {r[0] for r in cur.fetchall()}

    required = {"graph_edges", "workspaces", "workspace_entities"}
    missing = required - tables
    assert not missing, f"Missing tables: {missing}"
    print("  ✓ test_schema_tables_exist PASSED")


# ═══════════════════════════════════════════════════════
# Runner
# ═══════════════════════════════════════════════════════

ALL_TESTS = [
    # Schema
    test_schema_tables_exist,
    # Graph
    test_add_edge_basic,
    test_edge_weight_increment,
    test_get_edges_filtered,
    test_connected_entities,
    # Workspace CRUD
    test_create_workspace,
    test_list_workspaces,
    test_get_workspace_with_entities,
    test_rename_workspace,
    test_add_to_workspace,
    test_activate_workspace,
    # Clustering
    test_clustering_connected_components,
    # Auto-naming
    test_auto_name_from_files,
    test_auto_name_empty,
    test_auto_name_mixed_types,
    # Resume
    test_resume_opens_files,
    # Event ingestion
    test_event_ingestion_search,
    test_event_ingestion_context,
]


if __name__ == "__main__":
    passed = 0
    failed = 0
    errors = []

    print("=" * 60)
    print("Phase 5: Workspace & Graph Intelligence Tests")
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
