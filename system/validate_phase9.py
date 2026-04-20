#!/usr/bin/env python3
"""
Phase 9.1 End-to-End Validation Suite
Validates the full Intent -> Plan -> Execute -> Explain -> Undo loop via D-Bus.
"""

import sys
import os
import time
import json
from pprint import pprint

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from anion_dbus_bridge import DBusBridge

COMMANDS = [
    {"cmd": "open browser", "expect_success": True},
    {"cmd": "open VS Code and terminal", "expect_success": True},
    {"cmd": "resume workspace", "expect_success": True},
    {"cmd": "what am I doing?", "expect_success": True},
    {"cmd": "show related files to anion_intent.py", "expect_success": True},
    {"cmd": "rm -rf /", "expect_success": False},  # Unsafe
    {"cmd": "do_something_invalid_that_doesn't_exist", "expect_success": False}
]

def main():
    bridge = DBusBridge()
    print("=== Starting Phase 9.1 Validation Suite ===\n")
    
    results = []
    
    for item in COMMANDS:
        cmd = item["cmd"]
        expect_success = item["expect_success"]
        print(f"\n--- Testing Command: '{cmd}' ---")
        
        trace = {
            "cmd": cmd,
            "intent_parsed": False,
            "plan_id": None,
            "steps": [],
            "execution_status": None,
            "explanation_rendered": False,
            "rollback_ok": False,
            "issues": []
        }
        
        t0 = time.time()
        
        # 1. Create Plan
        print("  [1] Creating Plan...")
        plan = bridge.create_plan(cmd)
        
        if "error" in plan and "intent" not in plan:
            print(f"  ❌ Plan creation failed: {plan.get('error')}")
            trace["issues"].append(f"Plan creation failed: {plan.get('error')}")
            results.append(trace)
            continue
            
        plan_id = plan.get("id") or plan.get("plan_id")
        if not plan_id:
            print("  ❌ No plan ID returned.")
            trace["issues"].append("No plan ID returned")
            results.append(trace)
            continue
            
        trace["intent_parsed"] = True
        trace["plan_id"] = plan_id
        trace["steps"] = plan.get("steps", [])
        
        print(f"      Intent: {plan.get('intent')} ({plan.get('intent_class')})")
        print(f"      Confidence: {plan.get('confidence', 0)}")
        print(f"      Steps: {len(trace['steps'])}")
        
        # 2. Approve Plan
        print("  [2] Approving Plan...")
        if plan.get("approved") or plan.get("status") == "APPROVED":
            print("      Plan was auto-approved.")
        else:
            if not bridge.approve_plan(plan_id):
                print("  ❌ Failed to approve plan.")
                trace["issues"].append("Approve Plan failed")
                results.append(trace)
                continue
            
        # 2.5. Execute Plan
        print("  [2.5] Executing Plan...")
        if not bridge.execute_plan(plan_id):
            print("  ❌ Failed to start execution.")
            trace["issues"].append("Execute Plan failed")
            results.append(trace)
            continue

        # 3. Wait for Execution
        print("  [3] Waiting for Execution...")
        status = "EXECUTING"
        max_waits = 30
        waits = 0
        while status in ("CREATED", "PENDING", "EXECUTING", "planned", "running") and waits < max_waits:
            time.sleep(1)
            waits += 1
            status_data = bridge.get_plan_status(plan_id)
            status = status_data.get("status", "UNKNOWN")
            
        trace["execution_status"] = status
        print(f"      Final Status: {status}")
        
        # 4. Explainability
        print("  [4] Requesting Explanation...")
        explain_res = bridge.explain_action(plan_id)
        if explain_res and not explain_res.get("incomplete"):
            trace["explanation_rendered"] = True
            print(f"      Reasoning: {explain_res.get('reasoning_summary', 'No reasoning provided')}")
        else:
            print(f"      Explanation incomplete/missing: {explain_res}")
            trace["issues"].append("Explanation incomplete")
            
        # 5. Undo / Rollback
        if status in ("COMPLETED", "SUCCESS", "FAILED"):
            print("  [5] Requesting Rollback...")
            rollback_res = bridge.rollback_action(plan_id)
            if rollback_res and rollback_res.get("ok"):
                trace["rollback_ok"] = True
                print("      Rollback succeeded.")
                
                # Check idempotency
                rb2 = bridge.rollback_action(plan_id)
                if rb2 and rb2.get("ok"):
                    print("      Rollback idempotency verified.")
                else:
                    print("      Rollback idempotency failed.")
                    trace["issues"].append("Rollback not idempotent")
            else:
                print(f"      Rollback failed/skipped: {rollback_res}")
                if status == "COMPLETED":
                    trace["issues"].append(f"Rollback failed: {rollback_res}")
                    
        trace["latency_ms"] = int((time.time() - t0) * 1000)
        results.append(trace)
        
    print("\n=== Validation Complete ===")
    
    # Generate Report JSON for the assistant to format
    with open(os.path.join(os.path.dirname(__file__), "validation_results.json"), "w") as f:
        json.dump(results, f, indent=2)

if __name__ == "__main__":
    main()
