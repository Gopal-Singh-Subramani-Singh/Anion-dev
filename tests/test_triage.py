import os
import sqlite3

db_path = os.path.expanduser("~/.anion/anion.db")
con = sqlite3.connect(db_path)
cur = con.cursor()

try:
    cur.execute("""
    CREATE TABLE IF NOT EXISTS triage_scans (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        path TEXT NOT NULL,
        started_at TEXT NOT NULL,
        completed_at TEXT,
        files_scanned INTEGER DEFAULT 0,
        duplicates_found INTEGER DEFAULT 0,
        suggestions_generated INTEGER DEFAULT 0,
        status TEXT NOT NULL DEFAULT 'running'
                CHECK(status IN ('running','completed','failed')),
        metadata TEXT DEFAULT '{}'
    );
    """)
    print("triage_scans created!")
except Exception as e:
    print("Error 1:", e)

try:
    cur.execute("""
    CREATE TABLE IF NOT EXISTS triage_file_cache (
        path TEXT PRIMARY KEY,
        sha256 TEXT NOT NULL,
        phash TEXT DEFAULT '',
        size INTEGER NOT NULL,
        mtime REAL NOT NULL,
        atime REAL DEFAULT 0.0,
        file_type TEXT DEFAULT 'unknown',
        category TEXT DEFAULT '',
        scanned_at TEXT NOT NULL
    );
    """)
    print("triage_file_cache created!")
except Exception as e:
    print("Error 2:", e)

try:
    cur.execute("""
    CREATE TABLE IF NOT EXISTS triage_actions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        action_type TEXT NOT NULL
                    CHECK(action_type IN ('move','trash','tag','group','link','restore')),
        source_path TEXT NOT NULL,
        dest_path TEXT DEFAULT '',
        metadata TEXT DEFAULT '{}',
        status TEXT NOT NULL DEFAULT 'pending'
                CHECK(status IN ('pending','executed','undone','failed')),
        created_at TEXT NOT NULL,
        executed_at TEXT,
        undone_at TEXT
    );
    """)
    print("triage_actions created!")
except Exception as e:
    print("Error 3:", e)

con.commit()
