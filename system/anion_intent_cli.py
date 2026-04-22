#!/usr/bin/env python3
import json
import sys
import time
from pydbus import SessionBus
from gi.repository import GLib

def main():
    if len(sys.argv) < 2:
        print("Usage: anion \"<natural language query>\"")
        sys.exit(1)

    query = " ".join(sys.argv[1:])
    bus = SessionBus()
    
    try:
        intent_srv = bus.get("org.anion.v1.Intent")
    except Exception as e:
        print(f"Error: Could not connect to org.anion.v1.Intent. Is the service running? ({e})")
        sys.exit(1)

    print("🤖 Planning...")
    plan_json = intent_srv.CreatePlan(query)
    plan = json.loads(plan_json)

    if not plan.get("steps"):
        print("Empty plan returned. Could not determine intent.")
        sys.exit(0)

    print(f"\n🆔 Plan ID: {plan.get('id')}")
    print(f"🧠 Intent: {plan.get('intent')} [{plan.get('intent_class')}]")
    print("\n📋 Proposed Steps:")
    for i, step in enumerate(plan.get("steps")):
        print(f"  {i+1}. [{step.get('status', 'pending')}] Tool: {step.get('tool')}")
        for k, v in step.get('args', {}).items():
            print(f"       {k}: {v}")

    print("\n")
    ans = input("Do you approve this plan? [y/N] ").strip().lower()
    if ans not in ("y", "yes"):
        print("Plan rejected. Exiting.")
        sys.exit(0)

    # Approve and execute
    plan_id = plan.get("id")
    if not intent_srv.ApprovePlan(plan_id):
        # Maybe it's already approved? Check status
        status_json = intent_srv.GetPlanStatus(plan_id)
        if json.loads(status_json).get("status") != "APPROVED":
            print("Failed to approve plan.")
            sys.exit(1)
        
    print("🚀 Executing...")
    if not intent_srv.ExecutePlan(plan_id):
        # Might already be executing?
        pass

    # Poll status
    last_step_idx = -1
    while True:
        status_json = intent_srv.GetPlanStatus(plan_id)
        current_plan = json.loads(status_json)
        status = current_plan.get("status")
        steps = current_plan.get("steps", [])

        # Show step updates
        for i, step in enumerate(steps):
            s = step.get("status")
            if s in ("success", "failed", "running") and i > last_step_idx:
                print(f"  Step {i+1}: {s.upper()} - {tool_summary(step)}")
                if s in ("success", "failed"):
                    last_step_idx = i

        if status == "COMPLETED":
            print("\n✅ Execution completed successfully.")
            break
        elif status == "FAILED":
            print("\n❌ Execution failed.")
            break
        elif status == "CANCELLED":
            print("\n⚠️ Execution cancelled.")
            break
        
        time.sleep(0.5)

def tool_summary(step):
    tool = step.get("tool")
    args = step.get("args", {})
    if tool == "fs.create_dir": return f"Create directory: {args.get('path')}"
    if tool == "fs.list_dir": return f"List directory: {args.get('path')}"
    if tool == "system.run_safe_command": return f"Run command: '{args.get('command')}'"
    return tool

if __name__ == "__main__":
    main()
