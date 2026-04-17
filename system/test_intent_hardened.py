import sqlite3
import json
import os
import time
import sys
import pytest
from pydbus import SessionBus

def test_persistence_and_steps():
    bus = SessionBus()
    try:
        intent_srv = bus.get("org.anion.v1.Intent")
    except Exception:
        pytest.skip("org.anion.v1.Intent service is not running.")
    
    print("Testing CreatePlan (Persistence)...")
    res = intent_srv.CreatePlan("create a folder called test_persist")
    plan = json.loads(res)
    plan_id = plan["id"]
    
    # Check SQLite directly
    db_path = os.path.expanduser("~/.anion_intents.db")
    conn = sqlite3.connect(db_path)
    cur = conn.cursor()
    cur.execute("SELECT * FROM plans WHERE id = ?", (plan_id,))
    row = cur.fetchone()
    assert row is not None, "Plan not found in SQLite"
    print("✅ Plan persisted in SQLite.")

    print("Testing Approve and Execute (Step Tracking)...")
    intent_srv.ApprovePlan(plan_id)
    intent_srv.ExecutePlan(plan_id)
    
    # Poll for step updates
    for _ in range(10):
        status = json.loads(intent_srv.GetPlanStatus(plan_id))
        steps = status.get("steps", [])
        if any(s.get("status") == "success" for s in steps):
            print("✅ Step status updated to 'success'.")
            break
        time.sleep(1)
    else:
        raise Exception("Step status did not update to success")

def test_command_safety():
    bus = SessionBus()
    try:
        intent_srv = bus.get("org.anion.v1.Intent")
    except Exception:
        pytest.skip("org.anion.v1.Intent service is not running.")
    
    print("Testing Command Safety (Allowlist/Shlex)...")
    # This query will trigger a deterministic fallback in my logic for testing if needed, 
    # but I'll manually create a plan with a dangerous command to test the executor.
    
    # Actually, execute_plan uses the plan passed to it.
    # I'll try to execute a plan with 'rm -rf' via DBus if I could, but CreatePlan is the entry.
    # Let's test the ExecutionEngine directly in a script.
    
    from system.anion_exec import ExecutionEngine
    engine = ExecutionEngine(bus=bus)
    
    print("  - Testing blocked command 'rm'...")
    try:
        engine._run_tool("system.run_safe_command", {"command": "rm -rf /"})
        raise Exception("FAILED: rm -rf should be blocked")
    except ValueError as e:
        print(f"  ✅ Caught expected error: {e}")

    print("  - Testing blocked char ';'...")
    try:
        engine._run_tool("system.run_safe_command", {"command": "uptime ; ls"})
        raise Exception("FAILED: semicolon should be blocked")
    except ValueError as e:
        print(f"  ✅ Caught expected error: {e}")

    print("  - Testing allowlisted command 'uptime'...")
    res = engine._run_tool("system.run_safe_command", {"command": "uptime"})
    print(f"  - Output: {res}")
    assert "load average" in res
    print("  ✅ Allowlisted command passed.")

if __name__ == "__main__":
    try:
        test_command_safety()
        test_persistence_and_steps()
        print("\n🏆 All Hardening Tests Passed!")
    except Exception as e:
        print(f"\n❌ Test Failed: {e}")
        sys.exit(1)
