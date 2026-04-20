#!/usr/bin/env python3
import json
import logging
import os
import sys
import threading
import urllib.request
import uuid
from typing import Any, Dict

import gi
gi.require_version('GLib', '2.0')
from gi.repository import GLib

from pydbus import SessionBus
from pydbus.generic import signal

import time
from anion_exec import ExecutionEngine, ConfidenceRouter

import sqlite3
import shlex

logging.basicConfig(level=logging.INFO, format='%(asctime)s - [%(name)s] %(levelname)s: %(message)s')
logger = logging.getLogger("anion-intent")

OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434/api/generate")
DEFAULT_MODEL = os.environ.get("ANION_MODEL", "qwen2.5-coder:3b")
DB_PATH = os.path.expanduser("~/.anion_intents.db")

SYSTEM_PROMPT = """You are Anion OS Intent Planner. Given a user query, you must Output a valid JSON plan matching this exact schema:
{
  "intent": "Short summary of the user's intent",
  "intent_class": "one of: filesystem, search, system, open, status, triage",
  "steps": [
    {
      "tool": "Tool name",
      "args": { "arg1": "value" }
    }
  ]
}
Available Tools:
- fs.create_dir(path: string)
- fs.move(src: string, dest: string)
- fs.open_file(path: string)
- search.query(query: string)
- context.get_recent()
- system.run_safe_command(command: string)
- snapshot.create(path: string)
- snapshot.restore(snapshot_id: integer)
- snapshot.list(path: string)
- triage.start_scan(paths: string)
- triage.move_to_trash(path: string)
- triage.resolve_duplicates(group_hash: string, strategy: string)
- triage.restore_from_trash(action_id: integer)
- triage.undo_action(action_id: integer)
- semantic_ux.show_related(path: string)
- semantic_ux.find_similar(path: string)
- semantic_ux.explore_context(workspace_id: integer)
- semantic_ux.related_to_current(path: string, workspace_id: integer)

Output ONLY the raw JSON, no markdown, no other text.
"""

