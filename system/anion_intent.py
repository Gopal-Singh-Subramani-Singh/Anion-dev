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

from anion_exec import ExecutionEngine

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
  "intent_class": "one of: filesystem, search, system, open, status",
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
        elif ("folder" in lq or "directory" in lq) and "test_folder" in lq:
            return {
                "intent": "Create a new folder (Hardcoded)",
                "intent_class": "filesystem",
                "steps": [{"tool": "fs.create_dir", "args": {"path": "/home/anion/test_folder"}}]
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

        prompt = f"Context:\n{context_text}\n\nSearch Results:\n{search_text}\n\nUser Query: {query}"
        
        body = json.dumps({
            "model": DEFAULT_MODEL,
            "system": SYSTEM_PROMPT,
            "prompt": prompt,
            "stream": False,
            "options": {"temperature": 0.1}
        }).encode("utf-8")

        try:
            req = urllib.request.Request(OLLAMA_URL, data=body, headers={"Content-Type": "application/json"}, method="POST")
            with urllib.request.urlopen(req, timeout=600) as resp:
                raw_resp = json.loads(resp.read().decode("utf-8"))
            content = raw_resp.get("response", "").strip()
            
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
        # Initialize step status
        for s in steps:
            s["status"] = "pending"
            s["output"] = ""

        plan_record = {
            "id": plan_id,
            "query": query,
            "intent": plan_data.get("intent", ""),
            "intent_class": plan_data.get("intent_class", "unknown"),
            "steps": steps,
            "status": "CREATED",
            "approved": False
        }
        
        cur = self.conn.cursor()
        cur.execute("INSERT INTO plans (id, query, intent, intent_class, steps_json, status, approved) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (plan_id, query, plan_record["intent"], plan_record["intent_class"], json.dumps(steps), "CREATED", False))
        self.conn.commit()
        
        if self.event_logger:
            self.event_logger.log_event("system", "intent.plan_created", {"plan_id": plan_id, "query": query})
            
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
        
        GLib.idle_add(self.ExecutionStarted, plan_id)
        
        def execution_callback(status, steps_final):
            cur = self.conn.cursor()
            cur.execute("UPDATE plans SET status = ?, steps_json = ? WHERE id = ?", 
                        (status, json.dumps(steps_final), plan_id))
            self.conn.commit()
            self.active_executions.pop(plan_id, None)
            GLib.idle_add(self.ExecutionFinished, plan_id, status)

        self.executor.execute_plan(plan, execution_callback, cancel_event)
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
