#!/usr/bin/env python3
"""
anion_desktop_actions.py — Phase G: Action Safety Layer + Plan-Based Execution

Safe, validated, logged, reversible execution wrapper for desktop actions.

Flow:
  Intent → Plan Generation → User Approval → Safe Execution → Result Feedback

Safety:
  - All actions validated before execution
  - All actions logged with full metadata
  - Timeout protection on every subprocess call
  - Rollback support for reversible operations
  - No shell passthrough, no arbitrary commands
"""

import logging
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger("anion-desktop-actions")


# ── Action Types ─────────────────────────────────────────────────────────────

class ActionType:
    FOCUS_WINDOW = "focus_window"
    MOVE_WINDOW = "move_window"
    RESIZE_WINDOW = "resize_window"
    SWITCH_WORKSPACE = "switch_workspace"
    LAUNCH_APP = "launch_app"
    FOCUS_MODE_ENTER = "focus_mode_enter"
    FOCUS_MODE_EXIT = "focus_mode_exit"


# ── Action Record ────────────────────────────────────────────────────────────

@dataclass
class ActionRecord:
    """Full record of a desktop action for logging and rollback."""
    action_id: str = ""
    action_type: str = ""
    params: dict[str, Any] = field(default_factory=dict)
    timestamp: float = 0.0
    success: bool = False
    error: str = ""
    duration_ms: int = 0
    rollback_data: dict[str, Any] = field(default_factory=dict)
    validated: bool = False
    plan_id: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "action_id": self.action_id,
            "action_type": self.action_type,
            "params": self.params,
            "timestamp": self.timestamp,
            "success": self.success,
            "error": self.error,
            "duration_ms": self.duration_ms,
            "validated": self.validated,
            "plan_id": self.plan_id,
        }


# ── Environment Action Plan ─────────────────────────────────────────────────

@dataclass
class EnvironmentPlan:
    """A multi-step environment action plan requiring user approval."""
    plan_id: str = ""
    intent: str = ""
    description: str = ""
    steps: list[dict[str, Any]] = field(default_factory=list)
    approved: bool = False
    executed: bool = False
    created_at: float = 0.0
    results: list[ActionRecord] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "plan_id": self.plan_id,
            "intent": self.intent,
            "description": self.description,
            "steps": self.steps,
            "approved": self.approved,
            "executed": self.executed,
            "created_at": self.created_at,
            "results": [r.to_dict() for r in self.results],
        }

    def human_summary(self) -> str:
        """Generate a human-readable plan summary."""
        lines = [self.description]
        lines.append("\nSteps:")
        for i, step in enumerate(self.steps):
            desc = step.get("description", step.get("action_type", "action"))
            lines.append(f"  {i+1}. {desc}")
        lines.append("\n[Proceed] [Modify] [Cancel]")
        return "\n".join(lines)


# ── Validation ───────────────────────────────────────────────────────────────

class ActionValidator:
    """Validates desktop actions before execution."""

    def __init__(self, wm=None):
        self._wm = wm

    def validate(self, action_type: str, params: dict[str, Any]) -> tuple:
        """Validate an action. Returns (valid: bool, error: str)."""
        validators = {
            ActionType.FOCUS_WINDOW: self._validate_focus,
            ActionType.MOVE_WINDOW: self._validate_move,
            ActionType.RESIZE_WINDOW: self._validate_resize,
            ActionType.SWITCH_WORKSPACE: self._validate_switch,
            ActionType.LAUNCH_APP: self._validate_launch,
            ActionType.FOCUS_MODE_ENTER: self._validate_focus_mode,
            ActionType.FOCUS_MODE_EXIT: self._validate_focus_mode,
        }
        validator = validators.get(action_type)
        if not validator:
            return False, f"Unknown action type: {action_type}"
        return validator(params)

    def _validate_focus(self, params: dict) -> tuple:
        window_id = params.get("window_id", "")
        if not window_id:
            return False, "window_id is required"
        if self._wm:
            state = self._wm.get_state()
            ids = [w.id for w in state.get_all_windows()]
            if window_id not in ids:
                return False, f"Window {window_id} does not exist"
        return True, ""

    def _validate_move(self, params: dict) -> tuple:
        window_id = params.get("window_id", "")
        workspace = params.get("workspace", "")
        if not window_id:
            return False, "window_id is required"
        if not workspace:
            return False, "workspace is required"
        if self._wm:
            state = self._wm.get_state()
            ids = [w.id for w in state.get_all_windows()]
            if window_id not in ids:
                return False, f"Window {window_id} does not exist"
        return True, ""

    def _validate_resize(self, params: dict) -> tuple:
        window_id = params.get("window_id", "")
        width = params.get("width", 0)
        height = params.get("height", 0)
        if not window_id:
            return False, "window_id is required"
        if not isinstance(width, int) or not isinstance(height, int):
            return False, "width and height must be integers"
        if width < 100 or height < 100:
            return False, "Minimum size is 100x100"
        if width > 7680 or height > 4320:
            return False, "Maximum size is 7680x4320"
        return True, ""

    def _validate_switch(self, params: dict) -> tuple:
        workspace = params.get("workspace", "")
        if not workspace:
            return False, "workspace name is required"
        return True, ""

    def _validate_launch(self, params: dict) -> tuple:
        app = params.get("app", "")
        if not app:
            return False, "app name is required"
        if self._wm and not self._wm.is_app_whitelisted(app):
            return False, f"App '{app}' is not in the safe launch list"
        return True, ""

    def _validate_focus_mode(self, params: dict) -> tuple:
        return True, ""


