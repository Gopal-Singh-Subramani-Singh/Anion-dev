#!/usr/bin/env python3
import os
import sys
import json
import subprocess
import time

# Ensure we are in the right directory
os.chdir(os.path.expanduser("~/anion/system"))

from anion_ct import EventLogger
import anion_fs as fs

def test_semantic_routing():
    logger = EventLogger()
    print("--- Testing Semantic Routing in anion_fs.py ---")
    
    # We need the D-Bus service running for this to work
    print("Starting D-Bus search service in background...")
    dbus_proc = subprocess.Popen(["python3", "anion_search_dbus.py"])
    time.sleep(2) # Give it a moment to start
    
    try:
        query = "quetzalcoatlus"
        print(f"Executing search for: {query}")
        
        # This should now call the D-Bus service
        res = fs.files_search(logger, query, k=5, mode="hybrid")
        
        print(f"Result OK: {res.get('ok')}")
        if res.get("ok"):
            rows = res.get("data", {}).get("rows", [])
            print(f"Found {len(rows)} results.")
            for i, row in enumerate(rows):
                print(f"{i+1}. {row.get('path')} (Score: {row.get('score')})")
                print(f"   Preview: {row.get('preview')[:100]}...")
        else:
            print(f"Error: {res.get('error')}")
            
    finally:
        print("Stopping D-Bus service...")
        dbus_proc.terminate()

if __name__ == "__main__":
    test_semantic_routing()
