#!/usr/bin/env python3
"""
anion_exec.py — Anion OS Execution Engine (Phase 2 Hardened)

Production-hardened execution layer with:
  - Deterministic execution ordering
  - Structured result objects (no silent failures)
  - Exception safety (no crashes escape to aniond)
  - Per-action timeout handling
  - Idempotency guards
  - Safety layer (filesystem protection, command filtering, permission gating)
  - Rollback system (state capture, idempotent rollback)
  - Confidence scoring & threshold routing
  - Explainability layer
  - Process tagging (PID → intent mapping)
  - Concurrency limits
  - Full observability event emission
"""

import json
import logging
import os
import re
import shlex
import shutil
import signal
import subprocess
import threading
import time
import uuid
from typing import Any, Dict, List, Optional, Tuple

from pydbus import SessionBus

logging.basicConfig(level=logging.INFO, format='%(asctime)s - [%(name)s] %(levelname)s: %(message)s')
logger = logging.getLogger("anion-exec")

# Phase 8 Hardening: Performance tracer (fail-safe import)
try:
    from anion_perf import PerfTracer as _PerfTracer
    _HAS_PERF = True
except ImportError:
    _PerfTracer = None
    _HAS_PERF = False


# ═══════════════════════════════════════════════════════════════════════════
# PART 2: Safety Layer
# ═══════════════════════════════════════════════════════════════════════════

# ── Configurable blocked paths ──
DEFAULT_BLOCKED_PATHS = [
    "/", "/etc", "/bin", "/usr", "/dev", "/boot", "/root",
    "/sbin", "/lib", "/lib64", "/sys", "/proc", "/var",
]

# ── Dangerous command patterns (compiled once) ──
_DANGEROUS_PATTERNS = [
    re.compile(r'rm\s+.*-[^-]*r[^-]*f.*\s+/', re.IGNORECASE),   # rm -rf /
    re.compile(r'rm\s+.*-[^-]*f[^-]*r.*\s+/', re.IGNORECASE),   # rm -fr /
    re.compile(r'rm\s+.*-[^-]*r[^-]*f\s+/\*', re.IGNORECASE),   # rm -rf /*
    re.compile(r':\(\)\s*\{\s*:\|\:&\s*\}\s*;', re.IGNORECASE),  # fork bomb
    re.compile(r'dd\s+if=/dev/(zero|random|urandom)\s+of=/', re.IGNORECASE),  # dd overwrite
    re.compile(r'mkfs\b', re.IGNORECASE),                         # filesystem format
    re.compile(r'wipefs\b', re.IGNORECASE),                        # wipe filesystem
    re.compile(r':(){ :\|:& };:', re.IGNORECASE),                  # fork bomb variant
    re.compile(r'\bchmod\s+.*-R\s+777\s+/', re.IGNORECASE),       # recursive chmod /
    re.compile(r'\bchown\s+.*-R\s+.*\s+/', re.IGNORECASE),        # recursive chown /
]

# ── Shell metacharacters blocked in arguments ──
_DANGEROUS_TOKENS = ["|", ">", "<", "$(", "`", "&", ";", "{", "}", "&&", "||"]


def validate_path(path_str: str, blocked_paths: Optional[List[str]] = None) -> bool:
    """Ensure path is not trying to alter system directories.

    Returns True if path is safe, False if blocked.
    """
    if not path_str or not path_str.strip():
        return False
    path = os.path.abspath(os.path.expanduser(path_str.strip()))

    # Block path traversal attempts
    if ".." in path_str:
        return False

    # Block null bytes
    if "\x00" in path_str:
        return False

    prefixes = blocked_paths or DEFAULT_BLOCKED_PATHS
    for p in prefixes:
        # Exact match or starts with prefix + /
        if path == p or path.startswith(p + "/"):
            return False
    return True


def sanitize_path(path_str: str) -> str:
    """Sanitize a file path: expand, resolve, strip null bytes."""
    if not path_str:
        return ""
    # Remove null bytes
    path_str = path_str.replace("\x00", "")
    # Expand user and resolve
    path_str = os.path.abspath(os.path.expanduser(path_str.strip()))
    return path_str


def check_dangerous_command(cmd_str: str) -> Optional[str]:
    """Check if a command matches dangerous patterns.

    Returns the reason string if dangerous, None if safe.
    """
    if not cmd_str:
        return "Empty command"
    for pattern in _DANGEROUS_PATTERNS:
        if pattern.search(cmd_str):
            return f"Dangerous pattern detected: {pattern.pattern}"
    return None


def classify_action_risk(tool: str, args: Dict[str, Any]) -> str:
    """Classify an action as safe/sensitive/dangerous.

    Returns: 'safe', 'sensitive', or 'dangerous'
    """
    # Dangerous: any fs modifications involving system paths
    if tool in ("fs.move", "fs.create_dir"):
        paths = [args.get("path", ""), args.get("src", ""), args.get("dest", "")]
        for p in paths:
            if p and not validate_path(p):
                return "dangerous"
        return "sensitive"

    if tool == "system.run_safe_command":
        cmd = args.get("command", "")
        if check_dangerous_command(cmd):
            return "dangerous"
        return "sensitive"

    if tool in ("fs.open_file",):
        return "safe"

    if tool in ("search.query", "context.get_recent"):
        return "safe"

    if tool == "system.sleep":
        return "safe"

    if tool.startswith("triage."):
        return "sensitive"

    if tool.startswith("semantic_ux."):
        return "safe"

    # Default to sensitive for unknown tools
    return "sensitive"