# ── Safe Executor ────────────────────────────────────────────────────────────

class DesktopActionExecutor:
    """Executes validated desktop actions safely with logging and rollback.

    Usage:
        executor = DesktopActionExecutor(window_manager, event_logger)
        plan = executor.create_plan("focus mode", [...steps...])
        # User approves via UI
        executor.approve_plan(plan.plan_id)
        results = executor.execute_plan(plan.plan_id)
    """

    MAX_RETRIES = 1
    TIMEOUT_SECONDS = 10

    def __init__(self, wm=None, event_logger=None):
        self._wm = wm
        self._event_logger = event_logger
        self._validator = ActionValidator(wm)
        self._action_log: list[ActionRecord] = []
        self._pending_plans: dict[str, EnvironmentPlan] = {}
        self._focus_mode_state: dict | None = None  # saved layout for restore

    # ── Plan Management ──

    def create_plan(
        self, intent: str, description: str, steps: list[dict[str, Any]]
    ) -> EnvironmentPlan:
        """Create an environment action plan (requires approval)."""
        plan = EnvironmentPlan(
            plan_id=str(uuid.uuid4())[:8],
            intent=intent,
            description=description,
            steps=steps,
            created_at=time.time(),
        )
        self._pending_plans[plan.plan_id] = plan
        self._log_event("environment_plan_created", plan.to_dict())
        return plan

    def approve_plan(self, plan_id: str) -> bool:
        """Approve a pending plan for execution."""
        plan = self._pending_plans.get(plan_id)
        if not plan:
            return False
        plan.approved = True
        self._log_event("environment_plan_approved", {"plan_id": plan_id})
        return True

    def cancel_plan(self, plan_id: str) -> bool:
        """Cancel a pending plan."""
        plan = self._pending_plans.pop(plan_id, None)
        if plan:
            self._log_event("environment_plan_cancelled", {"plan_id": plan_id})
            return True
        return False

    def execute_plan(self, plan_id: str) -> list[ActionRecord]:
        """Execute an approved plan. Returns list of action records."""
        plan = self._pending_plans.get(plan_id)
        if not plan:
            logger.warning("Plan %s not found", plan_id)
            return []
        if not plan.approved:
            logger.warning("Plan %s not approved", plan_id)
            return []
        if plan.executed:
            logger.warning("Plan %s already executed", plan_id)
            return plan.results

        results = []
        for step in plan.steps:
            action_type = step.get("action_type", "")
            params = step.get("params", {})
            record = self.execute_safe_action(action_type, params, plan_id=plan_id)
            results.append(record)
            if not record.success:
                logger.warning("Plan %s step failed: %s", plan_id, record.error)
                break  # Stop on first failure

        plan.executed = True
        plan.results = results
        self._log_event("environment_plan_executed", {
            "plan_id": plan_id,
            "steps_total": len(plan.steps),
            "steps_succeeded": sum(1 for r in results if r.success),
        })
        return results

    def get_pending_plan(self, plan_id: str) -> EnvironmentPlan | None:
        return self._pending_plans.get(plan_id)

    # ── Single Action Execution ──

    def execute_safe_action(
        self, action_type: str, params: dict[str, Any], plan_id: str = ""
    ) -> ActionRecord:
        """Execute a single validated, logged action."""
        record = ActionRecord(
            action_id=str(uuid.uuid4())[:8],
            action_type=action_type,
            params=params,
            timestamp=time.time(),
            plan_id=plan_id,
        )

        # 1. Validate
        valid, error = self._validator.validate(action_type, params)
        if not valid:
            record.error = error
            record.validated = False
            self._log_action(record)
            return record
        record.validated = True

        # 2. Capture rollback state
        record.rollback_data = self._capture_rollback(action_type, params)

        # 3. Execute — routed through the unified guardrail so desktop
        #    mutations are governed + audited like every other action.
        start = time.time()
        try:
            try:
                from anion_guardrail import Action as GAction
                from anion_guardrail import get_guardrail
            except Exception:
                GAction = None
            if GAction is not None:
                gr = get_guardrail().enforce(
                    GAction(kind=f"desktop:{getattr(action_type, 'value', action_type)}",
                            actor="desktop", route="local", provider="local_ollama",
                            intent="desktop_action", payload={"params": dict(params)}),
                    lambda _a: self._dispatch_action(action_type, params),
                )
                if gr.allowed:
                    success = bool(gr.result)
                else:
                    success = False
                    record.error = f"blocked by guardrail [{gr.stage}]: {gr.reason}"
            else:
                success = self._dispatch_action(action_type, params)
            record.success = success
            if not success and not record.error:
                record.error = "Action execution returned failure"
        except Exception as e:
            record.success = False
            record.error = str(e)
            logger.error("Action %s failed: %s", action_type, e)

        record.duration_ms = int((time.time() - start) * 1000)

        # 4. Log
        self._log_action(record)
        self._action_log.append(record)

        # 5. Invalidate desktop state cache
        if self._wm and record.success:
            self._wm.get_state(force_refresh=True)

        return record

    def _dispatch_action(self, action_type: str, params: dict) -> bool:
        """Dispatch to the appropriate WM method."""
        if not self._wm:
            return False

        dispatch = {
            ActionType.FOCUS_WINDOW: lambda: self._wm.focus_window(params["window_id"]),
            ActionType.MOVE_WINDOW: lambda: self._wm.move_window(
                params["window_id"], params["workspace"]
            ),
            ActionType.RESIZE_WINDOW: lambda: self._wm.resize_window(
                params["window_id"], params["width"], params["height"]
            ),
            ActionType.SWITCH_WORKSPACE: lambda: self._wm.switch_workspace(params["workspace"]),
            ActionType.LAUNCH_APP: lambda: self._wm.launch_app(params["app"]),
            ActionType.FOCUS_MODE_ENTER: lambda: self._enter_focus_mode(params),
            ActionType.FOCUS_MODE_EXIT: lambda: self._exit_focus_mode(),
        }

        handler = dispatch.get(action_type)
        if not handler:
            return False
        return handler()

    # ── Focus Mode ──

    def _enter_focus_mode(self, params: dict) -> bool:
        """Enter focus mode: save layout, move distractions away."""
        if not self._wm:
            return False

        state = self._wm.get_state(force_refresh=True)
        focused = state.focused_window
        if not focused:
            return False

        # Save current layout for restore
        self._focus_mode_state = {
            "focused_workspace": state.focused_workspace,
            "moved_windows": [],
        }

        target_workspace = params.get("target_workspace", "")
        if not target_workspace:
            # Find/create a "distraction" workspace
            ws_names = [ws.name for ws in state.workspaces]
            for candidate in ["9", "8", "scratch"]:
                if candidate not in ws_names or candidate != state.focused_workspace:
                    target_workspace = candidate
                    break
            if not target_workspace:
                target_workspace = "9"

        # Move non-focused windows from current workspace
        for ws in state.workspaces:
            if ws.name != state.focused_workspace:
                continue
            for w in ws.windows:
                if w.id != focused.id:
                    if self._wm.move_window(w.id, target_workspace):
                        self._focus_mode_state["moved_windows"].append({
                            "id": w.id,
                            "original_workspace": ws.name,
                        })

        return True

    def _exit_focus_mode(self) -> bool:
        """Exit focus mode: restore previous layout."""
        if not self._focus_mode_state or not self._wm:
            return False

        for moved in self._focus_mode_state.get("moved_windows", []):
            self._wm.move_window(moved["id"], moved["original_workspace"])

        self._focus_mode_state = None
        return True

    @property
    def in_focus_mode(self) -> bool:
        return self._focus_mode_state is not None

    # ── Rollback ──

    def _capture_rollback(self, action_type: str, params: dict) -> dict:
        """Capture state needed to reverse an action."""
        if not self._wm:
            return {}

        if action_type == ActionType.MOVE_WINDOW:
            state = self._wm.get_state()
            for w in state.get_all_windows():
                if w.id == params.get("window_id"):
                    return {"original_workspace": w.workspace}

        if action_type == ActionType.SWITCH_WORKSPACE:
            state = self._wm.get_state()
            return {"original_workspace": state.focused_workspace}

        return {}

    def rollback_action(self, action_id: str) -> bool:
        """Attempt to rollback a previous action."""
        record = None
        for r in reversed(self._action_log):
            if r.action_id == action_id:
                record = r
                break
        if not record or not record.success:
            return False

        if record.action_type == ActionType.MOVE_WINDOW:
            orig_ws = record.rollback_data.get("original_workspace")
            if orig_ws and self._wm:
                return self._wm.move_window(record.params["window_id"], orig_ws)

        if record.action_type == ActionType.SWITCH_WORKSPACE:
            orig_ws = record.rollback_data.get("original_workspace")
            if orig_ws and self._wm:
                return self._wm.switch_workspace(orig_ws)

        return False

    # ── Logging ──

    def _log_action(self, record: ActionRecord) -> None:
        logger.info(
            "ACTION [%s] type=%s validated=%s success=%s duration=%dms error=%s",
            record.action_id, record.action_type, record.validated,
            record.success, record.duration_ms, record.error or "none",
        )
        self._log_event("environment_action", record.to_dict())

    def _log_event(self, event_type: str, data: dict) -> None:
        if self._event_logger:
            try:
                self._event_logger.log_event("system", f"desktop.{event_type}", data)
            except Exception:
                pass

    @property
    def action_history(self) -> list[ActionRecord]:
        return list(self._action_log)


