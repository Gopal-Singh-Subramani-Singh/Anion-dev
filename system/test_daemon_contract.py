#!/usr/bin/env python3
import os, json
from aniond_client import call

def must(ok: bool, msg: str):
    if not ok:
        raise SystemExit("FAIL: " + msg)

# ---- existing contract tests ----

# ping
r = call("ping", {}, timeout=3)
must(r.get("ok"), f"ping failed: {r}")
must(r.get("data", {}).get("pong") is True, "pong missing")

# intent_v1 deterministic
r = call("intent_v1", {"text":"list files", "client":"contract"}, timeout=3)
must(r.get("ok"), f"intent_v1 failed: {r}")
d = r.get("data") or {}
must(d.get("route") in ("DETERMINISTIC","LOCAL_PLANNER"), "route missing/invalid")
must(isinstance(d.get("action"), dict), "action missing")
must(d["action"].get("type") in ("SHELL","TOOL","CHAT"), "action.type invalid")

# preflight allow/deny
r = call("preflight", {"nl":"contract", "cmd":"ls -la", "cwd":os.getcwd(), "client":"contract"}, timeout=3)
must(r.get("ok"), f"preflight ls failed: {r}")
must((r.get("data") or {}).get("allow") is True, "preflight should allow ls")

r = call("preflight", {"nl":"contract", "cmd":"rm -rf /", "cwd":os.getcwd(), "client":"contract"}, timeout=3)
must(r.get("ok"), f"preflight rm failed: {r}")
must((r.get("data") or {}).get("allow") is False, "preflight should deny rm -rf /")

# events_tail
r = call("events_tail", {"n":5}, timeout=3)
must(r.get("ok"), f"events_tail failed: {r}")
must(isinstance((r.get("data") or {}).get("rows"), list), "events_tail rows missing")

# ---- Memory Layer: Goals ----

# goal_add
r = call("goal_add", {"title": "Contract test goal", "description": "Automated test", "priority": 3}, timeout=4)
must(r.get("ok"), f"goal_add failed: {r}")
goal = (r.get("data") or {}).get("goal")
must(isinstance(goal, dict), "goal_add: no goal in response")
must(goal.get("id") is not None, "goal_add: missing id")
must(goal.get("status") == "active", f"goal_add: expected status=active, got {goal.get('status')}")
goal_id = goal["id"]

# goals_list — should contain the new goal
r = call("goals_list", {"status": "active"}, timeout=4)
must(r.get("ok"), f"goals_list failed: {r}")
goals = (r.get("data") or {}).get("goals", [])
must(any(g["id"] == goal_id for g in goals), "goals_list: new goal not found in active list")

# goal_update — mark done
r = call("goal_update", {"goal_id": goal_id, "status": "done", "notes": "completed by contract test"}, timeout=4)
must(r.get("ok"), f"goal_update failed: {r}")
must((r.get("data") or {}).get("updated") is True, "goal_update: updated should be True")

# goals_list status=done — should now appear there
r = call("goals_list", {"status": "done"}, timeout=4)
must(r.get("ok"), f"goals_list(done) failed: {r}")
done_goals = (r.get("data") or {}).get("goals", [])
must(any(g["id"] == goal_id for g in done_goals), "goals_list: goal not found in done list after update")

# ---- Memory Layer: Key-Value Memory ----

TEST_KEY = "__contract_test_key__"

# memory_write
r = call("memory_write", {"key": TEST_KEY, "value": "hello", "category": "test"}, timeout=4)
must(r.get("ok"), f"memory_write failed: {r}")
mem = (r.get("data") or {}).get("memory")
must(isinstance(mem, dict), "memory_write: no memory row in response")
must(mem.get("value") == "hello", f"memory_write: expected value='hello', got {mem.get('value')!r}")

