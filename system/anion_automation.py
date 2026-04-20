#!/usr/bin/env python3
"""
Anion Phase 11: Automation UX Layer — Core Engine

Exposes existing automation capabilities as explicit, user-controlled features.
All execution flows through: Intent → ExecutionEngine → Safety → Confidence → Rollback.

NO new backends. NO bypassing safety. NO randomness.
"""

import datetime as dt
import json
import logging
import os
import sys
import threading
import time
import uuid
from dataclasses import dataclass, field, asdict
from typing import Any, Dict, List, Optional, Tuple

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

logging.basicConfig(level=logging.INFO, format='%(asctime)s - [%(name)s] %(levelname)s: %(message)s')
logger = logging.getLogger("anion-automation")


def _iso_now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ═══════════════════════════════════════════════════════════════════════════
# Constants
# ═══════════════════════════════════════════════════════════════════════════

MAX_ACTIVE_AUTOMATIONS = 50
MAX_TRIGGERS_PER_MINUTE = 10
MAX_CASCADE_DEPTH = 1  # no chaining
DEFAULT_COOLDOWN_SEC = 60
EXECUTION_TIMEOUT_SEC = 30

SUPPORTED_TRIGGERS = (
    "workspace_opened",
    "file_accessed",
    "focus_state_change",
    "idle_state",
    "explicit_event",
    "manual",  # routine only
)

SUPPORTED_TOOLS = (
    "fs.create_dir", "fs.move", "fs.open_file",
    "search.query", "context.get_recent",
    "system.run_safe_command", "system.sleep",
    "snapshot.create", "snapshot.list",
    "workspace.list", "workspace.resume",
    "triage.start_scan", "triage.move_to_trash",
    "triage.resolve_duplicates", "triage.restore_from_trash", "triage.undo_action",
    "semantic_ux.show_related", "semantic_ux.find_similar",
    "semantic_ux.explore_context", "semantic_ux.related_to_current",
)

PRIORITY_MAP = {"critical": 4, "high": 3, "medium": 2, "low": 1}


# ═══════════════════════════════════════════════════════════════════════════
# Automation Entity Model
# ═══════════════════════════════════════════════════════════════════════════

@dataclass
class Automation:
    automation_id: str = ""
    type: str = "rule"           # "rule" | "routine"
    name: str = ""
    description: str = ""
    trigger: Dict = field(default_factory=dict)   # {"type": "...", ...}
    actions: List[Dict] = field(default_factory=list)  # [{"tool": "...", "args": {...}}]
    priority: str = "medium"     # "critical" | "high" | "medium" | "low"
    enabled: bool = True
    confidence_score: float = 0.0
    last_executed_ts: str = ""
    cooldown_window: int = 0     # seconds
    created_at: str = ""
    source: str = "user"

    def to_dict(self) -> Dict:
        d = asdict(self)
        return d

    @classmethod
    def from_dict(cls, d: Dict) -> "Automation":
        trigger = d.get("trigger", {})
        if isinstance(trigger, str):
            try:
                trigger = json.loads(trigger)
            except Exception:
                trigger = {"type": trigger}
        actions = d.get("actions", [])
        if isinstance(actions, str):
            try:
                actions = json.loads(actions)
            except Exception:
                actions = []
        return cls(
            automation_id=d.get("automation_id", ""),
            type=d.get("type", "rule"),
            name=d.get("name", ""),
            description=d.get("description", ""),
            trigger=trigger,
            actions=actions,
            priority=d.get("priority", "medium"),
            enabled=bool(d.get("enabled", True)),
            confidence_score=float(d.get("confidence_score", 0.0)),
            last_executed_ts=d.get("last_executed_ts", ""),
            cooldown_window=int(d.get("cooldown_window", 0)),
            created_at=d.get("created_at", ""),
            source=d.get("source", "user"),
        )

    @classmethod
    def from_db_row(cls, row: Dict) -> "Automation":
        trigger = row.get("trigger_json", "{}")
        if isinstance(trigger, str):
            try:
                trigger = json.loads(trigger)
            except Exception:
                trigger = {}
        actions = row.get("actions_json", "[]")
        if isinstance(actions, str):
            try:
                actions = json.loads(actions)
            except Exception:
                actions = []
        return cls(
            automation_id=row.get("automation_id", ""),
            type=row.get("type", "rule"),
            name=row.get("name", ""),
            description=row.get("description", ""),
            trigger=trigger,
            actions=actions,
            priority=row.get("priority", "medium"),
            enabled=bool(row.get("enabled", 1)),
            confidence_score=float(row.get("confidence_score", 0.0)),
            last_executed_ts=row.get("last_executed_ts", ""),
            cooldown_window=int(row.get("cooldown_window", 0)),
            created_at=row.get("created_at", ""),
            source=row.get("source", "user"),
        )


