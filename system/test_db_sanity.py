import os
import sqlite3
import json
import shutil
import pytest
from pathlib import Path
from unittest.mock import patch, MagicMock
from anion_db_sanity import DBSanityChecker, LEAKAGE_STRINGS

@pytest.fixture
def temp_env(tmp_path):
    # Mock search paths to just our temp dir
    patcher = patch('anion_db_sanity.SEARCH_PATHS', [str(tmp_path)])
    patcher.start()
    
    # Create mock databases
    good_db = tmp_path / "good.db"
    with sqlite3.connect(good_db) as conn:
        conn.execute("CREATE TABLE events (id INTEGER PRIMARY KEY, timestamp TEXT, source TEXT, event TEXT)")
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA user_version=1")
    
    bad_schema_db = tmp_path / "bad_schema.db"
    with sqlite3.connect(bad_schema_db) as conn:
        conn.execute("CREATE TABLE events (id INTEGER PRIMARY KEY)") # missing cols
    
    leak_db = tmp_path / "leak.db"
    with sqlite3.connect(leak_db) as conn:
        conn.execute("CREATE TABLE summaries (id INTEGER PRIMARY KEY, summary TEXT)")
        conn.execute("INSERT INTO summaries (summary) VALUES (?)", (f"Here is a summary. {LEAKAGE_STRINGS[0]}",))
        conn.execute("CREATE TABLE memory_items (id INTEGER PRIMARY KEY, text TEXT)")
        conn.execute("INSERT INTO memory_items (text) VALUES (?)", (f"{LEAKAGE_STRINGS[1]} some data",))

    orphan_db = tmp_path / "orphan.db"
    with sqlite3.connect(orphan_db) as conn:
        conn.execute("CREATE TABLE semantic_threads (thread_id TEXT, status TEXT)")
        conn.execute("CREATE TABLE thread_file_edges (thread_id TEXT, file_id TEXT)")
        conn.execute("INSERT INTO thread_file_edges (thread_id, file_id) VALUES ('orphan_1', 'file_1')")
        conn.execute("INSERT INTO semantic_threads (thread_id, status) VALUES ('active_1', 'active')")
        # active_1 has no edges, orphan_1 has no thread
    
    role_config = tmp_path / "model_roles.json"
    with open(role_config, "w") as f:
        json.dump({
            "roles": {
                "embedding": "gpt-4", # incompatible
                "chat": "" # missing
            }
        }, f)
        
    yield tmp_path
    patcher.stop()

def test_discover(temp_env):
    checker = DBSanityChecker(dry_run=True)
    checker.discover()
    assert len(checker.found_dbs) == 4
    assert len(checker.found_configs) == 1
    
    paths = [Path(db["path"]).name for db in checker.report_data["databases"]]
    assert "good.db" in paths
    assert "bad_schema.db" in paths

def test_detect_bad_schema(temp_env):
    checker = DBSanityChecker(dry_run=True)
    checker.discover()
    checker.check_schemas()
    
    issues = [i["issue"] for i in checker.issues if i["store"].endswith("bad_schema.db")]
    assert any("events table missing required columns" in i for i in issues)

def test_detect_prompt_leakage(temp_env):
    checker = DBSanityChecker(dry_run=True)
    checker.discover()
    checker.check_prompt_leakage()
    
    issues = [i for i in checker.issues if i["store"].endswith("leak.db")]
    assert len(issues) == 2
    assert any("summaries" in i["issue"] for i in issues)
    assert any("memory_items" in i["issue"] for i in issues)

def test_detect_orphan_edges_and_empty_threads(temp_env):
    checker = DBSanityChecker(dry_run=True)
    checker.discover()
    checker.check_schemas()
    
    issues = [i for i in checker.issues if i["store"].endswith("orphan.db")]
    assert any("orphan thread edges found" in i["issue"] for i in issues)
    assert any("active threads with zero files" in i["issue"] for i in issues)

def test_invalid_model_roles(temp_env):
    checker = DBSanityChecker(dry_run=True)
    checker.discover()
    checker.check_schemas()
    
    issues = [i for i in checker.issues if str(i["store"]).endswith("model_roles.json")]
    assert any("missing model for role" in i["issue"] for i in issues)
    assert any("embedding role assigned to potentially incompatible model" in i["issue"] for i in issues)

def test_dry_run_does_not_mutate(temp_env):
    checker = DBSanityChecker(dry_run=True)
    checker.discover()
    checker.check_schemas()
    checker.check_prompt_leakage()
    checker.apply_repairs()
    
    assert len(checker.repairs_applied) == 0
    
    # Verify leakage is still there
    with sqlite3.connect(temp_env / "leak.db") as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT summary FROM summaries")
        assert LEAKAGE_STRINGS[0] in cursor.fetchone()[0]

def test_apply_repair_creates_backup(temp_env, monkeypatch):
    checker = DBSanityChecker(dry_run=False)
    checker.discover()
    checker.check_schemas()
    checker.check_prompt_leakage()
    
    mock_copy = MagicMock()
    monkeypatch.setattr(shutil, "copy2", mock_copy)
    
    checker.apply_repairs()
    assert mock_copy.called
    assert len(checker.repairs_applied) > 0
    
    # Verify repairs
    with sqlite3.connect(temp_env / "leak.db") as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT summary FROM summaries")
        assert cursor.fetchone()[0] == "[CORRUPT_REMOVED]"

def test_enable_wal(temp_env, monkeypatch):
    # good.db has WAL. bad_schema.db doesn't.
    checker = DBSanityChecker(dry_run=False)
    checker.discover()
    checker.check_integrity()
    
    mock_copy = MagicMock()
    monkeypatch.setattr(shutil, "copy2", mock_copy)
    
    checker.apply_repairs()
    
    with sqlite3.connect(temp_env / "bad_schema.db") as conn:
        cursor = conn.cursor()
        cursor.execute("PRAGMA journal_mode")
        assert cursor.fetchone()[0].lower() == "wal"

def test_report_generation(temp_env):
    checker = DBSanityChecker(dry_run=True)
    checker.discover()
    checker.check_integrity()
    checker.check_schemas()
    checker.check_prompt_leakage()
    checker.generate_report()
    
    assert Path("db_sanity_report.json").exists()
    assert Path("db_sanity_report.md").exists()
    
def test_runtime_wiring(temp_env):
    checker = DBSanityChecker(dry_run=True)
    checker.check_runtime_wiring()
    # It just prints for now, no assertion needed, but calling it verifies it doesn't crash