def assert_not_root():
    """Refuse to execute if running as root."""
    if os.geteuid() == 0:
        raise PermissionError("Execution engine refuses to run as root (UID 0). "
                              "Anion must run under user-level permissions only.")


# ═══════════════════════════════════════════════════════════════════════════
# PART 4: Confidence Scoring
# ═══════════════════════════════════════════════════════════════════════════

class ConfidenceRouter:
    """Deterministic confidence scoring and threshold routing.

    Confidence is derived from:
      - Tool type safety (deterministic)
      - Command allowlist match
      - Path safety check
    No randomness allowed.

    Routing thresholds:
      >0.8  → auto execution
      0.4–0.8 → require confirmation
      <0.4  → suggestion only
    """

    # Tool base confidence scores (deterministic)
    _TOOL_BASE_SCORES = {
        "search.query": 0.95,
        "context.get_recent": 0.95,
        "fs.open_file": 0.85,
        "fs.create_dir": 0.70,
        "fs.move": 0.60,
        "system.run_safe_command": 0.75,
        "system.sleep": 0.90,
        "triage.start_scan": 0.70,
        "triage.move_to_trash": 0.50,
        "triage.resolve_duplicates": 0.50,
        "triage.restore_from_trash": 0.60,
        "triage.undo_action": 0.65,
        "semantic_ux.show_related": 0.90,
        "semantic_ux.find_similar": 0.90,
        "semantic_ux.explore_context": 0.90,
        "semantic_ux.related_to_current": 0.90,
    }

    THRESHOLD_AUTO = 0.8
    THRESHOLD_CONFIRM = 0.4

    @classmethod
    def compute_confidence(cls, tool: str, args: Dict[str, Any]) -> float:
        """Compute deterministic confidence score for an action. Always 0.0–1.0."""
        base = cls._TOOL_BASE_SCORES.get(tool, 0.3)

        # Adjustments (deterministic)
        risk = classify_action_risk(tool, args)
        if risk == "dangerous":
            base *= 0.3
        elif risk == "sensitive":
            base *= 0.8

        # Allowlist boost for safe commands
        if tool == "system.run_safe_command":
            cmd = args.get("command", "")
            tokens = shlex.split(cmd) if cmd else []
            if tokens and tokens[0] in _SAFE_COMMANDS_SET:
                base = min(base + 0.15, 1.0)

        # Clamp to [0.0, 1.0]
        return max(0.0, min(1.0, base))

    @classmethod
    def route(cls, confidence: float) -> str:
        """Route based on confidence threshold. Returns 'auto', 'confirm', or 'suggest'."""
        confidence = max(0.0, min(1.0, confidence))
        if confidence > cls.THRESHOLD_AUTO:
            return "auto"
        elif confidence >= cls.THRESHOLD_CONFIRM:
            return "confirm"
        else:
            return "suggest"


# ═══════════════════════════════════════════════════════════════════════════
# PART 5: Explainability Layer
# ═══════════════════════════════════════════════════════════════════════════

class ExplainabilityStore:
    """Stores and retrieves action explanations.

    Every action records:
      - intent_source
      - reasoning_summary
      - contributing_events
      - confidence_score

    Query safety: explain() never crashes, returns structured data.
    Missing data: returns partial explanation with incomplete=True.
    Size limits: truncate to MAX_EXPLANATION_SIZE.
    """

    MAX_EXPLANATION_SIZE = 4096  # 4KB limit

    def __init__(self, event_logger=None):
        self._store: Dict[str, Dict[str, Any]] = {}  # action_id → explanation
        self._lock = threading.RLock()
        self.event_logger = event_logger

    def record(self, action_id: str, intent_source: str = "",
               reasoning: str = "", contributing_events: Optional[List[str]] = None,
               confidence: float = 0.0, tool: str = "", args: Optional[Dict] = None) -> None:
        """Record an explanation for an action."""
        explanation = {
            "action_id": action_id,
            "intent_source": self._truncate(intent_source, 512),
            "reasoning_summary": self._truncate(reasoning, 1024),
            "contributing_events": (contributing_events or [])[:20],
            "confidence_score": max(0.0, min(1.0, confidence)),
            "tool": tool,
            "args_summary": self._truncate(json.dumps(args or {}), 512),
            "timestamp": time.time(),
            "incomplete": False,
        }

        with self._lock:
            self._store[action_id] = explanation

    def explain(self, action_id: str) -> Dict[str, Any]:
        """Retrieve explanation for an action. Never crashes.

        Returns structured explanation or partial result with incomplete=True.
        """
        if self.event_logger:
            try:
                self.event_logger.log_event("system", "explain.requested", {"action_id": action_id})
            except Exception:
                pass

        try:
            with self._lock:
                explanation = self._store.get(action_id)

            if explanation is None:
                result = {
                    "action_id": action_id,
                    "intent_source": "",
                    "reasoning_summary": "No explanation recorded for this action.",
                    "contributing_events": [],
                    "confidence_score": 0.0,
                    "incomplete": True,
                    "error": "not_found",
                }
            else:
                result = dict(explanation)

            # Enforce size limit
            result_json = json.dumps(result)
            if len(result_json) > self.MAX_EXPLANATION_SIZE:
                result["reasoning_summary"] = result["reasoning_summary"][:500] + "... [truncated]"
                result["contributing_events"] = result["contributing_events"][:5]

            if self.event_logger:
                try:
                    self.event_logger.log_event("system", "explain.generated", {
                        "action_id": action_id,
                        "completeness": "complete" if not result.get("incomplete") else "incomplete",
                    })
                except Exception:
                    pass

            return result

        except Exception as e:
            # Absolute safety: never crash
            return {
                "action_id": action_id,
                "incomplete": True,
                "error": f"explain failed: {e}",
            }

    def _truncate(self, text: str, max_len: int) -> str:
        """Truncate text safely, preserving readability."""
        if not text:
            return ""
        text = str(text)
        if len(text) <= max_len:
            return text
        return text[:max_len - 15] + "... [truncated]"