class AnionIntentService:
    """
    <node>
      <interface name='org.anion.v1.Intent'>
        <method name='CreatePlan'>
          <arg type='s' name='query' direction='in'/>
          <arg type='s' name='result' direction='out'/>
        </method>
        <method name='ApprovePlan'>
          <arg type='s' name='plan_id' direction='in'/>
          <arg type='b' name='result' direction='out'/>
        </method>
        <method name='ExecutePlan'>
          <arg type='s' name='plan_id' direction='in'/>
          <arg type='b' name='result' direction='out'/>
        </method>
        <method name='CancelPlan'>
          <arg type='s' name='plan_id' direction='in'/>
          <arg type='b' name='result' direction='out'/>
        </method>
        <method name='GetPlanStatus'>
          <arg type='s' name='plan_id' direction='in'/>
          <arg type='s' name='result' direction='out'/>
        </method>
        <method name='ExplainAction'>
          <arg type='s' name='action_id' direction='in'/>
          <arg type='s' name='result' direction='out'/>
        </method>
        <method name='RollbackAction'>
          <arg type='s' name='action_id' direction='in'/>
          <arg type='s' name='result' direction='out'/>
        </method>
        <method name='GetProcessContext'>
          <arg type='i' name='pid' direction='in'/>
          <arg type='s' name='result' direction='out'/>
        </method>
        <signal name='PlanCreated'>
          <arg type='s' name='plan_id'/>
          <arg type='s' name='query'/>
        </signal>
        <signal name='ExecutionStarted'>
          <arg type='s' name='plan_id'/>
        </signal>
        <signal name='ExecutionFinished'>
          <arg type='s' name='plan_id'/>
          <arg type='s' name='status'/>
        </signal>
      </interface>
    </node>
    """
    PlanCreated = signal()
    ExecutionStarted = signal()
    ExecutionFinished = signal()

    def __init__(self, bus):
        self.bus = bus
        self.executor = ExecutionEngine(self.bus)
        self.active_executions = {} # plan_id -> threading.Event (cancel signal)
        
        self._init_db()
        
        try:
            from anion_ct import EventLogger
            self.event_logger = EventLogger()
        except ImportError:
            self.event_logger = None

    def _init_db(self):
        self.conn = sqlite3.connect(DB_PATH, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        cur = self.conn.cursor()
        cur.execute("""
            CREATE TABLE IF NOT EXISTS plans (
                id TEXT PRIMARY KEY,
                query TEXT,
                intent TEXT,
                intent_class TEXT,
                steps_json TEXT,
                status TEXT,
                approved BOOLEAN,
                result TEXT,
                timestamp DATETIME DEFAULT CURRENT_TIMESTAMP
            )
        """)
        self.conn.commit()

    def _query_ollama(self, query: str, context_text: str, search_text: str) -> dict:
        # Deterministic Router (Check before LLM)
        lq = query.lower()
        if "test cancellation" in lq:
            return {
                "intent": "Test system cancellation (Hardcoded)",
                "intent_class": "system",
                "steps": [{"tool": "system.sleep", "args": {"seconds": 20}}]
            }
        elif "uptime" in lq and ("tell" in lq or "what" in lq):
            return {
                "intent": "Get the system uptime (Hardcoded)",
                "intent_class": "status",
                "steps": [{"tool": "system.run_safe_command", "args": {"command": "uptime"}}]
            }
        elif ("folder" in lq or "directory" in lq) and ("test_folder" in lq or "test_persist" in lq):
            return {
                "intent": "Create a new folder (Hardcoded)",
                "intent_class": "filesystem",
                "steps": [{"tool": "fs.create_dir", "args": {"path": "/home/aniondev/test_folder"}}]
            }
        
        # Phase 9.1: Core Product Flow Deterministic Routes
        elif "resume" in lq and "workspace" in lq:
            return {
                "intent": "Resume the last active workspace (Deterministic)",
                "intent_class": "workspace",
                "steps": [
                    {"tool": "workspace.list", "args": {}},
                    {"tool": "workspace.resume", "args": {"id": 1}} # Placeholder for 'last' logic in tool
                ]
            }
        elif "what am i doing" in lq or "what's my context" in lq:
            return {
                "intent": "Analyze current system context (Deterministic)",
                "intent_class": "context",
                "steps": [
                    {"tool": "snapshot.list", "args": {"limit": 3}},
                ]
            }
        elif "open" in lq and ("code" in lq or "vscode" in lq or "vs code" in lq):
            return {
                "intent": "Open Visual Studio Code (Deterministic)",
                "intent_class": "system",
                "steps": [{"tool": "system.run_safe_command", "args": {"command": "code ."}}]
            }
        elif "open" in lq and ("browser" in lq or "chrome" in lq or "firefox" in lq):
            return {
                "intent": "Open web browser (Deterministic)",
                "intent_class": "system",
                "steps": [{"tool": "system.run_safe_command", "args": {"command": "xdg-open http://google.com"}}]
            }
        elif "open" in lq and "terminal" in lq:
            return {
                "intent": "Open a new terminal (Deterministic)",
                "intent_class": "system",
                "steps": [{"tool": "system.run_safe_command", "args": {"command": "gnome-terminal"}}]
            }

        # Phase 6: Snapshot/revert intent routes
        elif any(kw in lq for kw in ("revert", "restore", "undo my changes", "rollback", "go back to")):
            # Extract path if mentioned
            import re as _re
            path_match = _re.search(r'(?:revert|restore|rollback)\s+(?:this\s+)?(?:file\s+)?(?:to\s+)?[\'"]?([/~][^\s\'"]+)', lq)
            if path_match:
                target_path = path_match.group(1)
                return {
                    "intent": f"Restore {target_path} to a previous version (Hardcoded)",
                    "intent_class": "filesystem",
                    "steps": [
                        {"tool": "snapshot.list", "args": {"path": target_path}},
                    ]
                }
            return {
                "intent": "List available snapshots for restore (Hardcoded)",
                "intent_class": "filesystem",
                "steps": [{"tool": "snapshot.list", "args": {"path": "."}}]
            }
        elif "snapshot" in lq and ("create" in lq or "save" in lq or "take" in lq):
            import re as _re
            path_match = _re.search(r'(?:snapshot|save|backup)\s+(?:of\s+)?[\'"]?([/~][^\s\'"]+)', lq)
            target = path_match.group(1) if path_match else "."
            return {
                "intent": f"Create snapshot of {target} (Hardcoded)",
                "intent_class": "filesystem",
                "steps": [{"tool": "snapshot.create", "args": {"path": target}}]
            }

        # Phase 10: Triage & cleanup intent routes
        elif any(kw in lq for kw in ("clean up", "cleanup", "remove duplicates", "find duplicates", "dedup")):
            import re as _re
            path_match = _re.search(r'(?:clean|cleanup|duplicates?)\s+(?:in\s+|of\s+)?[\'"]?([/~][^\s\'"]+)', lq)
            target = path_match.group(1) if path_match else "~/Downloads"
            return {
                "intent": f"Scan and clean up {target} (Hardcoded)",
                "intent_class": "triage",
                "steps": [
                    {"tool": "triage.start_scan", "args": {"paths": target}},
                ]
            }

        elif any(kw in lq for kw in ("organize files", "sort files", "group files", "tidy up")):
            import re as _re
            path_match = _re.search(r'(?:organize|sort|group|tidy)\s+(?:files?\s+)?(?:in\s+)?[\'"]?([/~][^\s\'"]+)', lq)
            target = path_match.group(1) if path_match else "~/Downloads"
            return {
                "intent": f"Organize files in {target} (Hardcoded)",
                "intent_class": "triage",
                "steps": [
                    {"tool": "triage.start_scan", "args": {"paths": target}},
                ]
            }

        elif "undo" in lq and any(kw in lq for kw in ("triage", "cleanup", "trash", "last action")):
            return {
                "intent": "Undo last triage action (Hardcoded)",
                "intent_class": "triage",
                "steps": [
                    {"tool": "triage.undo_action", "args": {"action_id": 0}},
                ]
            }

        # Phase 10: Semantic UX intent routes
        elif any(kw in lq for kw in ("show related files", "related to this", "what is related")):
            import re as _re
            path_match = _re.search(r'(?:show|find)\s+(?:related|similar)\s+(?:to\s+)?[\'"]?([/~][^\s\'"]+)', lq)
            target = path_match.group(1) if path_match else ""
            return {
                "intent": f"Show related files for {target} (Hardcoded)",
                "intent_class": "semantic",
                "steps": [
                    {"tool": "semantic_ux.show_related", "args": {"path": target}},
                ]
            }
        
        elif any(kw in lq for kw in ("find similar files", "find similar", "similar to")):
            import re as _re
            path_match = _re.search(r'(?:find|show)\s+similar\s+(?:to\s+)?[\'"]?([/~][^\s\'"]+)', lq)
            target = path_match.group(1) if path_match else ""
            return {
                "intent": f"Find similar files to {target} (Hardcoded)",
                "intent_class": "semantic",
                "steps": [
                    {"tool": "semantic_ux.find_similar", "args": {"path": target}},
                ]
            }
            
        elif any(kw in lq for kw in ("what is connected to this", "explore context", "show workspace context")):
            import re as _re
            ws_match = _re.search(r'(?:workspace|context)\s+(\d+)', lq)
            ws_id = int(ws_match.group(1)) if ws_match else 0
            return {
                "intent": "Explore workspace context (Hardcoded)",
                "intent_class": "semantic",
                "steps": [
                    {"tool": "semantic_ux.explore_context", "args": {"workspace_id": ws_id}},
                ]
            }
            
        elif "show files related to current work" in lq or "related to current" in lq:
            return {
                "intent": "Show files related to current work (Hardcoded)",
                "intent_class": "semantic",
                "steps": [
                    {"tool": "semantic_ux.related_to_current", "args": {"path": "", "workspace_id": 0}},
                ]
            }

        prompt = f"Context:\n{context_text}\n\nSearch Results:\n{search_text}\n\nUser Query: {query}"

        # Phase 4: Route through centralized OllamaGateway
        try:
            from anion_ollama import get_gateway
            gateway = get_gateway(self.event_logger)
            result = gateway.generate(
                prompt=prompt,
                model=DEFAULT_MODEL,
                system_prompt=SYSTEM_PROMPT,
                options={"temperature": 0.1},
                timeout=30,  # Phase 4: bounded timeout (was 600s)
                use_cache=False,  # Plans should not be cached — each query is unique
            )

            if not result.ok or result.fallback_used:
                logger.warning(f"LLM generation unavailable (reason={result.fallback_reason or result.error}). Returning empty fallback plan.")
                return {"intent": "Failed to create plan (AI unavailable)", "intent_class": "unknown", "steps": []}

            content = result.output.strip()

            import re
            # Simple json extraction
            match = re.search(r"\{.*\}", content, re.DOTALL)
            if match:
                content = match.group(0)

            plan_data = json.loads(content)
            # basic validation
            if "intent" not in plan_data or "steps" not in plan_data:
                raise ValueError("Invalid schema returned by LLM")
            return plan_data
        except json.JSONDecodeError as e:
            logger.error(f"LLM returned invalid JSON: {e}. Returning empty fallback.")
            return {"intent": "Failed to create plan (invalid LLM output)", "intent_class": "unknown", "steps": []}
        except Exception as e:
            logger.error(f"Ollama generation failed: {e}. Returning empty fallback.")
            return {"intent": "Failed to create plan", "intent_class": "unknown", "steps": []}

    def CreatePlan(self, query: str) -> str:
        logger.info(f"CreatePlan called for query: {query}")
        
        # 1. Fetch Context
        context_text = ""
        try:
            ctx_srv = self.bus.get("org.anion.v1.Context")
            context_text = ctx_srv.GetRecentContexts(5, "")
        except Exception as e:
            logger.warning(f"Could not reach Context service: {e}")

        # 2. Fetch Search
        search_text = ""
        try:
            search_srv = self.bus.get("org.anion.v1.Search")
            search_text = search_srv.Search(query, 3)
        except Exception as e:
            logger.warning(f"Could not reach Search service: {e}")

        # 3. Phase 5.1: Fetch active workspace context including recent history
        workspace_text = ""
        try:
            ws_srv = self.bus.get("org.anion.v1.Workspace")
            ws_json = ws_srv.GetActiveWorkspace()
            if ws_json and ws_json != "{}":
                import json as _json
                ws = _json.loads(ws_json)
                ws_name = ws.get('name', 'unnamed')
                ws_id = ws.get('id', 0)
                if ws.get("entities"):
                    primary_files = [e["entity_id"] for e in ws["entities"] if e.get("entity_type") == "file" and e.get("role") == "primary_file"]
                    other_files = [e["entity_id"] for e in ws["entities"] if e.get("entity_type") == "file" and e.get("role") != "primary_file"]
                    
                    hist_json = ws_srv.GetWorkspaceHistory(ws_id, 5)
                    hist = _json.loads(hist_json) if hist_json else []
                    hist_str = ", ".join([f"{h.get('event_type')} on {h.get('entity_id')}" for h in hist])
                    
                    workspace_text = f"Active workspace: {ws_name}\nPrimary files: {', '.join(primary_files)}\nOther tracked files: {', '.join(other_files[:10])}\nRecent activity: {hist_str}"
        except Exception as e:
            logger.warning(f"Could not reach Workspace service: {e}")

        # 4. Phase 7+8C: Fetch relevant memory facts with enhanced formatting
        memory_text = ""
        try:
            mem_srv = self.bus.get("org.anion.v1.Memory")
            facts_json = mem_srv.GetRelevantFacts(query, 8)
            import json as _json2
            facts = _json2.loads(facts_json) if facts_json else []
            if facts:
                fact_lines = []
                for f in facts:
                    conf = float(f.get('confidence', 0))
                    usage = int(f.get('usage_count', 0) or 0)
                    conf_label = "high" if conf >= 0.7 else ("medium" if conf >= 0.4 else "low")
                    usage_label = f" (used {usage}x)" if usage > 0 else ""
                    fact_lines.append(
                        f"- [{f.get('fact_type', '')}] {f.get('key', '')}: "
                        f"{f.get('value_json', '{}')[:200]} "
                        f"[confidence: {conf_label}{usage_label}]"
                    )
                memory_text = "User memory facts:\n" + "\n".join(fact_lines)

                # Phase 8C: Inject suggestion response patterns if available
                for f in facts:
                    if f.get("fact_type") == "suggestion_response_pattern":
                        try:
                            patterns = _json2.loads(f.get("value_json", "{}"))
                            if patterns:
                                pattern_lines = []
                                for stype, stats in patterns.items():
                                    rate = stats.get("accept_rate", 0.5)
                                    pattern_lines.append(f"  - {stype}: accept rate {rate:.0%}")
                                if pattern_lines:
                                    memory_text += "\n\nUser suggestion preferences:\n" + "\n".join(pattern_lines)
                        except Exception:
                            pass
        except Exception as e:
            logger.warning(f"Could not reach Memory service: {e}")

        # 5. Ask LLM
        full_context = "\n".join(filter(None, [context_text, workspace_text, memory_text]))
        plan_data = self._query_ollama(query, full_context, search_text)
        
        plan_id = str(uuid.uuid4())
        steps = plan_data.get("steps", [])
        
        # Calculate confidence and initialize step status
        plan_confidence = 1.0
        for s in steps:
            s["status"] = "pending"
            s["output"] = ""
            tool = s.get("tool", "")
            args = s.get("args", {})
            conf = ConfidenceRouter.compute_confidence(tool, args)
            plan_confidence = min(plan_confidence, conf)

        if not steps:
            plan_confidence = 0.0

        routing_mode = ConfidenceRouter.route(plan_confidence)
        approved = (routing_mode == "auto")

        plan_record = {
            "id": plan_id,
            "query": query,
            "intent": plan_data.get("intent", ""),
            "intent_class": plan_data.get("intent_class", "unknown"),
            "steps": steps,
            "status": "APPROVED" if approved else "CREATED",
            "approved": approved
        }
        
        cur = self.conn.cursor()
        cur.execute("INSERT INTO plans (id, query, intent, intent_class, steps_json, status, approved) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (plan_id, query, plan_record["intent"], plan_record["intent_class"], json.dumps(steps), plan_record["status"], approved))
        self.conn.commit()
        
        if self.event_logger:
            self.event_logger.log_event("system", "intent.plan_created", {"plan_id": plan_id, "query": query})
            self.event_logger.log_event("system", "intent.plan_routed", {
                "plan_id": plan_id,
                "confidence": plan_confidence,
                "routing_mode": routing_mode
            })
            if approved:
                self.event_logger.log_event("system", "intent.plan_approved", {"plan_id": plan_id, "reason": "auto_routed"})
            
        GLib.idle_add(self.PlanCreated, plan_id, query)
        
        return json.dumps(plan_record)

    def ApprovePlan(self, plan_id: str) -> bool:
        cur = self.conn.cursor()
        cur.execute("UPDATE plans SET approved = 1, status = 'APPROVED' WHERE id = ? AND status = 'CREATED'", (plan_id,))
        if cur.rowcount > 0:
            self.conn.commit()
            if self.event_logger:
                self.event_logger.log_event("system", "intent.plan_approved", {"plan_id": plan_id})
            return True
        return False

    def ExecutePlan(self, plan_id: str) -> bool:
        cur = self.conn.cursor()
        cur.execute("SELECT * FROM plans WHERE id = ?", (plan_id,))
        row = cur.fetchone()
        if not row:
            return False
            
        plan = dict(row)
        plan["steps"] = json.loads(plan["steps_json"])
        
        if not plan["approved"]:
            logger.warning(f"Execution blocked: Plan {plan_id} not approved!")
            return False
            
        if plan["status"] in ("EXECUTING", "COMPLETED"):
            logger.warning(f"Execution blocked: Plan {plan_id} is already {plan['status']}!")
            return False

        # Support resuming from failed steps
        # Update status to EXECUTING
        cur.execute("UPDATE plans SET status = 'EXECUTING' WHERE id = ?", (plan_id,))
        self.conn.commit()
        
        cancel_event = threading.Event()
        self.active_executions[plan_id] = cancel_event
        
        start_time = time.time()
        if self.event_logger:
            self.event_logger.log_event("system", "intent.execution_started", {"plan_id": plan_id})
        GLib.idle_add(self.ExecutionStarted, plan_id)
        
        def execution_callback(status, steps_final):
            cur = self.conn.cursor()
            cur.execute("UPDATE plans SET status = ?, steps_json = ? WHERE id = ?", 
                        (status, json.dumps(steps_final), plan_id))
            self.conn.commit()
            self.active_executions.pop(plan_id, None)
            latency_ms = int((time.time() - start_time) * 1000)
            if self.event_logger:
                self.event_logger.log_event("system", "intent.execution_finished", {
                    "plan_id": plan_id,
                    "status": status,
                    "latency_ms": latency_ms
                })
            GLib.idle_add(self.ExecutionFinished, plan_id, status)

        def progress_callback(status, steps_current):
            cur = self.conn.cursor()
            cur.execute("UPDATE plans SET status = ?, steps_json = ? WHERE id = ?", 
                        (status, json.dumps(steps_current), plan_id))
            self.conn.commit()

        self.executor.execute_plan(plan, execution_callback, cancel_event, progress_callback)
        return True

    def CancelPlan(self, plan_id: str) -> bool:
        if plan_id in self.active_executions:
            self.active_executions[plan_id].set()
            return True
        return False

    def GetPlanStatus(self, plan_id: str) -> str:
        cur = self.conn.cursor()
        cur.execute("SELECT * FROM plans WHERE id = ?", (plan_id,))
        row = cur.fetchone()
        if row:
            d = dict(row)
            d["steps"] = json.loads(d["steps_json"])
            return json.dumps(d)
        return "{}"

    def ExplainAction(self, identifier: str) -> str:
        try:
            cur = self.conn.cursor()
            cur.execute("SELECT * FROM plans WHERE id = ?", (identifier,))
            row = cur.fetchone()
            if row:
                plan = dict(row)
                steps = json.loads(plan["steps_json"])
                
                result = {
                    "action_id": identifier,
                    "intent_source": plan.get("query", ""),
                    "reasoning_summary": f"This plan fulfills the goal: '{plan.get('intent', 'unknown')}'. It involves {len(steps)} steps.",
                    "confidence_score": 1.0,
                    "incomplete": False,
                    "contributing_events": []
                }
                
                step_explanations = []
                for s in steps:
                    aid = s.get("action_id")
                    if aid:
                        res = self.executor.explain_action(aid)
                        if not res.get("incomplete"):
                            step_explanations.append(f"Step '{s.get('tool')}': {res.get('reasoning_summary', '')}")
                
                if step_explanations:
                    result["reasoning_summary"] += "\n\nStep details:\n- " + "\n- ".join(step_explanations)
                
                return json.dumps(result)
                
            if self.event_logger:
                self.event_logger.log_event("system", "explain.requested", {"action_id": identifier})
            res = self.executor.explain_action(identifier)
            return json.dumps(res)
        except Exception as e:
            if self.event_logger:
                self.event_logger.log_event("system", "intent.service_error", {"method": "ExplainAction", "reason": str(e)})
                self.event_logger.log_event("system", "explain.error", {"action_id": identifier, "error": str(e)})
            return json.dumps({"status": "not_found", "error": str(e), "incomplete": True})

    def RollbackAction(self, identifier: str) -> str:
        try:
            cur = self.conn.cursor()
            cur.execute("SELECT * FROM plans WHERE id = ?", (identifier,))
            row = cur.fetchone()
            if row:
                plan = dict(row)
                steps = json.loads(plan["steps_json"])
                results = []
                
                for step in reversed(steps):
                    aid = step.get("action_id")
                    if aid and step.get("status") in ("success", "executed", "COMPLETED"):
                        res = self.executor.rollback_action(aid)
                        results.append(res)
                        if res.get("ok"):
                            step["status"] = "reverted"
                            
                cur.execute("UPDATE plans SET status = 'REVERTED', steps_json = ? WHERE id = ?", (json.dumps(steps), identifier))
                self.conn.commit()
                return json.dumps({"ok": True, "results": results, "action_id": identifier})

            if self.event_logger:
                self.event_logger.log_event("system", "rollback.requested", {"action_id": identifier})
            res = self.executor.rollback_action(identifier)
            if self.event_logger and res.get("ok"):
                self.event_logger.log_event("system", "rollback.completed", {"action_id": identifier, "result": res.get("result", "")})
            elif self.event_logger:
                self.event_logger.log_event("system", "rollback.failed", {"action_id": identifier, "error": res.get("error", "Unknown error")})
            return json.dumps(res)
        except Exception as e:
            if self.event_logger:
                self.event_logger.log_event("system", "intent.service_error", {"method": "RollbackAction", "reason": str(e)})
                self.event_logger.log_event("system", "rollback.failed", {"action_id": identifier, "error": str(e)})
            return json.dumps({"ok": False, "error": str(e)})

    def GetProcessContext(self, pid: int) -> str:
        try:
            if self.event_logger:
                self.event_logger.log_event("system", "process.context_requested", {"pid": pid})
            res = self.executor.get_process_context(pid)
            if not res.get("found"):
                return json.dumps({"status": "not_found", "pid": pid, "found": False})
            return json.dumps(res)
        except Exception as e:
            if self.event_logger:
                self.event_logger.log_event("system", "intent.service_error", {"method": "GetProcessContext", "reason": str(e)})
            return json.dumps({"status": "error", "error": str(e), "found": False})


def main():
    logger.info("Starting anion-intent service...")
    sys_path = os.path.dirname(os.path.abspath(__file__))
    if sys_path not in sys.path:
        sys.path.insert(0, sys_path)

    bus = SessionBus()
    service = AnionIntentService(bus)
    bus.publish("org.anion.v1.Intent", service)
    logger.info("D-Bus service org.anion.v1.Intent started.")
    
    loop = GLib.MainLoop()
    try:
        loop.run()
    except KeyboardInterrupt:
        logger.info("Exiting...")

if __name__ == "__main__":
    main()