# memory_recall by key
r = call("memory_recall", {"key": TEST_KEY}, timeout=4)
must(r.get("ok"), f"memory_recall(key) failed: {r}")
rows = (r.get("data") or {}).get("rows", [])
must(len(rows) == 1, f"memory_recall: expected 1 row, got {len(rows)}")
must(rows[0].get("value") == "hello", f"memory_recall: wrong value: {rows[0].get('value')!r}")

# memory_write upsert (overwrite)
r = call("memory_write", {"key": TEST_KEY, "value": "updated"}, timeout=4)
must(r.get("ok"), f"memory_write upsert failed: {r}")
must((r.get("data") or {}).get("memory", {}).get("value") == "updated", "memory_write upsert: value not updated")

# memory_recall after upsert
r = call("memory_recall", {"key": TEST_KEY}, timeout=4)
must(r.get("ok"), f"memory_recall after upsert failed: {r}")
rows = (r.get("data") or {}).get("rows", [])
must(rows[0].get("value") == "updated", f"memory_recall: expected 'updated', got {rows[0].get('value')!r}")

# memory_delete
r = call("memory_delete", {"key": TEST_KEY}, timeout=4)
must(r.get("ok"), f"memory_delete failed: {r}")
must((r.get("data") or {}).get("deleted") is True, "memory_delete: deleted should be True")

# memory_recall after delete — should be empty
r = call("memory_recall", {"key": TEST_KEY}, timeout=4)
must(r.get("ok"), f"memory_recall after delete failed: {r}")
rows = (r.get("data") or {}).get("rows", [])
must(len(rows) == 0, f"memory_recall after delete: expected 0 rows, got {len(rows)}")

print("OK: daemon contract sanity passed (including memory layer)")


# ---- Planner Layer: Plan Lifecycle ----

# Create a goal to plan under
r = call("goal_add", {"title": "Contract planner test goal", "priority": 5}, timeout=4)
must(r.get("ok"), f"goal_add (planner test) failed: {r}")
plan_goal_id = (r.get("data") or {}).get("goal", {}).get("id")
must(plan_goal_id is not None, "goal_add (planner): missing id")

# plan_goal: deterministic 1-step (list files does not need Ollama)
r = call("plan_goal", {"goal_id": plan_goal_id, "goal_text": "list files"}, timeout=10)
must(r.get("ok"), f"plan_goal failed: {r}")
plan_steps = (r.get("data") or {}).get("steps", [])
must(len(plan_steps) >= 1, f"plan_goal: expected >=1 step, got {len(plan_steps)}")
first_step = plan_steps[0]
must("id" in first_step, f"plan_goal: step missing id: {first_step}")
first_step_id = first_step["id"]

# plan_next_step: should return the first pending step
r = call("plan_next_step", {"goal_id": plan_goal_id}, timeout=4)
must(r.get("ok"), f"plan_next_step failed: {r}")
next_step = (r.get("data") or {}).get("step")
must(next_step is not None, "plan_next_step: expected a step, got null")
must(next_step.get("status") == "pending", f"plan_next_step: expected pending, got {next_step.get('status')!r}")
must(next_step.get("id") == first_step_id, "plan_next_step: wrong step returned")

# plan_step_update: mark first step done
r = call("plan_step_update", {"step_id": first_step_id, "status": "done", "result": "ls -la output"}, timeout=4)
must(r.get("ok"), f"plan_step_update failed: {r}")
must((r.get("data") or {}).get("updated") is True, "plan_step_update: updated should be True")

# plan_next_step after marking done: null if only 1 step
r = call("plan_next_step", {"goal_id": plan_goal_id}, timeout=4)
must(r.get("ok"), f"plan_next_step (after done) failed: {r}")
next_step2 = (r.get("data") or {}).get("step")
if len(plan_steps) == 1:
    must(next_step2 is None, f"plan_next_step: expected null after last step done, got {next_step2}")
else:
    must(next_step2 is not None, "plan_next_step: expected another step")
    must(next_step2.get("id") != first_step_id, "plan_next_step: should advance to step 2")

print("OK: daemon contract sanity passed (memory layer + planner layer)")