# ═══════════════════════════════════════════════════════════════════════════
# PART 6: Process Tagging
# ═══════════════════════════════════════════════════════════════════════════

class ProcessTagger:
    """Thread-safe PID → intent mapping with lifecycle management.

    Handles:
      - Rapid process creation
      - Concurrent execution
      - PID reuse (via creation timestamp)
      - Process ends before tagging completes
      - Stale entry cleanup
    """

    def __init__(self, event_logger=None):
        self._mappings: Dict[int, Dict[str, Any]] = {}  # pid → mapping
        self._lock = threading.RLock()
        self.event_logger = event_logger

    def tag(self, pid: int, intent_id: str, action_id: str = "") -> bool:
        """Tag a PID with intent context. Returns True if tagged successfully."""
        try:
            # Verify process exists
            try:
                os.kill(pid, 0)
            except (OSError, ProcessLookupError):
                # Process already exited — still record but mark as exited
                pass

            mapping = {
                "pid": pid,
                "intent_id": intent_id,
                "action_id": action_id,
                "tagged_at": time.time(),
                "status": "active",
            }

            with self._lock:
                self._mappings[pid] = mapping

            if self.event_logger:
                try:
                    self.event_logger.log_event("system", "process.tagged", {
                        "pid": pid,
                        "intent_id": intent_id,
                        "action_id": action_id,
                    })
                except Exception:
                    pass

            return True
        except Exception:
            return False

    def get_process_context(self, pid: int) -> Dict[str, Any]:
        """Get context for a PID. Never crashes.

        Returns structured result, including {found: false} for unknown PIDs.
        """
        try:
            with self._lock:
                mapping = self._mappings.get(pid)

            if mapping is None:
                return {"found": False, "pid": pid}

            # Check if process is still alive
            alive = False
            try:
                os.kill(pid, 0)
                alive = True
            except (OSError, ProcessLookupError):
                alive = False

            result = dict(mapping)
            result["found"] = True
            result["alive"] = alive
            return result

        except Exception:
            return {"found": False, "pid": pid, "error": "lookup_failed"}

    def cleanup(self) -> int:
        """Remove stale entries for exited processes. Returns count removed."""
        removed = 0
        try:
            with self._lock:
                dead_pids = []
                for pid in list(self._mappings.keys()):
                    try:
                        os.kill(pid, 0)
                    except (OSError, ProcessLookupError):
                        dead_pids.append(pid)

                for pid in dead_pids:
                    mapping = self._mappings.pop(pid, None)
                    removed += 1

                    if self.event_logger and mapping:
                        try:
                            self.event_logger.log_event("system", "process.cleaned", {
                                "pid": pid,
                                "intent_id": mapping.get("intent_id", ""),
                                "reason": "process_exited",
                            })
                        except Exception:
                            pass
        except Exception:
            pass
        return removed

    def remove(self, pid: int) -> bool:
        """Explicitly remove a PID mapping."""
        with self._lock:
            mapping = self._mappings.pop(pid, None)

        if mapping and self.event_logger:
            try:
                self.event_logger.log_event("system", "process.cleaned", {
                    "pid": pid,
                    "intent_id": mapping.get("intent_id", ""),
                    "reason": "explicit_removal",
                })
            except Exception:
                pass

        return mapping is not None


# ═══════════════════════════════════════════════════════════════════════════
# PART 3: Rollback System
# ═══════════════════════════════════════════════════════════════════════════

