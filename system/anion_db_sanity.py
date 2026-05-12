import os
import sys
import sqlite3
import json
import shutil
import argparse
from datetime import datetime
from pathlib import Path
from typing import Dict, Any, List, Optional

SEARCH_PATHS = [
    "~/.anion/",
    "~/.anion/context/",
    "~/.anion/memory/",
    "~/.anion/semantic/",
    "~/.config/anion/",
    "./data/",
    "./system/"
]

LEAKAGE_STRINGS = [
    "You are a concise activity summarizer",
    "Rules:",
    "Only output",
    "Do not include",
    "System prompt",
    "ANION_SYSTEM_PROMPT"
]

class DBSanityChecker:
    def __init__(self, dry_run=True):
        self.dry_run = dry_run
        self.found_dbs = []
        self.found_configs = []
        self.issues = []
        self.repairs_applied = []
        self.report_data = {
            "databases": [],
            "issues": [],
            "repairs_applied": [],
            "prompt_leakage": []
        }
        
    def log_issue(self, severity, store, issue, repair_available=False, repair_action=None, destructive=False):
        issue_record = {
            "severity": severity,
            "store": store,
            "issue": issue,
            "repair_available": repair_available,
            "repair_action": repair_action,
            "destructive": destructive
        }
        self.issues.append(issue_record)
        self.report_data["issues"].append(issue_record)
        print(f"[{severity.upper()}] {store}: {issue}")
        if repair_action:
            print(f"  -> Repair available: {repair_action}")

    def discover(self):
        print("Discovering databases...")
        for raw_path in SEARCH_PATHS:
            expanded = Path(os.path.expanduser(raw_path)).resolve()
            if not expanded.exists():
                continue
            for root, dirs, files in os.walk(expanded):
                # Exclude backups directory
                if 'backups' in Path(root).parts:
                    continue
                
                for file in files:
                    full_path = Path(root) / file
                    if full_path.suffix in ['.db', '.sqlite', '.sqlite3']:
                        self.found_dbs.append(full_path)
                    elif file.endswith('.json') and 'role' in file:
                        self.found_configs.append(full_path)
        
        self.found_dbs = list(set(self.found_dbs))
        self.found_configs = list(set(self.found_configs))
        
        for db_path in self.found_dbs:
            try:
                stat = db_path.stat()
                db_info = {
                    "path": str(db_path),
                    "size": stat.st_size,
                    "last_modified": datetime.fromtimestamp(stat.st_mtime).isoformat(),
                    "tables": [],
                    "journal_mode": "unknown",
                    "schema_version": "unknown",
                }
                if stat.st_size == 0:
                    self.log_issue("critical", str(db_path), "zero-byte DB", repair_available=True, repair_action="DELETE_ZERO_BYTE_DB", destructive=True)
                    self.report_data["databases"].append(db_info)
                    continue
                
                with sqlite3.connect(f"file:{db_path}?mode=ro", uri=True) as conn:
                    conn.row_factory = sqlite3.Row
                    cursor = conn.cursor()
                    
                    cursor.execute("SELECT name FROM sqlite_master WHERE type='table';")
                    db_info["tables"] = [row["name"] for row in cursor.fetchall()]
                    
                    cursor.execute("PRAGMA journal_mode;")
                    db_info["journal_mode"] = cursor.fetchone()[0]
                    
                    cursor.execute("PRAGMA user_version;")
                    db_info["schema_version"] = cursor.fetchone()[0]
                    
                self.report_data["databases"].append(db_info)
                print(f"Found DB: {db_path} (size: {stat.st_size}, tables: {len(db_info['tables'])})")
            except sqlite3.OperationalError as e:
                 if "locked" in str(e).lower():
                     self.log_issue("critical", str(db_path), "locked DB")
                 else:
                     self.log_issue("critical", str(db_path), f"inaccessible DB: {e}")
            except Exception as e:
                self.log_issue("critical", str(db_path), f"inaccessible DB: {e}")

    def check_integrity(self):
        print("Checking SQLite integrity...")
        for db in self.report_data["databases"]:
            db_path = db["path"]
            if not Path(db_path).exists() or db.get("size", 0) == 0:
                continue
            try:
                with sqlite3.connect(db_path) as conn:
                    cursor = conn.cursor()
                    
                    cursor.execute("PRAGMA integrity_check;")
                    integrity = cursor.fetchall()
                    if integrity != [('ok',)]:
                        self.log_issue("critical", db_path, f"corruption detected: {integrity}")
                        
                    cursor.execute("PRAGMA quick_check;")
                    quick = cursor.fetchall()
                    if quick != [('ok',)]:
                        self.log_issue("critical", db_path, f"quick_check failed: {quick}")
                        
                    cursor.execute("PRAGMA foreign_key_check;")
                    fk_check = cursor.fetchall()
                    if fk_check:
                        self.log_issue("critical", db_path, f"foreign key violations: {fk_check}")
                        
                    if db["journal_mode"].lower() != "wal":
                        self.log_issue("warning", db_path, f"WAL mode not enabled (current: {db['journal_mode']})", repair_available=True, repair_action="ENABLE_WAL", destructive=False)
                        
            except sqlite3.DatabaseError as e:
                self.log_issue("critical", db_path, f"database error during integrity check: {e}")
            except Exception as e:
                self.log_issue("critical", db_path, f"check error: {e}")

    def check_schemas(self):
        print("Checking schema versions and tables...")
        for db in self.report_data["databases"]:
            db_path = db["path"]
            tables = db["tables"]
            
            if not tables:
                continue
                
            if db["schema_version"] == 0 and "schema_migrations" not in tables:
                self.log_issue("warning", db_path, "missing schema versioning (user_version=0, no schema_migrations)", repair_available=True, repair_action="SET_SCHEMA_VERSION_1", destructive=False)
                
            try:
                with sqlite3.connect(db_path) as conn:
                    cursor = conn.cursor()
                    
                    if "events" in tables:
                        cursor.execute("PRAGMA table_info(events)")
                        cols = {r[1] for r in cursor.fetchall()}
                        if not {"id", "timestamp", "source", "event"}.issubset(cols):
                            self.log_issue("error", db_path, "events table missing required columns")
                            
                    if "memory_items" in tables:
                        cursor.execute("PRAGMA table_info(memory_items)")
                        cols = {r[1] for r in cursor.fetchall()}
                        if not {"kind", "text", "embedding"}.issubset(cols):
                            self.log_issue("error", db_path, "memory_items missing required columns")
                            
                        # check no null text rows
                        cursor.execute("SELECT count(*) FROM memory_items WHERE text IS NULL")
                        if cursor.fetchone()[0] > 0:
                            self.log_issue("error", db_path, "memory_items has null text rows")
                            
                    if "files" in tables and "chunks" in tables:
                        # Semantic Index
                        pass
                        
                    if "semantic_threads" in tables:
                        cursor.execute("PRAGMA table_info(semantic_threads)")
                        cols = {r[1] for r in cursor.fetchall()}
                        if not {"thread_id", "status"}.issubset(cols):
                            self.log_issue("error", db_path, "semantic_threads missing columns")
                        
                        cursor.execute("SELECT count(*) FROM semantic_threads WHERE status != 'archived' AND thread_id NOT IN (SELECT thread_id FROM thread_file_edges)")
                        count = cursor.fetchone()[0]
                        if count > 0:
                            self.log_issue("error", db_path, f"{count} active threads with zero files", repair_available=True, repair_action="ARCHIVE_EMPTY_THREADS")

                    if "thread_file_edges" in tables:
                        cursor.execute("SELECT count(*) FROM thread_file_edges WHERE thread_id NOT IN (SELECT thread_id FROM semantic_threads)")
                        count = cursor.fetchone()[0]
                        if count > 0:
                            self.log_issue("error", db_path, f"{count} orphan thread edges found", repair_available=True, repair_action="DELETE_ORPHAN_EDGES")

                    if "cross_device_activity" in tables:
                        pass
                        
            except Exception as e:
                 self.log_issue("error", db_path, f"schema check failed: {e}")

        for config_path in self.found_configs:
            try:
                with open(config_path, "r") as f:
                    config = json.load(f)
                if "roles" in config:
                    for role, model in config["roles"].items():
                        if not model:
                            self.log_issue("warning", str(config_path), f"missing model for role '{role}'")
                        elif role == "embedding" and "embed" not in model.lower() and "nomic" not in model.lower():
                            self.log_issue("warning", str(config_path), f"embedding role assigned to potentially incompatible model '{model}'")
            except Exception as e:
                self.log_issue("error", str(config_path), f"config check failed: {e}")

    def check_prompt_leakage(self):
        print("Checking for prompt leakage in summaries and memory items...")
        for db in self.report_data["databases"]:
            db_path = db["path"]
            tables = db["tables"]
            if not tables:
                continue
                
            try:
                with sqlite3.connect(db_path) as conn:
                    cursor = conn.cursor()
                    if "summaries" in tables:
                        for string in LEAKAGE_STRINGS:
                            cursor.execute("SELECT id, summary FROM summaries WHERE summary LIKE ?", (f'%{string}%',))
                            for row in cursor.fetchall():
                                self.log_issue("warning", db_path, f"prompt leakage in summaries row {row[0]}", repair_available=True, repair_action=f"HIDE_CORRUPT_SUMMARY_{row[0]}", destructive=False)
                                self.report_data["prompt_leakage"].append({"table": "summaries", "row_id": row[0], "preview": row[1][:50]})
                    
                    if "memory_items" in tables:
                        for string in LEAKAGE_STRINGS:
                            cursor.execute("SELECT id, text FROM memory_items WHERE text LIKE ?", (f'%{string}%',))
                            for row in cursor.fetchall():
                                self.log_issue("warning", db_path, f"prompt leakage in memory_items row {row[0]}", repair_available=True, repair_action=f"HIDE_CORRUPT_MEMORY_{row[0]}", destructive=False)
                                self.report_data["prompt_leakage"].append({"table": "memory_items", "row_id": row[0], "preview": row[1][:50]})
            except Exception as e:
                self.log_issue("error", db_path, f"leakage check failed: {e}")

    def check_runtime_wiring(self):
        print("Checking runtime DB path wiring...")
        import ast
        
        # very basic AST parsing or grep equivalent to find where sqlite is used
        # We'll mock this for now to assume standard paths unless we can do a proper AST parse
        daemon_path = Path("./system/aniond.py")
        if daemon_path.exists():
            pass # implement real checking here
            
        pass

    def create_backup(self):
        backup_dir = Path(os.path.expanduser("~/.anion/backups/db_sanity")) / datetime.now().strftime("%Y%m%d-%H%M%S")
        backup_dir.mkdir(parents=True, exist_ok=True)
        print(f"Creating backup in {backup_dir}")
        for db in self.report_data["databases"]:
            db_path = Path(db["path"])
            if db_path.exists() and db.get("size", 0) > 0:
                shutil.copy2(db_path, backup_dir / db_path.name)
        return backup_dir

    def apply_repairs(self):
        if not any(i["repair_available"] for i in self.issues):
            print("No repairs available.")
            return

        if not self.dry_run:
            self.create_backup()

        for issue in self.issues:
            if not issue["repair_available"]:
                continue
                
            action = issue["repair_action"]
            db_path = issue["store"]
            
            if self.dry_run:
                print(f"[DRY RUN] Would apply {action} to {db_path}")
                continue
                
            try:
                with sqlite3.connect(db_path) as conn:
                    cursor = conn.cursor()
                    if action == "ENABLE_WAL":
                        cursor.execute("PRAGMA journal_mode=WAL;")
                        self.repairs_applied.append({"store": db_path, "action": action, "status": "success"})
                        print(f"Applied {action} to {db_path}")
                    elif action == "SET_SCHEMA_VERSION_1":
                        cursor.execute("PRAGMA user_version=1;")
                        self.repairs_applied.append({"store": db_path, "action": action, "status": "success"})
                        print(f"Applied {action} to {db_path}")
                    elif action == "ARCHIVE_EMPTY_THREADS":
                        cursor.execute("UPDATE semantic_threads SET status='archived' WHERE status != 'archived' AND thread_id NOT IN (SELECT thread_id FROM thread_file_edges)")
                        conn.commit()
                        self.repairs_applied.append({"store": db_path, "action": action, "status": "success"})
                        print(f"Applied {action} to {db_path}")
                    elif action == "DELETE_ORPHAN_EDGES":
                        cursor.execute("DELETE FROM thread_file_edges WHERE thread_id NOT IN (SELECT thread_id FROM semantic_threads)")
                        conn.commit()
                        self.repairs_applied.append({"store": db_path, "action": action, "status": "success"})
                        print(f"Applied {action} to {db_path}")
                    elif action == "DELETE_ZERO_BYTE_DB":
                        os.remove(db_path)
                        self.repairs_applied.append({"store": db_path, "action": action, "status": "success"})
                        print(f"Applied {action} to {db_path}")
                    elif action.startswith("HIDE_CORRUPT_SUMMARY_"):
                        row_id = action.split("_")[-1]
                        cursor.execute("UPDATE summaries SET summary='[CORRUPT_REMOVED]' WHERE id=?", (row_id,))
                        conn.commit()
                        self.repairs_applied.append({"store": db_path, "action": action, "status": "success"})
                        print(f"Applied {action} to {db_path}")
                    elif action.startswith("HIDE_CORRUPT_MEMORY_"):
                        row_id = action.split("_")[-1]
                        cursor.execute("UPDATE memory_items SET text='[CORRUPT_REMOVED]' WHERE id=?", (row_id,))
                        conn.commit()
                        self.repairs_applied.append({"store": db_path, "action": action, "status": "success"})
                        print(f"Applied {action} to {db_path}")
            except Exception as e:
                print(f"Failed to apply {action} to {db_path}: {e}")

    def generate_report(self):
        self.report_data["repairs_applied"] = self.repairs_applied
        
        with open("db_sanity_report.json", "w") as f:
            json.dump(self.report_data, f, indent=2)
            
        with open("db_sanity_report.md", "w") as f:
            f.write("# Database Sanity Report\n\n")
            f.write("## Databases Discovered\n")
            for db in self.report_data["databases"]:
                f.write(f"- `{db['path']}` (Tables: {len(db['tables'])}, Size: {db['size']})\n")
                
            f.write("\n## Issues\n")
            for issue in self.issues:
                f.write(f"- **{issue['severity'].upper()}** in `{issue['store']}`: {issue['issue']}\n")
                if issue['repair_available']:
                    f.write(f"  - Repair: `{issue['repair_action']}`\n")
                    
            f.write("\n## Prompt Leakage\n")
            for leak in self.report_data.get("prompt_leakage", []):
                f.write(f"- Table `{leak['table']}` row `{leak['row_id']}`: `{leak['preview']}...`\n")

            if self.repairs_applied:
                f.write("\n## Repairs Applied\n")
                for rep in self.repairs_applied:
                    f.write(f"- `{rep['action']}` on `{rep['store']}`: {rep['status']}\n")

        print("Generated db_sanity_report.json and db_sanity_report.md")

    def run_all(self):
        self.discover()
        self.check_integrity()
        self.check_schemas()
        self.check_prompt_leakage()
        self.check_runtime_wiring()
        if not self.dry_run or any(i["repair_available"] for i in self.issues):
            self.apply_repairs()
        self.generate_report()

def main():
    parser = argparse.ArgumentParser(description="Phase DB - Anion Database Sanity Check")
    parser.add_argument("command", choices=["scan", "check", "repair", "report"])
    parser.add_argument("--dry-run", action="store_true", help="Do not apply repairs")
    parser.add_argument("--apply", action="store_true", help="Apply repairs")
    args = parser.parse_args()
    
    checker = DBSanityChecker(dry_run=not args.apply)
    
    if args.command == "scan":
        checker.discover()
        checker.generate_report()
    elif args.command == "check":
        checker.discover()
        checker.check_integrity()
        checker.check_schemas()
        checker.check_prompt_leakage()
        checker.check_runtime_wiring()
        checker.generate_report()
    elif args.command == "repair":
        checker.discover()
        checker.check_integrity()
        checker.check_schemas()
        checker.check_prompt_leakage()
        checker.check_runtime_wiring()
        checker.apply_repairs()
        checker.generate_report()
    elif args.command == "report":
        checker.run_all()

if __name__ == "__main__":
    main()
