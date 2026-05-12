import os
import sys
import shutil
import sqlite3
import json
from pathlib import Path
from anion_db_sanity import DBSanityChecker, LEAKAGE_STRINGS

def setup_test_environment(test_dir: Path):
    print(f"Setting up test environment in {test_dir}...")
    if test_dir.exists():
        shutil.rmtree(test_dir)
    test_dir.mkdir(parents=True)
    
    db_path = test_dir / "test_anion.db"
    
    with sqlite3.connect(db_path) as conn:
        cursor = conn.cursor()
        
        # Missing columns
        cursor.execute("CREATE TABLE events (id INTEGER PRIMARY KEY)")
        
        # Prompt leakage
        cursor.execute("CREATE TABLE summaries (id INTEGER PRIMARY KEY, summary TEXT)")
        cursor.execute("INSERT INTO summaries (summary) VALUES (?)", (f"Good summary",))
        cursor.execute("INSERT INTO summaries (summary) VALUES (?)", (f"Bad summary: {LEAKAGE_STRINGS[0]}",))
        
        # Orphan edges
        cursor.execute("CREATE TABLE semantic_threads (thread_id TEXT PRIMARY KEY, status TEXT)")
        cursor.execute("CREATE TABLE thread_file_edges (id INTEGER PRIMARY KEY, thread_id TEXT, file_id TEXT)")
        cursor.execute("INSERT INTO thread_file_edges (thread_id, file_id) VALUES ('orphan_1', 'file_A')")
        cursor.execute("INSERT INTO thread_file_edges (thread_id, file_id) VALUES ('orphan_2', 'file_B')")
        
        # Zero files active thread
        cursor.execute("INSERT INTO semantic_threads (thread_id, status) VALUES ('active_empty', 'active')")
        
        # user_version is 0 and journal_mode is not WAL by default
        
    config_path = test_dir / "model_roles.json"
    with open(config_path, "w") as f:
        json.dump({
            "roles": {
                "embedding": "gpt-4", # bad
                "chat": "" # bad
            }
        }, f)
        
    return [str(test_dir)]

def run_validation():
    test_dir = Path("./manual_sanity_test_dir")
    search_paths = setup_test_environment(test_dir)
    
    print("\n--- Running Dry-Run (Scan, Check, Repair) ---")
    import anion_db_sanity
    anion_db_sanity.SEARCH_PATHS = search_paths
    
    checker_dry = DBSanityChecker(dry_run=True)
    checker_dry.discover()
    checker_dry.check_integrity()
    checker_dry.check_schemas()
    checker_dry.check_prompt_leakage()
    checker_dry.check_runtime_wiring()
    checker_dry.apply_repairs()
    checker_dry.generate_report()
    
    print("\nValidating Dry-Run results...")
    assert len(checker_dry.found_dbs) == 1, "Should find 1 DB"
    assert len(checker_dry.issues) > 0, "Should detect multiple issues"
    assert len(checker_dry.repairs_applied) == 0, "Dry run should not apply repairs"
    
    print("\n--- Running Apply Repairs ---")
    checker_apply = DBSanityChecker(dry_run=False)
    checker_apply.discover()
    checker_apply.check_integrity()
    checker_apply.check_schemas()
    checker_apply.check_prompt_leakage()
    checker_apply.check_runtime_wiring()
    checker_apply.apply_repairs()
    checker_apply.generate_report()
    
    print("\nValidating Apply Repairs results...")
    assert len(checker_apply.repairs_applied) > 0, "Should have applied repairs"
    
    # Check if backup was created
    backup_root = Path(os.path.expanduser("~/.anion/backups/db_sanity"))
    backups = list(backup_root.glob("*"))
    assert len(backups) > 0, "Backup should have been created"
    
    # Verify DB state
    db_path = test_dir / "test_anion.db"
    with sqlite3.connect(db_path) as conn:
        cursor = conn.cursor()
        
        # Journal mode WAL
        cursor.execute("PRAGMA journal_mode")
        assert cursor.fetchone()[0].lower() == "wal", "WAL not enabled"
        
        # User version 1
        cursor.execute("PRAGMA user_version")
        assert cursor.fetchone()[0] == 1, "Schema version not set"
        
        # Leakage removed
        cursor.execute("SELECT summary FROM summaries")
        summaries = [row[0] for row in cursor.fetchall()]
        assert "[CORRUPT_REMOVED]" in summaries, "Leakage not removed"
        assert "Good summary" in summaries, "Good summary accidentally removed"
        
        # Orphan edges removed
        cursor.execute("SELECT count(*) FROM thread_file_edges")
        assert cursor.fetchone()[0] == 0, "Orphan edges not removed"
        
        # Active empty thread archived
        cursor.execute("SELECT status FROM semantic_threads WHERE thread_id='active_empty'")
        assert cursor.fetchone()[0] == "archived", "Empty thread not archived"
        
    print("\n--- Manual Validation: PASS ---")
    print(f"Cleaning up {test_dir}...")
    shutil.rmtree(test_dir)

if __name__ == "__main__":
    try:
        run_validation()
    except AssertionError as e:
        print(f"\n--- Manual Validation: FAIL ---")
        print(f"Error: {e}")
        sys.exit(1)
