#!/usr/bin/env python3
"""
Phase S + Cx Validation Walkthrough
Simulates file edits, thread clustering, and cross-device continuity.
"""

import os
import sys
import time
import json
import sqlite3

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from anion_ct import EventLogger
from semantic_threads import SemanticThreadEngine
from assistant.cross_device import CrossDeviceEngine
from semantic_thread_ux import SemanticThreadUX
from semantic_time_views import TemporalViewEngine

# Colors for nice output
class Colors:
    CYAN = '\033[96m'
    GREEN = '\033[92m'
    YELLOW = '\033[93m'
    BLUE = '\033[94m'
    MAGENTA = '\033[95m'
    RESET = '\033[0m'
    BOLD = '\033[1m'

def print_step(title):
    print(f"\n{Colors.MAGENTA}{Colors.BOLD}=== {title} ==={Colors.RESET}")

def main():
    print(f"{Colors.CYAN}{Colors.BOLD}Starting Anion Phase S + Cx Simulation{Colors.RESET}")
    print("Initializing in-memory database...")
    
    # Use memory DB for clean test
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    import threading
    lock = threading.RLock()
    
    logger = EventLogger()
    logger._conn = conn
    logger._lock = lock
    
    thread_engine = SemanticThreadEngine(conn, lock, logger)
    cd_engine = CrossDeviceEngine(conn, [{"device_id": "device_desktop", "device_name": "Studio Mac", "device_role": "desktop"}])
    time_engine = TemporalViewEngine(thread_engine, logger)
    ux = SemanticThreadUX(None, thread_engine)
    
    # --- STEP 1: Phase S - File Clustering ---
    print_step("STEP 1: Phase S - Simulating Local File Edits")
    print("User is editing three related files locally on their desktop...")
    
    # Mocking `update_threads_for_file` calls
    ctx = {"workspace": "anion-dev"}
    
    # Needs some mocked 'recent co-files' in the engine to cluster properly, so we bypass and create directly
    thread_id = thread_engine._create_thread_from_files(
        ["main.py", "utils.py", "config.json"],
        {
            "main.py": "/src/main.py",
            "utils.py": "/src/utils.py",
            "config.json": "/src/config.json"
        },
        ctx,
        time.time()
    )
    
    # Auto-record cross-device activity (what you just wired up in GAP 9)
    thread_engine._record_cross_device_activity(thread_id, "/src/main.py", ctx)
    
    print(f"{Colors.GREEN}✓ Thread Created!{Colors.RESET}")
    thread = thread_engine.get_thread(thread_id)
    print(f"  ID: {thread['thread_id']}")
    print(f"  Name: {thread['thread_name']}")
    files_list = [f.get('canonical_path', str(f)) for f in thread_engine.get_thread_files(thread_id)]
    print(f"  Files: {', '.join(files_list)}")
    
    # --- STEP 3: Phase Cx - Simulating Cross Device ---
    print_step("STEP 2: Phase Cx - Simulating Cross-Device Activity")
    print("User steps away and opens their laptop on the train...")
    
    # Switch active device internally
    cd_engine.device_id = "device_laptop"
    
    # Simulate activity on laptop for the same thread
    cd_engine.record_thread_activity(thread_id, {
        "files": ["/src/main.py", "/src/auth.py"],
        "confidence": 0.85,
        "workspace": "anion-dev"
    })
    
    print(f"{Colors.GREEN}✓ Activity recorded on laptop.{Colors.RESET}")
    print("Retrieving CrossDeviceEngine activity feed for this thread:")
    for act in cd_engine.get_thread_activity(thread_id):
        name = act.get('device_name', act['device_id'])
        print(f"  - Device: {name} | Files: {act['files']}")
    
    # --- STEP 4: Phase Cx - Conflict & Resume Detection ---
    print_step("STEP 4: Phase Cx - Resume & Ambient Signaling")
    print("User returns to their desktop...")
    cd_engine.device_id = "device_desktop" # We are back on the main machine
    
    # 1. Check Ambient Bar
    ambient_label = cd_engine.build_ambient_label({"thread_id": thread_id, "thread_name": thread['thread_name'], "workspace": "anion-dev"})
    print(f"\n{Colors.YELLOW}[UI] Ambient Bar Update:{Colors.RESET}")
    print(f"  {ambient_label}")
    
    # 2. Check Resume Card
    resume = cd_engine.detect_cross_device_resume({
        "thread_id": thread_id,
        "confidence": 0.9,
        "workspace": "anion-dev"
    })
    print(f"\n{Colors.YELLOW}[UI] Suggestion Engine Surface:{Colors.RESET}")
    print(f"  {resume['message']}")
    print(f"  Action: {resume['action']}")
    
    # 3. Simulate Conflict
    print("\nSimulating divergent work (editing different files concurrently without syncing)...")
    cd_engine.record_thread_activity(thread_id, {"files": ["/src/db.py"]}) # Local desktop edit
    
    conflict = cd_engine.detect_cross_device_conflict(thread_id)
    print(f"\n{Colors.YELLOW}[UI] Conflict Detected!{Colors.RESET}")
    print(f"  {conflict['message']}")
    print("  Compare View:")
    for line in conflict['formatted_compare'].split('\n'):
        print(f"    {line}")

    print(f"\n{Colors.CYAN}{Colors.BOLD}Simulation Complete.{Colors.RESET}")

if __name__ == "__main__":
    main()