# ── Plan Builder Helpers ─────────────────────────────────────────────────────

def build_focus_plan(wm, app_name: str = "") -> EnvironmentPlan | None:
    """Build a plan to focus a specific window."""
    if not wm:
        return None
    state = wm.get_state()
    if app_name:
        win = state.find_window_by_app(app_name)
        if not win:
            return None
        executor = DesktopActionExecutor(wm)
        return executor.create_plan(
            intent=f"Focus {app_name}",
            description=f"I'll switch focus to {win.app} ({win.title[:40]}).",
            steps=[{
                "action_type": ActionType.FOCUS_WINDOW,
                "params": {"window_id": win.id},
                "description": f"Focus {win.app}",
            }],
        )
    return None


def build_move_plan(wm, app_name: str, target_workspace: str) -> EnvironmentPlan | None:
    """Build a plan to move a window to another workspace."""
    if not wm:
        return None
    state = wm.get_state()
    win = state.find_window_by_app(app_name)
    if not win:
        return None
    executor = DesktopActionExecutor(wm)
    return executor.create_plan(
        intent=f"Move {app_name} to workspace {target_workspace}",
        description=f"I'll move {win.app} to workspace {target_workspace} and focus it.",
        steps=[
            {
                "action_type": ActionType.MOVE_WINDOW,
                "params": {"window_id": win.id, "workspace": target_workspace},
                "description": f"Move {win.app} to workspace {target_workspace}",
            },
            {
                "action_type": ActionType.FOCUS_WINDOW,
                "params": {"window_id": win.id},
                "description": f"Focus {win.app}",
            },
        ],
    )


def build_focus_mode_plan(wm) -> EnvironmentPlan | None:
    """Build a focus mode plan."""
    if not wm:
        return None
    state = wm.get_state()
    focused = state.focused_window
    if not focused:
        return None
    executor = DesktopActionExecutor(wm)
    return executor.create_plan(
        intent="Enter focus mode",
        description=f"I'll move background apps away and keep {focused.app} focused.",
        steps=[{
            "action_type": ActionType.FOCUS_MODE_ENTER,
            "params": {},
            "description": "Move non-focused windows to another workspace",
        }],
    )