class RollbackManager:
    """State capture and idempotent rollback for reversible actions.

    Captures pre-action state for:
      - fs.create_dir → records dir didn't exist
      - fs.move → records original src/dst locations
      - system.run_safe_command → records spawned PID

    Guarantees:
      - Multiple rollback() calls are no-ops after first
      - Partial failure emits rollback.failed, preserves consistency
      - Never deletes unrelated data
    """

    def __init__(self, event_logger=None):
        self._snapshots: Dict[str, Dict[str, Any]] = {}  # action_id → pre-state
        self._rollback_status: Dict[str, str] = {}  # action_id → 'pending'|'done'|'failed'
        self._lock = threading.RLock()
        self.event_logger = event_logger

    def capture_pre_state(self, action_id: str, tool: str, args: Dict[str, Any]) -> None:
        """Capture pre-action state for potential rollback."""
        snapshot = {
            "action_id": action_id,
            "tool": tool,
            "args": args,
            "captured_at": time.time(),
        }

        try:
            if tool == "fs.create_dir":
                path = sanitize_path(args.get("path", ""))
                snapshot["dir_existed"] = os.path.exists(path) if path else True
                snapshot["path"] = path

            elif tool == "fs.move":
                src = sanitize_path(args.get("src", ""))
                dst = sanitize_path(args.get("dest", ""))
                snapshot["src"] = src
                snapshot["dst"] = dst
                snapshot["src_existed"] = os.path.exists(src) if src else False
                snapshot["src_was_file"] = os.path.isfile(src) if src else False

            elif tool == "system.run_safe_command":
                snapshot["command"] = args.get("command", "")

        except Exception as e:
            snapshot["capture_error"] = str(e)

        with self._lock:
            self._snapshots[action_id] = snapshot
            self._rollback_status[action_id] = "pending"

    def rollback(self, action_id: str) -> Dict[str, Any]:
        """Rollback an action. Idempotent: multiple calls are no-ops.

        Returns: {ok, action_id, duration_ms, result, ...}
        """
        t0 = time.time()

        with self._lock:
            status = self._rollback_status.get(action_id)
            if status == "done":
                return {
                    "ok": True,
                    "action_id": action_id,
                    "result": "already_rolled_back",
                    "duration_ms": 0,
                }
            if status is None:
                return {
                    "ok": False,
                    "action_id": action_id,
                    "error": "no_snapshot_found",
                    "duration_ms": 0,
                }
            snapshot = self._snapshots.get(action_id, {})

        try:
            tool = snapshot.get("tool", "")

            if tool == "fs.create_dir":
                path = snapshot.get("path", "")
                if path and not snapshot.get("dir_existed", True) and os.path.isdir(path):
                    # Only remove if it's empty (safety: don't delete user content)
                    try:
                        os.rmdir(path)  # only removes empty dirs
                    except OSError:
                        pass  # dir not empty or already gone — safe

            elif tool == "fs.move":
                src = snapshot.get("src", "")
                dst = snapshot.get("dst", "")
                if src and dst and os.path.exists(dst) and not os.path.exists(src):
                    shutil.move(dst, src)

            duration_ms = int((time.time() - t0) * 1000)

            with self._lock:
                self._rollback_status[action_id] = "done"

            if self.event_logger:
                try:
                    self.event_logger.log_event("system", "rollback.executed", {
                        "action_id": action_id,
                        "duration_ms": duration_ms,
                        "result": "success",
                    })
                except Exception:
                    pass

            return {
                "ok": True,
                "action_id": action_id,
                "result": "success",
                "duration_ms": duration_ms,
            }

        except Exception as e:
            duration_ms = int((time.time() - t0) * 1000)

            with self._lock:
                self._rollback_status[action_id] = "failed"

            if self.event_logger:
                try:
                    self.event_logger.log_event("system", "rollback.failed", {
                        "action_id": action_id,
                        "error": str(e),
                        "duration_ms": duration_ms,
                    })
                except Exception:
                    pass

            return {
                "ok": False,
                "action_id": action_id,
                "error": str(e),
                "duration_ms": duration_ms,
            }

    def get_snapshot(self, action_id: str) -> Optional[Dict[str, Any]]:
        """Get pre-state snapshot for an action."""
        with self._lock:
            return self._snapshots.get(action_id)


# ═══════════════════════════════════════════════════════════════════════════
# PART 1: Execution Engine (Hardened)
# ═══════════════════════════════════════════════════════════════════════════

# Safe command allowlist
_SAFE_COMMANDS = ["uptime", "ls", "pwd", "date", "whoami", "base64", "cat", "grep", "echo", "code", "gnome-terminal", "xdg-open"]
_SAFE_COMMANDS_SET = set(_SAFE_COMMANDS)

# Concurrency limits
MAX_CONCURRENT_ACTIONS = 4
PLAN_TIMEOUT_SEC = 300  # 5 minutes global plan timeout
DEFAULT_CMD_TIMEOUT_SEC = 30
DEFAULT_FILE_OP_TIMEOUT_SEC = 10


