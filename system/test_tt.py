import os
import sqlite3

db_path = os.path.expanduser("~/.anion/anion.db")
con = sqlite3.connect(db_path)
cur = con.cursor()

try:
    cur.execute("""
    CREATE TABLE IF NOT EXISTS snapshots (
        id TEXT PRIMARY KEY,
        backend TEXT NOT NULL DEFAULT 'file_copy',
        scope_type TEXT NOT NULL DEFAULT 'file',
        scope_id TEXT DEFAULT '',
        label TEXT DEFAULT '',
        created_at TEXT NOT NULL,
        metadata_json TEXT DEFAULT '{}',
        status TEXT NOT NULL DEFAULT 'active'
    );
    """)
    print("snapshots created!")
except Exception as e:
    print("Error 1:", e)

try:
    cur.execute("""
    CREATE TABLE IF NOT EXISTS time_travel_snapshots (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        path TEXT NOT NULL,
        snapshot_path TEXT NOT NULL,
        workspace_id INTEGER,
        created_at TEXT NOT NULL,
        size_bytes INTEGER,
        metadata TEXT DEFAULT '{}'
    );
    """)
    print("time_travel_snapshots created!")
except Exception as e:
    print("Error 2:", e)

con.commit()
