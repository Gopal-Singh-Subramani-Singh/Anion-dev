#!/usr/bin/env python3
import json
import logging
import os
import subprocess
import threading
import uuid
from typing import Any, Dict

from pydbus import SessionBus

logging.basicConfig(level=logging.INFO, format='%(asctime)s - [%(name)s] %(levelname)s: %(message)s')
logger = logging.getLogger("anion-exec")

# Tool Validators (Safety Layer)
def validate_path(path_str: str) -> bool:
    """Ensure path is not trying to alter system directories."""
    path = os.path.abspath(os.path.expanduser(path_str))
    system_prefixes = ["/etc", "/usr", "/var", "/bin", "/sbin", "/lib", "/sys", "/proc", "/dev", "/boot", "/root"]
    for p in system_prefixes:
        if path.startswith(p):
            return False
    return True

import shlex

class ExecutionEngine:
    def __init__(self, bus):
        self.bus = bus
        self.SAFE_COMMANDS = ["uptime", "ls", "pwd", "date", "whoami", "base64", "cat", "grep"]
        try:
            from anion_ct import EventLogger
            self.event_logger = EventLogger()
        except ImportError:
            self.event_logger = None

    def execute_plan(self, plan: Dict[str, Any], callback=None, cancel_event=None) -> None:
        """Executes a plan step-by-step safely."""
        def run():
            if self.event_logger:
                self.event_logger.log_event("system", "exec.started", {"plan_id": plan.get("id")})
            
            steps = plan.get("steps", [])
            overall_status = "COMPLETED"
            
            for i, step in enumerate(steps):
                if cancel_event and cancel_event.is_set():
                    step["status"] = "cancelled"
                    overall_status = "CANCELLED"
                    continue
                
                # Support resuming: skip already completed steps
                if step.get("status") == "success":
                    continue

                tool = step.get("tool")
                args = step.get("args", {})
                
                step["status"] = "running"
                if self.event_logger:
                    self.event_logger.log_event("system", "exec.step", {"plan_id": plan.get("id"), "step": i, "tool": tool, "args": args})

                try:
                    res = self._run_tool(tool, args)
                    step["status"] = "success"
                    step["output"] = str(res)
                    if self.event_logger:
                        self.event_logger.log_event("system", "exec.stdout", {"plan_id": plan.get("id"), "step": i, "output": res})
                except Exception as e:
                    step["status"] = "failed"
                    step["error"] = str(e)
                    overall_status = "FAILED"
                    if self.event_logger:
                        self.event_logger.log_event("system", "exec.error", {"plan_id": plan.get("id"), "step": i, "error": str(e)})
                    break
            
            if self.event_logger:
                self.event_logger.log_event("system", "exec.finished", {"plan_id": plan.get("id"), "status": overall_status})
            if callback:
                callback(overall_status, steps)

        t = threading.Thread(target=run, daemon=True)
        t.start()

    def _run_tool(self, tool: str, args: Dict[str, Any]) -> str:
        if tool == "fs.create_dir":
            path = args.get("path", "")
            if not validate_path(path):
                raise ValueError(f"Unsafe path: {path}")
            os.makedirs(os.path.expanduser(path), exist_ok=True)
            return f"Created directory {path}"

        elif tool == "fs.move":
            src = args.get("src", "")
            dst = args.get("dest", "")
            if not validate_path(src) or not validate_path(dst):
                raise ValueError("Unsafe paths provided")
            import shutil
            shutil.move(os.path.expanduser(src), os.path.expanduser(dst))
            return f"Moved {src} to {dst}"

        elif tool == "fs.open_file":
            path = args.get("path", "")
            if not validate_path(path):
                raise ValueError(f"Unsafe path: {path}")
            import shutil
            if shutil.which("xdg-open"):
                subprocess.Popen(["xdg-open", os.path.abspath(os.path.expanduser(path))], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return f"Opened {path}"

        elif tool == "search.query":
            q = args.get("query", "")
            # Query the search dbus
            search_service = self.bus.get("org.anion.v1.Search")
            return search_service.Search(q, 5)

        elif tool == "context.get_recent":
            ctx = self.bus.get("org.anion.v1.Context")
            return ctx.GetRecentContexts(5, "")

        elif tool == "system.run_safe_command":
            cmd_str = args.get("command", "")
            # Harden parsing with shlex
            tokens = shlex.split(cmd_str)
            if not tokens:
                raise ValueError("Empty command")
            
            base_cmd = tokens[0]
            if base_cmd not in self.SAFE_COMMANDS:
                raise ValueError(f"Command '{base_cmd}' is not in the allowlist.")
            
            # Check for generic shell symbols in ALL tokens just in case shlex missed some nested stuff
            dangerous_tokens = ["|", ">", "<", "$(", "`", "&", ";", "{", "}"]
            for t in tokens:
                for d in dangerous_tokens:
                    if d in t:
                        raise ValueError(f"Dangerous character '{d}' detected in command arguments.")
            
            # Run without shell=True for maximum safety
            proc = subprocess.run(tokens, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15.0)
            if proc.returncode != 0:
                raise Exception(f"Command failed (rc {proc.returncode}): {proc.stderr.strip()}")
            return proc.stdout.strip()

        elif tool == "system.sleep":
            secs = int(args.get("seconds", 5))
            import time
            time.sleep(secs)
            return f"Slept for {secs} seconds"

        else:
            raise ValueError(f"Unknown tool: {tool}")