# ═══════════════════════════════════════════════════════════════════════════
# Validation
# ═══════════════════════════════════════════════════════════════════════════

def validate_automation(auto: Automation, existing: List[Automation]) -> Tuple[bool, str]:
    """Validate an automation for creation. Returns (ok, reason)."""
    # Name required
    if not auto.name or not auto.name.strip():
        return False, "Name is required"

    # Type check
    if auto.type not in ("rule", "routine"):
        return False, f"Invalid type: {auto.type}"

    # Priority check
    if auto.priority not in PRIORITY_MAP:
        return False, f"Invalid priority: {auto.priority}"

    # Trigger validation
    trigger_type = auto.trigger.get("type", "")
    if not trigger_type:
        return False, "Trigger type is required"
    if trigger_type not in SUPPORTED_TRIGGERS:
        return False, f"Unsupported trigger: {trigger_type}"
    if auto.type == "routine" and trigger_type != "manual":
        return False, "Routines must use 'manual' trigger"
    if auto.type == "rule" and trigger_type == "manual":
        return False, "Rules cannot use 'manual' trigger"

    # Actions validation
    if not auto.actions:
        return False, "At least one action is required"
    for i, action in enumerate(auto.actions):
        tool = action.get("tool", "")
        if not tool:
            return False, f"Action {i}: tool is required"
        if tool not in SUPPORTED_TOOLS:
            return False, f"Action {i}: unsupported tool '{tool}'"

    # Safety: reject dangerous actions at creation time
    try:
        from anion_exec import classify_action_risk
        for i, action in enumerate(auto.actions):
            risk = classify_action_risk(action.get("tool", ""), action.get("args", {}))
            if risk == "dangerous":
                return False, f"Action {i}: classified as dangerous, rejected"
    except ImportError:
        pass  # can't check — allow (exec engine will still enforce at runtime)

    # Conflict detection: same trigger + same first action
    if auto.type == "rule":
        for ex in existing:
            if not ex.enabled:
                continue
            if ex.trigger.get("type") == trigger_type:
                if ex.actions and auto.actions:
                    if (ex.actions[0].get("tool") == auto.actions[0].get("tool") and
                            ex.actions[0].get("args") == auto.actions[0].get("args")):
                        return False, f"Conflicts with existing rule '{ex.name}' (same trigger + action)"

    # Recursive trigger prevention
    if auto.type == "rule" and trigger_type == "explicit_event":
        event_name = auto.trigger.get("event_name", "")
        for action in auto.actions:
            # If an action could emit the same event that triggers this rule
            if event_name and event_name.startswith("automation."):
                return False, "Recursive trigger: action may re-trigger this automation"

    # Max automations check
    enabled_count = sum(1 for e in existing if e.enabled)
    if enabled_count >= MAX_ACTIVE_AUTOMATIONS:
        return False, f"Maximum active automations ({MAX_ACTIVE_AUTOMATIONS}) reached"

    return True, ""


# ═══════════════════════════════════════════════════════════════════════════
# Automation Engine
# ═══════════════════════════════════════════════════════════════════════════

