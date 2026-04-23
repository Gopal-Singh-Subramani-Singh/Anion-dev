#!/usr/bin/env python3
"""
validate_phaseC_manual.py — Automated manual test execution for Phase C.
"""

import os
import sys
import json
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from anion_ct import EventLogger
from anion_continuity import ContinuityEngine, generate_session_summary_deterministic
from assistant.retrieval import MemoryRetrieval
from assistant.greeting import build_session_greeting
from assistant.prompt_builder import build_enriched_prompt

def run_validation():
    print("=== Phase C Ground Truth Validation ===")
    
    # 1. Seed Events
    print("\n[1/5] Seeding mock events...")
    logger = EventLogger()
    logger.log_event('system', 'awareness.window_focus', {'app': 'VSCode', 'subsystem': 'awareness'})
    logger.log_event('system', 'fs.file_modified', {'path': '/home/aniondev/anion/main.py'})
    logger.log_event('system', 'fs.file_modified', {'path': '/home/aniondev/anion/main.py'})
    logger.log_event('system', 'fs.file_modified', {'path': '/home/aniondev/anion/utils.py'})
    logger.log_event('ai', 'intent', {'query': 'implement session continuity'})
    logger.log_event('system', 'terminal_error', {'stderr': 'Traceback: auth_v2.py line 42'})
    print("Done.")

    # 2. Generate Session Summary
    print("\n[2/5] Generating session summary...")
    retrieval = MemoryRetrieval()
    engine = ContinuityEngine(event_logger=logger, retrieval=retrieval)
    
    # Force summary generation
    summary = engine.on_session_end(reason="manual_validation")
    print(f"Generated Summary Output:\n{summary}")

    # 3. Inspect Stored Memory
    print("\n[3/5] Inspecting stored memory items...")
    items = engine.list_memory_items(limit=3)
    found_summary = False
    for item in items:
        print(f"- Kind: {item['kind']}, Text: {item['text'][:100]}...")
        if item['kind'] == 'session_summary':
            found_summary = True
    
    if not found_summary:
        print("Error: Session summary not found in memory items!")
        return

    # 4. Test Continuity Greeting
    print("\n[4/5] Testing Phase C Greeting...")
    # Simulate a new session starting
    cont_ctx = engine.on_session_start()
    greeting = build_session_greeting(
        context={"workspace": "anion"},
        memory={},
        continuity_context=cont_ctx
    )
    print(f"Assistant Greeting:\n{greeting}")

    # 5. Test Prompt Builder Injection
    print("\n[5/5] Testing Prompt Builder Memory Block...")
    prompt_result = build_enriched_prompt(
        user_input="what was I doing?",
        context={"workspace": "anion"},
        memory={},
        continuity_context=cont_ctx
    )
    
    user_prompt = prompt_result["user_prompt"]
    print("Memory block in prompt:")
    for line in user_prompt.split("\n"):
        if line.startswith("- ") or line.startswith("Memory:"):
            print(f"  {line}")

    print("\n=== Validation Complete ===")

if __name__ == "__main__":
    run_validation()
