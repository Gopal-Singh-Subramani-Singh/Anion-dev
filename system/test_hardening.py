#!/usr/bin/env python3
import os
import sys
import time
import json
import sqlite3
import subprocess
import urllib.parse
from pydbus import SessionBus

# Configuration
TEST_FILE = os.path.realpath(os.path.expanduser("~/anion/test_hardening_file.txt"))
MOUNT_POINT = "/semantic"
DB_PATH = os.path.expanduser("~/.anion/context/events.db")

def run_cmd(cmd):
    try:
        return subprocess.run(cmd, shell=True, capture_output=True, text=True)
    except Exception as e:
        return str(e)

def get_db_count(table, where="1=1"):
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute(f"SELECT COUNT(*) FROM {table} WHERE {where}")
    count = cur.fetchone()[0]
    conn.close()
    return count

def test_readonly():
    print("[TEST] Verifying FUSE read-only enforcement...")
    # Try to create a file in /semantic/search
    res = run_cmd(f"touch {MOUNT_POINT}/search/test_write")
    if "Read-only file system" in res.stderr:
        print("  [OK] touch failed with EROFS")
    else:
        print(f"  [FAIL] touch didn't fail as expected: {res.stderr}")

    # Try to delete something
    res = run_cmd(f"rm {MOUNT_POINT}/search/some_non_existent")
    if "Read-only file system" in res.stderr:
         print("  [OK] rm failed with EROFS")
    else:
         print(f"  [FAIL] rm didn't fail as expected: {res.stderr}")

def test_security():
    print("[TEST] Verifying FUSE path security (traversal block)...")
    res = run_cmd(f"ls {MOUNT_POINT}/search/..%2f..%2fetc")
    # Our implementation should block this. If it's blocked, it might return ENOENT or similar depending on how shell handles it.
    if res.returncode != 0:
        print("  [OK] Path traversal blocked (ls returned error)")
    else:
        print("  [FAIL] Path traversal might be successful")

def test_indexing_pipeline():
    print("[TEST] Verifying backend indexing pipeline (normalization + deletion)...")
    # 1. Create a file
    with open(TEST_FILE, "w") as f:
        f.write("This is a hardening test file for Anion semantic search.")
    
    print(f"  Wait for indexing of {TEST_FILE}...")
    time.sleep(20) # Give it time to watch, extract, embed
    
    # Check if indexed
    count = get_db_count("file_meta", f"path LIKE '%test_hardening_file.txt'")
    if count > 0:
        print("  [OK] File indexed successfully")
    else:
        print("  [FAIL] File not found in file_meta")

    # 2. Test Deterministic Ranking
    print("  Verifying deterministic ranking...")
    bus = SessionBus()
    search = bus.get("org.anion.v1.Search", "/org/anion/v1/Search")
    res1 = search.Search("hardening test", 5)
    res2 = search.Search("hardening test", 5)
    if res1 == res2 and res1 != "[]":
        print("  [OK] Search results are identical (deterministic)")
    else:
        print("  [FAIL] Search results differ between consecutive identical calls")

    # 3. Test Deletion Cleanup
    print("  Verifying deletion cleanup...")
    os.remove(TEST_FILE)
    print("  Wait for deletion event processing...")
    time.sleep(5)
    
    count = get_db_count("file_meta", f"path LIKE '%test_hardening_file.txt'")
    if count == 0:
        print("  [OK] File metadata cleaned up from DB")
    else:
        print(f"  [FAIL] File still present in DB after deletion ({count} rows)")
        
    chunk_count = get_db_count("chunks", f"snippet LIKE '%hardening test%'")
    if chunk_count == 0:
        print("  [OK] Chunks cleaned up from DB")
    else:
        print(f"  [FAIL] Chunks still present in DB ({chunk_count} rows)")

def test_caching():
    print("[TEST] Verifying caching and invalidation...")
    bus = SessionBus()
    search = bus.get("org.anion.v1.Search", "/org/anion/v1/Search")
    
    # Trigger a query
    t1_start = time.time()
    search.Search("anion", 5)
    t1_end = time.time()
    
    # Second call should be faster (cached)
    t2_start = time.time()
    search.Search("anion", 5)
    t2_end = time.time()
    
    dur1 = (t1_end - t1_start) * 1000
    dur2 = (t2_end - t2_start) * 1000
    print(f"  Query 1: {dur1:.2f}ms, Query 2: {dur2:.2f}ms")
    if dur2 < dur1 * 0.5 or dur2 < 10: # Cached should be significantly faster
        print("  [OK] Cache hit suspected (much faster)")
    else:
        print("  [FAIL] Cache hit not apparent")

if __name__ == "__main__":
    test_readonly()
    test_security()
    test_indexing_pipeline()
    test_caching()
