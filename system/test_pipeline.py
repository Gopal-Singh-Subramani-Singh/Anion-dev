#!/usr/bin/env python3
import os
import time
import subprocess
import sqlite3
import json

from anion_ct import EventLogger
from anion_search_cli import main as cli_main

TEST_DIR = os.path.expanduser("~/anion/test_semantic")
DB_PATH = os.path.expanduser("~/.anion/context/events.db")

def query_db(sql, args=()):
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()
    cur.execute(sql, args)
    rows = [dict(r) for r in cur.fetchall()]
    conn.close()
    return rows

def main():
    print("--- Setting up test environment ---")
    os.makedirs(TEST_DIR, exist_ok=True)
    test_file = os.path.join(TEST_DIR, "integration_test.txt")
    
    # Start the services in quickly-terminating mode or just run them in background
    print("Starting pipeline services...")
    p_watch = subprocess.Popen(["./anion_fs_watch.py"])
    p_extract = subprocess.Popen(["./anion_extract.py"])
    p_embed = subprocess.Popen(["./anion_embed.py"])
    p_search = subprocess.Popen(["./anion_search_dbus.py"])

    time.sleep(2) # Wait for watchers to start

    with open(test_file, "w") as f:
        f.write("This is a semantic search integration test. It contains unique words like quetzalcoatlus and brachiosaurus.")

    print(f"Created test file at {test_file}")

    try:
        print("Waiting for indexing to complete (approx 10 seconds)...")
        time.sleep(10)

        print("--- Checking DB state ---")
        files = query_db("SELECT * FROM files WHERE path = ?", (test_file,))
        print(f"Files found: {len(files)}")
        if files:
            file_id = files[0]["id"]
            chunks = query_db("SELECT * FROM chunks WHERE file_id = ?", (file_id,))
            print(f"Chunks found: {len(chunks)}")
            if chunks:
                chunk_id = chunks[0]["id"]
                embeddings = query_db("SELECT * FROM embeddings WHERE chunk_id = ?", (chunk_id,))
                print(f"Embeddings found: {len(embeddings)}")
        
        print("\n--- Testing Search CLI ---")
        try:
            subprocess.run(["./anion_search_cli.py", "quetzalcoatlus"], check=True)
        except subprocess.CalledProcessError:
            print("CLI search failed.")
            
    finally:
        print("Cleaning up...")
        p_watch.terminate()
        p_extract.terminate()
        p_embed.terminate()
        p_search.terminate()
        
        if os.path.exists(test_file):
            os.remove(test_file)
        if os.path.exists(TEST_DIR):
            os.rmdir(TEST_DIR)

if __name__ == "__main__":
    main()