class AutomationEngine:
    """Core automation engine. All execution through existing pipeline.

    Guarantees:
      - Deterministic: same trigger + state → same behavior
      - Safe: all actions go through ExecutionEngine safety layer
      - Bounded: max automations, trigger rate limiting, cooldowns
      - No cascading: max depth 1
      - Observable: full event emission
    """

    def __init__(self, event_logger=None, bus=None):
        self._event_logger = event_logger
        self._bus = bus
        self._lock = threading.RLock()

        # Cooldown tracking: automation_id → last_triggered_ts
        self._cooldowns: Dict[str, float] = {}
        # Execution guard: automation_id → currently_executing
        self._executing: Dict[str, bool] = {}
        # Trigger rate limiting
        self._trigger_timestamps: List[float] = []
        # Cascade depth (thread-local would be ideal, using simple counter)
        self._cascade_depth = 0
        # Last execution plan IDs for rollback
        self._last_plan_ids: Dict[str, str] = {}

        # Execution engine (fail-safe import)
        self._exec_engine = None
        try:
            from anion_exec import ExecutionEngine, ConfidenceRouter
            if bus:
                self._exec_engine = ExecutionEngine(bus)
            self._confidence_router = ConfidenceRouter
        except ImportError:
            self._confidence_router = None

        # Behavior engine (fail-safe import)
        self._behavior = None
        try:
            from anion_behavior import FocusDetector, INTERRUPTION_POLICY, PRIORITY_MAP as _BPMAP
            self._behavior_available = True
        except ImportError:
            self._behavior_available = False

        # Suppression queue for focus-blocked automations
        self._suppressed_queue: List[Automation] = []
        self._max_suppressed = 20

    # ── CRUD Operations ──

    def create_automation(self, spec: Dict) -> Tuple[Optional[Automation], str]:
        """Create a new automation from spec dict. Returns (automation, error)."""
        auto = Automation.from_dict(spec)
        auto.automation_id = auto.automation_id or str(uuid.uuid4())
        auto.created_at = auto.created_at or _iso_now()

        # Compute confidence
        if self._confidence_router and auto.actions:
            scores = []
            for a in auto.actions:
                s = self._confidence_router.compute_confidence(a.get("tool", ""), a.get("args", {}))
                scores.append(s)
            auto.confidence_score = min(scores) if scores else 0.0

        # Validate
        existing = self._load_all()
        ok, reason = validate_automation(auto, existing)
        if not ok:
            self._emit("automation.rejected", {
                "automation_id": auto.automation_id,
                "name": auto.name,
                "reason": reason,
            })
            return None, reason

        # Store
        self._store(auto)
        self._emit("automation.created", {
            "automation_id": auto.automation_id,
            "name": auto.name,
            "type": auto.type,
        })
        return auto, ""

    def list_automations(self, type_filter: str = "") -> List[Automation]:
        """List all automations, optionally filtered by type."""
        all_autos = self._load_all()
        if type_filter:
            return [a for a in all_autos if a.type == type_filter]
        return all_autos

    def get_automation(self, automation_id: str) -> Optional[Automation]:
        """Get a single automation by ID."""
        for a in self._load_all():
            if a.automation_id == automation_id:
                return a
        return None

    def enable_automation(self, automation_id: str) -> bool:
        """Enable an automation."""
        ok = self._update_field(automation_id, "enabled", 1)
        if ok:
            self._emit("automation.enabled", {"automation_id": automation_id})
        return ok

    def disable_automation(self, automation_id: str) -> bool:
        """Disable an automation."""
        ok = self._update_field(automation_id, "enabled", 0)
        if ok:
            self._emit("automation.disabled", {"automation_id": automation_id})
        return ok

    def delete_automation(self, automation_id: str) -> bool:
        """Delete an automation."""
        if not self._event_logger:
            return False
        try:
            with self._event_logger._lock:
                cur = self._event_logger._conn.cursor()
                cur.execute("DELETE FROM automations WHERE automation_id=?", (automation_id,))
                ok = cur.rowcount > 0
                self._event_logger._conn.commit()
            if ok:
                self._emit("automation.disabled", {"automation_id": automation_id, "reason": "deleted"})
            return ok
        except Exception:
            return False

    # ── Trigger Evaluation ──

    def evaluate_triggers(self, state: Dict, behavior_state: Optional[Dict] = None) -> List[Dict]:
        """Evaluate all active rule triggers against current state.

        Called by coordinator tick. Returns list of execution results.
        Deterministic: same state → same behavior.
        """
        if self._cascade_depth >= MAX_CASCADE_DEPTH:
            return []

        # Rate limiting
        now = time.time()
        self._trigger_timestamps = [t for t in self._trigger_timestamps if now - t < 60]
        if len(self._trigger_timestamps) >= MAX_TRIGGERS_PER_MINUTE:
            return []

        results = []
        rules = [a for a in self._load_all() if a.type == "rule" and a.enabled]

        # Release suppressed automations on focus state change
        focus_state = (behavior_state or {}).get("focus_state", "active")
        released = self._release_suppressed(focus_state)
        for auto in released:
            res = self._execute_automation(auto, "released_from_queue")
            if res:
                results.append(res)

        for rule in rules:
            if self._matches_trigger(rule, state, behavior_state):
                # Cooldown check
                if not self._check_cooldown(rule):
                    continue

                # Behavior suppression check
                if self._should_suppress(rule, focus_state):
                    self._enqueue_suppressed(rule)
                    continue

                # Execution guard
                if self._executing.get(rule.automation_id):
                    continue

                self._trigger_timestamps.append(now)
                res = self._execute_automation(rule, "trigger_match")
                if res:
                    results.append(res)

        return results

    def run_routine(self, automation_id: str) -> Dict:
        """Manually execute a routine. Returns execution result."""
        auto = self.get_automation(automation_id)
        if not auto:
            return {"ok": False, "error": "Automation not found"}
        if auto.type != "routine":
            return {"ok": False, "error": "Not a routine"}
        if not auto.enabled:
            return {"ok": False, "error": "Routine is disabled"}

        result = self._execute_automation(auto, "manual")
        self._emit("automation.routine_executed", {
            "automation_id": automation_id,
            "name": auto.name,
        })
        return result or {"ok": False, "error": "Execution failed"}

    # ── Trigger Matching (Deterministic) ──

    def _matches_trigger(self, auto: Automation, state: Dict, behavior_state: Optional[Dict]) -> bool:
        """Deterministic trigger matching. Same inputs → same output."""
        trigger_type = auto.trigger.get("type", "")

        if trigger_type == "workspace_opened":
            return bool(state.get("active_workspace_id"))

        elif trigger_type == "file_accessed":
            return state.get("recent_activity_level", 0) > 0

        elif trigger_type == "focus_state_change":
            if not behavior_state:
                return False
            target = auto.trigger.get("target_state", "")
            current = behavior_state.get("focus_state", "active")
            return current == target if target else behavior_state.get("state_changed", False)

        elif trigger_type == "idle_state":
            if behavior_state:
                return behavior_state.get("focus_state") == "idle"
            return state.get("recent_activity_level", 0) == 0

        elif trigger_type == "explicit_event":
            event_name = auto.trigger.get("event_name", "")
            return state.get("last_event") == event_name if event_name else False

        return False

    # ── Execution Pipeline ──

    def _execute_automation(self, auto: Automation, trigger_reason: str) -> Optional[Dict]:
        """Execute an automation through the existing pipeline.

        Flow: Automation → Intent Plan → ExecutionEngine → Safety → Confidence → Rollback
        """
        t0 = time.time()
        plan_id = str(uuid.uuid4())

        with self._lock:
            self._executing[auto.automation_id] = True

        self._emit("automation.triggered", {
            "automation_id": auto.automation_id,
            "trigger": trigger_reason,
            "name": auto.name,
        })

        try:
            self._cascade_depth += 1

            # Build execution plan compatible with ExecutionEngine
            steps = []
            for i, action in enumerate(auto.actions):
                steps.append({
                    "tool": action.get("tool", ""),
                    "args": action.get("args", {}),
                    "status": "pending",
                    "output": "",
                    "step_index": i,
                    "action_id": f"{plan_id}:{i}:{action.get('tool', '')}",
                })

            plan = {
                "id": plan_id,
                "steps": steps,
                "automation_id": auto.automation_id,
            }

            # Execute through existing engine
            result = {"ok": False, "plan_id": plan_id, "automation_id": auto.automation_id}

            if self._exec_engine:
                completion_event = threading.Event()
                execution_result = {"status": "PENDING", "steps": steps}

                def callback(status, final_steps):
                    execution_result["status"] = status
                    execution_result["steps"] = final_steps
                    completion_event.set()

                self._exec_engine.execute_plan(plan, callback)
                # Wait for completion with timeout
                completion_event.wait(timeout=EXECUTION_TIMEOUT_SEC)

                status = execution_result["status"]
                result["ok"] = status in ("COMPLETED", "PARTIAL")
                result["status"] = status
                result["steps"] = execution_result["steps"]
            else:
                # No exec engine — dry run (for testing)
                result["ok"] = True
                result["status"] = "DRY_RUN"
                result["steps"] = steps

            latency_ms = int((time.time() - t0) * 1000)
            result["latency_ms"] = latency_ms

            # Update last executed
            self._update_field(auto.automation_id, "last_executed_ts", _iso_now())
            self._cooldowns[auto.automation_id] = time.time()
            self._last_plan_ids[auto.automation_id] = plan_id

            event_name = "automation.executed" if result["ok"] else "automation.failed"
            self._emit(event_name, {
                "automation_id": auto.automation_id,
                "plan_id": plan_id,
                "latency_ms": latency_ms,
                "status": result.get("status", ""),
            })

            return result

        except Exception as e:
            latency_ms = int((time.time() - t0) * 1000)
            self._emit("automation.failed", {
                "automation_id": auto.automation_id,
                "error": str(e),
                "latency_ms": latency_ms,
            })
            return {"ok": False, "error": str(e), "automation_id": auto.automation_id}

        finally:
            self._cascade_depth = max(0, self._cascade_depth - 1)
            with self._lock:
                self._executing[auto.automation_id] = False

    # ── Explainability ──

    def explain_automation(self, automation_id: str) -> Dict:
        """Explain an automation: what triggers it, what it does, confidence."""
        auto = self.get_automation(automation_id)
        if not auto:
            return {"incomplete": True, "error": "not_found", "automation_id": automation_id}

        trigger_desc = auto.trigger.get("type", "unknown")
        if trigger_desc == "explicit_event":
            trigger_desc += f": {auto.trigger.get('event_name', '?')}"
        elif trigger_desc == "focus_state_change":
            trigger_desc += f" → {auto.trigger.get('target_state', 'any')}"

        actions_summary = []
        for a in auto.actions:
            tool = a.get("tool", "unknown")
            args_str = json.dumps(a.get("args", {}))[:100]
            actions_summary.append(f"{tool}({args_str})")

        explanation = {
            "automation_id": automation_id,
            "name": auto.name,
            "type": auto.type,
            "trigger_condition": trigger_desc,
            "reasoning": f"This {auto.type} fires when '{trigger_desc}' and executes {len(auto.actions)} action(s).",
            "actions_summary": actions_summary,
            "confidence_score": auto.confidence_score,
            "priority": auto.priority,
            "last_executed": auto.last_executed_ts or "never",
            "enabled": auto.enabled,
            "incomplete": False,
        }

        # Enrich with execution engine explainability if available
        plan_id = self._last_plan_ids.get(automation_id)
        if plan_id and self._exec_engine:
            try:
                for i, a in enumerate(auto.actions):
                    action_id = f"{plan_id}:{i}:{a.get('tool', '')}"
                    detail = self._exec_engine.explain_action(action_id)
                    if not detail.get("incomplete"):
                        explanation["last_execution_detail"] = detail
                        break
            except Exception:
                pass

        return explanation

    # ── Rollback ──

    def rollback_automation(self, automation_id: str) -> Dict:
        """Rollback the last execution of an automation."""
        plan_id = self._last_plan_ids.get(automation_id)
        if not plan_id:
            return {"ok": False, "error": "No execution to rollback", "automation_id": automation_id}

        auto = self.get_automation(automation_id)
        if not auto:
            return {"ok": False, "error": "Automation not found", "automation_id": automation_id}

        if not self._exec_engine:
            return {"ok": False, "error": "Execution engine unavailable"}

        results = []
        all_ok = True
        for i in reversed(range(len(auto.actions))):
            action_id = f"{plan_id}:{i}:{auto.actions[i].get('tool', '')}"
            try:
                res = self._exec_engine.rollback_action(action_id)
                results.append(res)
                if not res.get("ok"):
                    all_ok = False
            except Exception as e:
                results.append({"ok": False, "error": str(e), "action_id": action_id})
                all_ok = False

        event = "automation.rollback_success" if all_ok else "automation.rollback_failed"
        self._emit(event, {"automation_id": automation_id, "plan_id": plan_id})

        return {"ok": all_ok, "automation_id": automation_id, "results": results}

    # ── Loop Prevention ──

    def _check_cooldown(self, auto: Automation) -> bool:
        """Check if automation is past its cooldown window."""
        cooldown = auto.cooldown_window or DEFAULT_COOLDOWN_SEC
        last = self._cooldowns.get(auto.automation_id, 0)
        return (time.time() - last) >= cooldown

    # ── Behavior Integration ──

    def _should_suppress(self, auto: Automation, focus_state: str) -> bool:
        """Check if automation should be suppressed based on focus state."""
        if auto.priority == "critical":
            return False  # critical always passes
        if focus_state == "focused":
            return auto.priority in ("low", "medium")
        if focus_state == "active":
            return auto.priority == "low"
        return False

    def _enqueue_suppressed(self, auto: Automation) -> None:
        """Queue a suppressed automation for later release."""
        with self._lock:
            # Dedup
            for s in self._suppressed_queue:
                if s.automation_id == auto.automation_id:
                    return
            if len(self._suppressed_queue) >= self._max_suppressed:
                self._suppressed_queue.pop(0)  # FIFO eviction
            self._suppressed_queue.append(auto)

    def _release_suppressed(self, focus_state: str) -> List[Automation]:
        """Release queued automations if focus state allows."""
        if focus_state in ("focused",):
            return []
        released = []
        with self._lock:
            remaining = []
            for auto in self._suppressed_queue:
                if not self._should_suppress(auto, focus_state):
                    released.append(auto)
                else:
                    remaining.append(auto)
            self._suppressed_queue = remaining
        return released[:3]  # max 3 per cycle

    # ── Storage (uses existing EventLogger SQLite) ──

    def _load_all(self) -> List[Automation]:
        """Load all automations from DB."""
        if not self._event_logger:
            return []
        try:
            with self._event_logger._lock:
                cur = self._event_logger._conn.cursor()
                cur.execute("SELECT * FROM automations ORDER BY created_at ASC")
                rows = cur.fetchall()
            return [Automation.from_db_row(dict(r)) for r in rows]
        except Exception:
            return []

    def _store(self, auto: Automation) -> bool:
        """Store an automation to DB."""
        if not self._event_logger:
            return False
        try:
            with self._event_logger._lock:
                cur = self._event_logger._conn.cursor()
                cur.execute("""
                    INSERT OR REPLACE INTO automations
                    (automation_id, type, name, description, trigger_json, actions_json,
                     priority, enabled, confidence_score, last_executed_ts,
                     cooldown_window, created_at, source)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
                """, (
                    auto.automation_id, auto.type, auto.name, auto.description,
                    json.dumps(auto.trigger), json.dumps(auto.actions),
                    auto.priority, int(auto.enabled), auto.confidence_score,
                    auto.last_executed_ts, auto.cooldown_window,
                    auto.created_at, auto.source,
                ))
                self._event_logger._conn.commit()
            return True
        except Exception as e:
            logger.error(f"Failed to store automation: {e}")
            return False

    def _update_field(self, automation_id: str, field: str, value: Any) -> bool:
        """Update a single field on an automation."""
        if not self._event_logger:
            return False
        allowed_fields = {"enabled", "last_executed_ts", "confidence_score"}
        if field not in allowed_fields:
            return False
        try:
            with self._event_logger._lock:
                cur = self._event_logger._conn.cursor()
                cur.execute(f"UPDATE automations SET {field}=? WHERE automation_id=?",
                            (value, automation_id))
                ok = cur.rowcount > 0
                self._event_logger._conn.commit()
            return ok
        except Exception:
            return False

    # ── Observability ──

    def _emit(self, event_name: str, data: Dict) -> None:
        """Emit an observability event."""
        data["timestamp"] = _iso_now()
        if "latency_ms" not in data:
            data["latency_ms"] = 0
        if self._event_logger:
            try:
                self._event_logger.log_event("system", event_name, data)
            except Exception:
                pass
        logger.info(f"[automation] {event_name}: {json.dumps(data)[:200]}")
