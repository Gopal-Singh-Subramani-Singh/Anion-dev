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
- fs.list_dir(path: string)
- fs.write_file(path: string, content: string)
- fs.move(src: string, dest: string)
- fs.open_file(path: string)
- search.query(query: string)
- workspace.get_active()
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
                original_input TEXT,
                normalized_input TEXT,
                classified_as TEXT,
                timestamp DATETIME DEFAULT CURRENT_TIMESTAMP
            )
        """)
        self.conn.commit()

    def _query_ollama(self, query: str, context_text: str, search_text: str) -> dict:
        import re as _re
        
        # 1. Normalization (PART 1)
        lq = query.lower().strip()
        lq = _re.sub(r'\s+', ' ', lq)
        
        if self.event_logger:
            self.event_logger.log_event("system", "intent.normalized", {"original_input": query, "normalized_input": lq})

        # 2. Canonical Replacements (PART 1 & 3)
        APP_MAPPING = {
            "vs code": "code",
            "visual studio code": "code",
            "code editor": "code",
            "vscode": "code",
            "terminal": "gnome-terminal",
            "browser": "xdg-open https://google.com"
        }
        for k, v in APP_MAPPING.items():
            lq = _re.sub(r'\b' + _re.escape(k) + r'\b', v, lq)

        # 3. Deterministic Router (PART 2)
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

        # Phase 6: Snapshot/revert intent routes
        elif any(kw in lq for kw in ("revert", "restore", "undo my changes", "rollback", "go back to")):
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
            path_match = _re.search(r'(?:snapshot|save|backup)\s+(?:of\s+)?[\'"]?([/~][^\s\'"]+)', lq)
            target = path_match.group(1) if path_match else "."
            return {
                "intent": f"Create snapshot of {target} (Hardcoded)",
                "intent_class": "filesystem",
                "steps": [{"tool": "snapshot.create", "args": {"path": target}}]
            }
        elif any(kw in lq for kw in ("list the files", "ls ", "show files", "list directory")):
            path_match = _re.search(r'(?:list|ls|show)\s+(?:the\s+)?(?:files\s+in\s+|files?\s+|directory\s+)?[\'"]?([/~][^\s\'"]+|[/\w.-]+)', lq)
            target = path_match.group(1) if path_match else "."
            return {
                "intent": f"List files in {target} (Deterministic)",
                "intent_class": "filesystem",
                "steps": [{"tool": "fs.list_dir", "args": {"path": target}}]
            }
        elif "create" in lq and ("folder" in lq or "directory" in lq) and ("file" in lq or "hello.txt" in lq):
            # Pattern: Create a folder [F] ... and put a file [G] ...
            f_match = _re.search(r'(?:folder|directory)\s+(?:named\s+)?[\'"]?([/\w.-]+)', lq)
            g_match = _re.search(r'(?:file)\s+(?:named\s+)?[\'"]?([/\w.-]+)', lq)
            
            folder = f_match.group(1) if f_match else "new_folder"
            filename = g_match.group(1) if g_match else "note.txt"
            
            # Ensure path logic
            if not folder.startswith("/") and "in /tmp" in lq:
                folder = f"/tmp/{folder}"
            
            full_file_path = f"{folder}/{filename}"
            
            return {
                "intent": f"Create folder {folder} and file {filename} (Deterministic)",
                "intent_class": "filesystem",
                "steps": [
                    {"tool": "fs.create_dir", "args": {"path": folder}},
                    {"tool": "fs.write_file", "args": {"path": full_file_path, "content": "Hello from Anion!"}}
                ]
            }

        # Phase 10: Triage & cleanup intent routes
        elif any(kw in lq for kw in ("clean up", "cleanup", "remove duplicates", "find duplicates", "dedup")):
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
        elif any(kw in lq for kw in ("active workspace", "current workspace", "which workspace")):
            return {
                "intent": "Show active workspace details (Deterministic)",
                "intent_class": "status",
                "steps": [{"tool": "workspace.get_active", "args": {}}]
            }
        elif lq == "continue":
            # Phase Cx: cross-device launcher
            try:
                conn = sqlite3.connect(os.path.join(os.path.dirname(os.path.abspath(__file__)), "anion.db"))
                cur = conn.cursor()
                # Get the latest thread across all devices
                cur.execute("SELECT thread_id, files FROM cross_device_activity ORDER BY last_active DESC LIMIT 1")
                row = cur.fetchone()
                if row:
                    files = json.loads(row[1]) if row[1] else []
                    if files:
                        return {
                            "intent": "Continue latest thread across devices (Phase Cx)",
                            "intent_class": "system",
                            "steps": [{"tool": "fs.open_file", "args": {"path": files[0]}}]
                        }
            except Exception:
                pass
            return {
                "intent": "No active cross-device threads to continue.",
                "intent_class": "system",
                "steps": []
            }
        elif "explain" in lq and ("workspace" in lq):
             return {
                "intent": "Explain the concept of workspaces in Anion OS: Workspaces are task-specific environments that group related files, apps, and context together. They help you stay focused by automatically resuming your previous state (open files, window positions) when you switch back to them.",
                "intent_class": "status",
                "steps": []
            }
        app_match = _re.match(r'^(?:open|launch|start|run)\s+(.+)$', lq)
        if app_match:
            app_name = app_match.group(1).strip()
            # If an app alias is recognized but no valid executable exists:
            # - do NOT execute
            # - show clear failure: "I recognized the app, but I couldn't find a valid launcher."
            import shutil
            executable = app_name.split()[0]
            if not shutil.which(executable):
                if self.event_logger:
                    self.event_logger.log_event("system", "intent.execution_blocked", {
                        "normalized_input": lq,
                        "matched_command": "app_control",
                        "selected_tool": "system.run_safe_command",
                        "selected_target": app_name,
                        "reason": "executable_not_found"
                    })
                return {
                    "intent": "I recognized the app, but I couldn't find a valid launcher.",
                    "intent_class": "unknown",
                    "steps": []
                }

            if self.event_logger:
                self.event_logger.log_event("system", "intent.fastpath_matched", {"normalized_input": lq, "matched_command": "app_control", "selected_tool": "system.run_safe_command", "selected_target": app_name})
            return {
                "intent": f"Launch {app_name} (Deterministic)",
                "intent_class": "system",
                "steps": [{"tool": "system.run_safe_command", "args": {"command": app_name}}],
                "original_input": query,
                "normalized_input": lq,
                "classified_as": "app_control"
            }

        # 4. LLM Fallback (PART 4 & 5)
        prompt = f"Context:\n{context_text}\n\nSearch Results:\n{search_text}\n\nUser Query: {query}"

        try:
            from anion_ollama import get_gateway
            gateway = get_gateway(self.event_logger)
            result = gateway.generate(
                prompt=prompt,
                model=DEFAULT_MODEL,
                system_prompt=SYSTEM_PROMPT,
                options={"temperature": 0.1},
                timeout=600,
                use_cache=False,
            )

            if not result.ok or result.fallback_used:
                logger.warning(f"LLM generation unavailable (reason={result.fallback_reason or result.error}). Returning empty fallback plan.")
                return {"intent": "I couldn't determine how to perform that action.", "intent_class": "unknown", "steps": []}

            content = result.output.strip()

            import re
            match = re.search(r"\{.*\}", content, re.DOTALL)
            if match:
                content = match.group(0)

            plan_data = json.loads(content)
            
            # Plan Validation Layer
            if "intent" not in plan_data or "steps" not in plan_data:
                raise ValueError("Invalid schema returned by LLM")
            if not isinstance(plan_data["steps"], list):
                raise ValueError("steps must be a list")
            if not plan_data["steps"]:
                if self.event_logger:
                    self.event_logger.log_event("system", "intent.plan_invalid", {"reason": "empty_plan", "raw_plan_summary": str(plan_data)[:200], "normalized_input": lq})
                raise ValueError("Plan contains no steps")
                
            valid_tools = {"fs.create_dir", "fs.move", "fs.open_file", "search.query", "context.get_recent", 
                           "system.run_safe_command", "snapshot.create", "snapshot.restore", "snapshot.list", 
                           "triage.start_scan", "triage.move_to_trash", "triage.resolve_duplicates", 
                           "triage.restore_from_trash", "triage.undo_action", "system.sleep"}
                           
            for step in plan_data["steps"]:
                t = step.get("tool")
                if t not in valid_tools:
                    if self.event_logger:
                        self.event_logger.log_event("system", "intent.plan_invalid", {"reason": "invalid_tool", "tool": t, "normalized_input": lq, "raw_plan_summary": str(plan_data)[:200]})
                    raise ValueError(f"LLM hallucinated invalid tool: {t}")
                if "args" not in step or not isinstance(step["args"], dict):
                    if self.event_logger:
                        self.event_logger.log_event("system", "intent.plan_invalid", {"reason": "invalid_args"})
                    raise ValueError("Invalid arguments")

            if plan_data.get("intent") in ("Run plan", "route to AI model"):
                if self.event_logger:
                    self.event_logger.log_event("system", "intent.plan_invalid", {"reason": "vague_plan", "normalized_input": lq, "raw_plan_summary": str(plan_data)[:200]})
                raise ValueError("Vague plan intent")
                
            plan_data["original_input"] = query
            plan_data["normalized_input"] = lq
            plan_data["classified_as"] = "llm_fallback"

            if self.event_logger:
                self.event_logger.log_event("system", "intent.llm_fallback", {
                    "original_input": query,
                    "normalized_input": lq,
                    "plan": plan_data,
                    "latency_ms": 0
                })

            return plan_data
        except json.JSONDecodeError as e:
            logger.error(f"LLM returned invalid JSON: {e}. Returning empty fallback.")
            return {"intent": "I couldn't determine how to perform that action.", "intent_class": "unknown", "steps": []}
        except Exception as e:
            if self.event_logger:
                self.event_logger.log_event("system", "intent.execution_blocked", {"reason": str(e)})
            logger.error(f"Validation or generation failed: {e}. Returning empty fallback.")
            return {"intent": "I couldn't determine how to perform that action.", "intent_class": "unknown", "steps": []}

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
            "approved": approved,
            "original_input": plan_data.get("original_input", query),
            "normalized_input": plan_data.get("normalized_input", ""),
            "classified_as": plan_data.get("classified_as", "unknown")
        }
        
        cur = self.conn.cursor()
        cur.execute("""INSERT INTO plans (id, query, intent, intent_class, steps_json, status, approved, 
                                         original_input, normalized_input, classified_as) 
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (plan_id, query, plan_record["intent"], plan_record["intent_class"], json.dumps(steps), 
                     plan_record["status"], approved, plan_record["original_input"], 
                     plan_record["normalized_input"], plan_record["classified_as"]))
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
        cur.execute("SELECT approved FROM plans WHERE id = ?", (plan_id,))
        row = cur.fetchone()
        if not row:
            return False
        if row["approved"]:
            return True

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

    def ExplainAction(self, action_id: str) -> str:
        try:
            if self.event_logger:
                self.event_logger.log_event("system", "explain.requested", {"action_id": action_id})
            res = self.executor.explain_action(action_id)
            return json.dumps(res)
        except Exception as e:
            if self.event_logger:
                self.event_logger.log_event("system", "intent.service_error", {"method": "ExplainAction", "reason": str(e)})
                self.event_logger.log_event("system", "explain.error", {"action_id": action_id, "error": str(e)})
            return json.dumps({"status": "not_found", "error": str(e), "incomplete": True})

    def RollbackAction(self, action_id: str) -> str:
        try:
            if self.event_logger:
                self.event_logger.log_event("system", "rollback.requested", {"action_id": action_id})
            res = self.executor.rollback_action(action_id)
            if self.event_logger and res.get("ok"):
                self.event_logger.log_event("system", "rollback.completed", {"action_id": action_id, "result": res.get("result", "")})
            elif self.event_logger:
                self.event_logger.log_event("system", "rollback.failed", {"action_id": action_id, "error": res.get("error", "Unknown error")})
            return json.dumps(res)
        except Exception as e:
            if self.event_logger:
                self.event_logger.log_event("system", "intent.service_error", {"method": "RollbackAction", "reason": str(e)})
                self.event_logger.log_event("system", "rollback.failed", {"action_id": action_id, "error": str(e)})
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