class ExecutionResult:
    """Structured result object for every execution step."""

    __slots__ = ("status", "action_id", "outputs", "error", "latency_ms",
                 "tool", "confidence", "route_mode")

    def __init__(self, status: str = "pending", action_id: str = "",
                 outputs: str = "", error: str = "", latency_ms: int = 0,
                 tool: str = "", confidence: float = 0.0, route_mode: str = ""):
        self.status = status          # success | failed | partial | blocked | timeout
        self.action_id = action_id
        self.outputs = outputs
        self.error = error
        self.latency_ms = latency_ms
        self.tool = tool
        self.confidence = confidence
        self.route_mode = route_mode

    def to_dict(self) -> Dict[str, Any]:
        return {
            "status": self.status,
            "action_id": self.action_id,
            "outputs": self.outputs,
            "error": self.error,
            "latency_ms": self.latency_ms,
            "tool": self.tool,
            "confidence": self.confidence,
            "route_mode": self.route_mode,
        }


class ExecutionEngine:
    """Production-hardened execution engine.

    Guarantees:
      - Deterministic execution ordering (stable sort by step index)
      - Structured results for every step
      - No exception escapes to crash aniond
      - Per-action timeouts
      - Idempotency (same action_id won't execute twice)
      - Concurrency limits (semaphore)
      - Safety layer enforcement
      - Rollback capability
      - Confidence scoring & routing
      - Explainability records
      - Process tagging
    """

    def __init__(self, bus):
        self.bus = bus
        self.SAFE_COMMANDS = list(_SAFE_COMMANDS)

        # Event logger (optional, no hard dependency)
        try:
            from anion_ct import EventLogger
            self.event_logger = EventLogger()
        except ImportError:
            self.event_logger = None

        # Subsystems
        self.rollback_manager = RollbackManager(self.event_logger)
        self.explainability = ExplainabilityStore(self.event_logger)
        self.process_tagger = ProcessTagger(self.event_logger)
        self.confidence_router = ConfidenceRouter()

        # Idempotency: track executed action IDs
        self._executed_actions: Dict[str, bool] = {}
        self._executed_lock = threading.RLock()

        # Concurrency semaphore
        self._action_semaphore = threading.Semaphore(MAX_CONCURRENT_ACTIONS)

        # Configurable blocked paths
        self.blocked_paths = list(DEFAULT_BLOCKED_PATHS)

        # Phase 8 Hardening: Performance tracer
        self._perf_tracer = None
        if _HAS_PERF:
            try:
                self._perf_tracer = _PerfTracer(self.event_logger)
            except Exception:
                self._perf_tracer = None

    # ── Public API ──

    def execute_plan(self, plan: Dict[str, Any], callback=None, cancel_event=None, progress_callback=None) -> None:
        """Executes a plan step-by-step safely in a background thread.

        All exceptions are caught. No exception escapes to caller.
        callback(status, steps) is called on completion.
        progress_callback(status, steps) is called when a step starts or completes.
        """
        def run():
            try:
                # Assert not running as root
                assert_not_root()
            except PermissionError as e:
                if self.event_logger:
                    try:
                        self.event_logger.log_event("system", "action.blocked", {
                            "plan_id": plan.get("id"),
                            "reason": "privilege_escalation",
                            "detail": str(e),
                        })
                    except Exception:
                        pass
                if callback:
                    callback("FAILED", plan.get("steps", []))
                return

            plan_id = plan.get("id", str(uuid.uuid4()))
            plan_start = time.time()

            if self.event_logger:
                try:
                    self.event_logger.log_event("system", "exec.started", {"plan_id": plan_id})
                except Exception:
                    pass

            steps = plan.get("steps", [])

            # PART 1: Deterministic execution — stable sort by step index
            indexed_steps = []
            for i, step in enumerate(steps):
                # Preserve original position for stable sort
                step_idx = step.get("step_index", i)
                indexed_steps.append((step_idx, i, step))
            indexed_steps.sort(key=lambda x: (x[0], x[1]))
            sorted_steps = [s[2] for s in indexed_steps]

            overall_status = "COMPLETED"
            results: List[ExecutionResult] = []

            for i, step in enumerate(sorted_steps):
                # Global plan timeout
                elapsed = time.time() - plan_start
                if elapsed > PLAN_TIMEOUT_SEC:
                    step["status"] = "timeout"
                    overall_status = "FAILED"
                    if self.event_logger:
                        try:
                            self.event_logger.log_event("system", "action.timeout", {
                                "plan_id": plan_id, "step": i,
                                "timeout_sec": PLAN_TIMEOUT_SEC,
                                "reason": "plan_timeout",
                            })
                        except Exception:
                            pass
                    break

                # Cancellation check
                if cancel_event and cancel_event.is_set():
                    step["status"] = "cancelled"
                    overall_status = "CANCELLED"
                    continue

                # Skip already completed steps (resume support)
                if step.get("status") == "success":
                    continue

                step["status"] = "executing"
                if progress_callback:
                    try:
                        progress_callback("EXECUTING", sorted_steps)
                    except Exception:
                        pass

                result = self._execute_step(step, i, plan_id)
                step["status"] = result.status
                results.append(result)

                if progress_callback:
                    try:
                        progress_callback("EXECUTING", sorted_steps)
                    except Exception:
                        pass

                if result.status == "failed" or result.status == "timeout" or result.status == "blocked":
                    overall_status = "FAILED"
                    break
                elif result.status == "partial":
                    overall_status = "PARTIAL"

            if self.event_logger:
                try:
                    self.event_logger.log_event("system", "exec.finished", {
                        "plan_id": plan_id,
                        "status": overall_status,
                        "total_steps": len(sorted_steps),
                        "latency_ms": int((time.time() - plan_start) * 1000),
                    })
                except Exception:
                    pass

            if callback:
                try:
                    callback(overall_status, sorted_steps)
                except Exception:
                    pass

        t = threading.Thread(target=run, daemon=True)
        t.start()

    def _execute_step(self, step: Dict[str, Any], step_index: int,
                      plan_id: str) -> ExecutionResult:
        """Execute a single step with full hardening.

        Never raises an exception. Always returns ExecutionResult.
        """
        tool = step.get("tool", "")
        args = step.get("args", {}) or {}
        action_id = step.get("action_id", f"{plan_id}:{step_index}:{tool}")

        # Idempotency guard
        with self._executed_lock:
            if action_id in self._executed_actions:
                step["status"] = "success"
                step["output"] = "[idempotent skip: already executed]"
                return ExecutionResult(
                    status="success",
                    action_id=action_id,
                    outputs="[idempotent skip: already executed]",
                    tool=tool,
                )
        step["status"] = "running"

        # Confidence scoring & routing
        confidence = ConfidenceRouter.compute_confidence(tool, args)
        route_mode = ConfidenceRouter.route(confidence)

        if self.event_logger:
            try:
                self.event_logger.log_event("system", "action.routed", {
                    "action_id": action_id,
                    "mode": route_mode,
                    "confidence": round(confidence, 4),
                    "tool": tool,
                })
            except Exception:
                pass

        # Safety layer: check action risk
        risk = classify_action_risk(tool, args)
        if risk == "dangerous":
            # Check if explicit confirmation was provided
            if not step.get("confirmed", False):
                step["status"] = "blocked"
                if self.event_logger:
                    try:
                        self.event_logger.log_event("system", "action.blocked", {
                            "action_id": action_id,
                            "reason": "safety_violation",
                            "risk": risk,
                            "tool": tool,
                        })
                    except Exception:
                        pass
                return ExecutionResult(
                    status="blocked",
                    action_id=action_id,
                    error=f"Action blocked: classified as {risk}. Requires explicit confirmation.",
                    tool=tool,
                    confidence=confidence,
                    route_mode=route_mode,
                )

        # Explainability: record intent
        self.explainability.record(
            action_id=action_id,
            intent_source=f"plan:{plan_id}",
            reasoning=f"Step {step_index}: execute {tool} with args {json.dumps(args)[:200]}",
            contributing_events=[f"plan:{plan_id}", f"step:{step_index}"],
            confidence=confidence,
            tool=tool,
            args=args,
        )

        # Rollback: capture pre-state
        self.rollback_manager.capture_pre_state(action_id, tool, args)

        if self.event_logger:
            try:
                self.event_logger.log_event("system", "exec.step", {
                    "plan_id": plan_id, "step": step_index,
                    "tool": tool, "args": args,
                    "action_id": action_id,
                })
            except Exception:
                pass

        # Acquire concurrency semaphore
        acquired = self._action_semaphore.acquire(timeout=30)
        if not acquired:
            step["status"] = "failed"
            return ExecutionResult(
                status="failed",
                action_id=action_id,
                error="Concurrency limit reached (queued too long)",
                tool=tool,
                confidence=confidence,
                route_mode=route_mode,
            )

        t0 = time.time()
        try:
            res = self._run_tool(tool, args, action_id, plan_id)
            latency_ms = int((time.time() - t0) * 1000)

            # Phase 8 Hardening: Record step execution latency
            if self._perf_tracer:
                try:
                    self._perf_tracer.record("exec.step_execution", float(latency_ms))
                except Exception:
                    pass

            step["status"] = "success"
            step["output"] = str(res)

            # Mark as executed for idempotency
            with self._executed_lock:
                self._executed_actions[action_id] = True

            if self.event_logger:
                try:
                    self.event_logger.log_event("system", "action.executed", {
                        "action_id": action_id,
                        "tool": tool,
                        "latency_ms": latency_ms,
                        "confidence": round(confidence, 4),
                    })
                    self.event_logger.log_event("system", "exec.stdout", {
                        "plan_id": plan_id, "step": step_index,
                        "output": str(res)[:2000],
                    })
                except Exception:
                    pass

            return ExecutionResult(
                status="success",
                action_id=action_id,
                outputs=str(res),
                latency_ms=latency_ms,
                tool=tool,
                confidence=confidence,
                route_mode=route_mode,
            )

        except TimeoutError as e:
            latency_ms = int((time.time() - t0) * 1000)
            step["status"] = "timeout"
            step["error"] = str(e)

            if self.event_logger:
                try:
                    self.event_logger.log_event("system", "action.timeout", {
                        "action_id": action_id,
                        "tool": tool,
                        "timeout_sec": DEFAULT_CMD_TIMEOUT_SEC,
                        "latency_ms": latency_ms,
                    })
                except Exception:
                    pass

            return ExecutionResult(
                status="timeout",
                action_id=action_id,
                error=str(e),
                latency_ms=latency_ms,
                tool=tool,
                confidence=confidence,
                route_mode=route_mode,
            )

        except Exception as e:
            latency_ms = int((time.time() - t0) * 1000)
            step["status"] = "failed"
            step["error"] = str(e)

            if self.event_logger:
                try:
                    self.event_logger.log_event("system", "action.failed", {
                        "action_id": action_id,
                        "tool": tool,
                        "error": str(e),
                        "error_type": type(e).__name__,
                        "latency_ms": latency_ms,
                    })
                    self.event_logger.log_event("system", "exec.error", {
                        "plan_id": plan_id, "step": step_index,
                        "error": str(e),
                    })
                except Exception:
                    pass

            return ExecutionResult(
                status="failed",
                action_id=action_id,
                error=str(e),
                latency_ms=latency_ms,
                tool=tool,
                confidence=confidence,
                route_mode=route_mode,
            )

        finally:
            self._action_semaphore.release()

    # ── Tool Execution (with safety enforcement) ──

    def _run_tool(self, tool: str, args: Dict[str, Any], action_id: str = "", plan_id: str = "") -> str:
        """Execute a single tool action with full safety enforcement.

        Raises on failure (caught by _execute_step).
        """
        if tool == "fs.create_dir":
            path = args.get("path", "")
            if not validate_path(path, self.blocked_paths):
                raise ValueError(f"Unsafe path blocked: {path}")
            abs_path = sanitize_path(path)
            os.makedirs(abs_path, exist_ok=True)
            return f"Created directory {path}"

        elif tool == "fs.move":
            src = args.get("src", "")
            dst = args.get("dest", "")
            if not validate_path(src, self.blocked_paths):
                raise ValueError(f"Unsafe source path blocked: {src}")
            if not validate_path(dst, self.blocked_paths):
                raise ValueError(f"Unsafe destination path blocked: {dst}")
            abs_src = sanitize_path(src)
            abs_dst = sanitize_path(dst)
            shutil.move(abs_src, abs_dst)
            return f"Moved {src} to {dst}"

        elif tool == "fs.open_file":
            path = args.get("path", "")
            if not validate_path(path, self.blocked_paths):
                raise ValueError(f"Unsafe path blocked: {path}")
            abs_path = sanitize_path(path)
            if shutil.which("xdg-open"):
                subprocess.Popen(
                    ["xdg-open", abs_path],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            return f"Opened {path}"

        elif tool == "search.query":
            q = args.get("query", "")
            search_service = self.bus.get("org.anion.v1.Search")
            return search_service.Search(q, 5)

        elif tool == "context.get_recent":
            ctx = self.bus.get("org.anion.v1.Context")
            return ctx.GetRecentContexts(5, "")

        elif tool == "system.run_safe_command":
            return self._run_safe_command(args, action_id, plan_id)

        elif tool == "system.sleep":
            secs = int(args.get("seconds", 5))
            secs = max(0, min(secs, 60))  # Cap sleep at 60s
            time.sleep(secs)
            return f"Slept for {secs} seconds"

        elif tool.startswith("triage."):
            triage_srv = self.bus.get("org.anion.v1.Triage")
            if tool == "triage.start_scan":
                paths = args.get("paths", "")
                res = triage_srv.StartScan(json.dumps([paths] if isinstance(paths, str) else paths))
                return str(res)
            elif tool == "triage.move_to_trash":
                return str(triage_srv.MoveToTrash(args.get("path", "")))
            elif tool == "triage.resolve_duplicates":
                return str(triage_srv.ResolveDuplicates(args.get("group_hash", ""), args.get("strategy", "keep_newest")))
            elif tool == "triage.restore_from_trash":
                return str(triage_srv.RestoreFromTrash(int(args.get("action_id", 0))))
            elif tool == "triage.undo_action":
                return str(triage_srv.UndoAction(int(args.get("action_id", 0))))

        elif tool.startswith("semantic_ux."):
            ux_srv = self.bus.get("org.anion.v1.SemanticUX")
            if tool == "semantic_ux.show_related":
                return ux_srv.SemanticQuery("show_related", args.get("path", ""), 10)
            elif tool == "semantic_ux.find_similar":
                return ux_srv.SemanticQuery("find_similar", args.get("path", ""), 10)
            elif tool == "semantic_ux.explore_context":
                return ux_srv.SemanticQuery("explore_context", f"ws_{args.get('workspace_id', 0)}", 10)
            elif tool == "semantic_ux.related_to_current":
                return ux_srv.AssistantQuery("related_to_current", json.dumps(args))

        # ── Assistant Toolset Expansion (Phase 9.1) ──
        elif tool == "snapshot.create":
            ctx = self.bus.get("org.anion.v1.Context")
            reason = args.get("reason", "assistant_triggered")
            res_raw = ctx.CreateSnapshot(reason)
            res = json.loads(res_raw)
            if "error" in res:
                raise ValueError(f"Snapshot failed: {res['error']}")
            return f"Context snapshot created: {reason}"

        elif tool == "snapshot.list":
            limit = int(args.get("limit", 5))
            ctx = self.bus.get("org.anion.v1.Context")
            res = ctx.GetRecentContexts(limit, "")
            return res

        elif tool == "workspace.list":
            ws = self.bus.get("org.anion.v1.Workspace")
            res = ws.ListWorkspaces()
            return res

        elif tool == "workspace.resume":
            ws_id = int(args.get("id") or args.get("workspace_id") or 0)
            if not ws_id:
                raise ValueError("workspace.resume: id required")
            ws = self.bus.get("org.anion.v1.Workspace")
            res_raw = ws.ResumeWorkspace(ws_id)
            res = json.loads(res_raw)
            if "error" in res:
                raise ValueError(f"Resume failed: {res['error']}")
            opened = res.get("opened", [])
            return f"Resumed workspace {ws_id}. Opened {len(opened)} files."

        # ── Phase 10: Triage tools ──
        elif tool == "triage.start_scan":
            paths = args.get("paths", "")
            triage = self.bus.get("org.anion.v1.Triage")
            paths_json = json.dumps([paths] if isinstance(paths, str) else paths)
            return triage.StartScan(paths_json)

        elif tool == "triage.move_to_trash":
            path = args.get("path", "")
            if not validate_path(path, self.blocked_paths):
                raise ValueError(f"Unsafe path blocked: {path}")
            triage = self.bus.get("org.anion.v1.Triage")
            group_json = json.dumps([path])
            return triage.ResolveDuplicates(group_json, "keep_newest")

        elif tool == "triage.resolve_duplicates":
            group_hash = args.get("group_hash", "")
            strategy = args.get("strategy", "keep_newest")
            triage = self.bus.get("org.anion.v1.Triage")
            dupes_raw = triage.GetDuplicates("[]")
            dupes = json.loads(dupes_raw)
            group = dupes.get(group_hash, [])
            if not group:
                raise ValueError(f"Duplicate group not found for hash: {group_hash}")
            return triage.ResolveDuplicates(json.dumps(group), strategy)

        elif tool == "triage.restore_from_trash":
            action_id = int(args.get("action_id", 0))
            triage = self.bus.get("org.anion.v1.Triage")
            return triage.RestoreFromTrash(action_id)

        elif tool == "triage.undo_action":
            action_id = int(args.get("action_id", 0))
            triage = self.bus.get("org.anion.v1.Triage")
            return triage.UndoAction(action_id)

        else:
            raise ValueError(f"Unknown tool: {tool}")

    def _run_safe_command(self, args: Dict[str, Any], action_id: str = "", plan_id: str = "") -> str:
        """Execute a command with full safety enforcement.

        - Allowlist enforcement
        - Shell injection prevention
        - Timeout enforcement
        - Dangerous pattern blocking
        """
        cmd_str = args.get("command", "")
        timeout = float(args.get("timeout", DEFAULT_CMD_TIMEOUT_SEC))
        timeout = max(1.0, min(timeout, 120.0))  # Clamp 1-120s

        # Input sanitization
        if not cmd_str or not cmd_str.strip():
            raise ValueError("Empty command")

        # Check dangerous patterns FIRST
        danger_reason = check_dangerous_command(cmd_str)
        if danger_reason:
            raise ValueError(f"Command blocked: {danger_reason}")

        # Parse with shlex (never use shell=True)
        try:
            tokens = shlex.split(cmd_str)
        except ValueError as e:
            raise ValueError(f"Malformed command: {e}")

        if not tokens:
            raise ValueError("Empty command after parsing")

        base_cmd = tokens[0]
        if base_cmd not in _SAFE_COMMANDS_SET:
            raise ValueError(f"Command '{base_cmd}' is not in the allowlist.")

        # Check for dangerous tokens in ALL arguments
        for t in tokens:
            for d in _DANGEROUS_TOKENS:
                if d in t:
                    raise ValueError(f"Dangerous character '{d}' detected in command arguments.")

        # Execute without shell=True for maximum safety
        with subprocess.Popen(
            tokens,
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        ) as proc:
            if proc.pid:
                self.process_tagger.tag(proc.pid, f"plan:{plan_id}", action_id)

            try:
                stdout, stderr = proc.communicate(timeout=timeout)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.communicate()  # ensure handles are closed
                raise TimeoutError(f"Command timed out after {timeout}s: {base_cmd}")

            if proc.returncode != 0:
                raise Exception(f"Command failed (rc {proc.returncode}): {stderr.strip()}")

            return stdout.strip()

    # ── Rollback API (exposed to callers) ──

    def rollback_action(self, action_id: str) -> Dict[str, Any]:
        """Rollback a specific action by its ID."""
        return self.rollback_manager.rollback(action_id)

    def explain_action(self, action_id: str) -> Dict[str, Any]:
        """Get explanation for a specific action."""
        return self.explainability.explain(action_id)

    def get_process_context(self, pid: int) -> Dict[str, Any]:
        """Get context for a process by PID."""
        return self.process_tagger.get_process_context(pid)

    def cleanup_processes(self) -> int:
        """Remove stale process mappings."""
        return self.process_tagger.cleanup()
