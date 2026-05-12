import time
import logging

class AnticipationEngine:
    def __init__(self):
        self.logger = logging.getLogger("AnticipationEngine")
        self.last_predictions = {}
        self.cooldown_seconds = 300  # 5 minutes

    def should_surface_prediction_now(self, prediction_kind: str, confidence: float, context: dict) -> bool:
        """Determines if a prediction should be surfaced based on confidence and timing."""
        if confidence < 0.6:
            return False
            
        # Suppress weak anticipation if user is typing or in strong flow
        desktop = context.get("desktop_state", {})
        if desktop.get("is_typing", False) and confidence < 0.8:
             return False
             
        if desktop.get("flow_state", "none") == "strong" and confidence < 0.9:
             return False

        # Cooldown check
        last_time = self.last_predictions.get(prediction_kind, 0)
        if time.time() - last_time < self.cooldown_seconds:
            return False

        return True

    def _record_prediction(self, prediction_kind: str):
        self.last_predictions[prediction_kind] = time.time()

    def predict(self, context: dict, memory: dict, insights: list, desktop_state: dict | None = None) -> dict | None:
        if desktop_state is None:
            desktop_state = {}

        combined_context = {**context, "desktop_state": desktop_state}
        
        # 1. Resume unfinished work
        resume_pred = self._predict_resume_flow(combined_context, memory)
        if resume_pred and self.should_surface_prediction_now(resume_pred["prediction_kind"], resume_pred["confidence"], combined_context):
            self._record_prediction(resume_pred["prediction_kind"])
            return resume_pred

        # 2. Debugging continuation
        debug_pred = self._predict_debugging(combined_context, memory)
        if debug_pred and self.should_surface_prediction_now(debug_pred["prediction_kind"], debug_pred["confidence"], combined_context):
            self._record_prediction(debug_pred["prediction_kind"])
            return debug_pred
            
        # 3. App sequence prediction
        app_pred = self._predict_app_sequence(combined_context, memory)
        if app_pred and self.should_surface_prediction_now(app_pred["prediction_kind"], app_pred["confidence"], combined_context):
            self._record_prediction(app_pred["prediction_kind"])
            return app_pred
            
        # 4. Idle resume suggestion
        idle_pred = self._predict_idle_resume(combined_context, memory)
        if idle_pred and self.should_surface_prediction_now(idle_pred["prediction_kind"], idle_pred["confidence"], combined_context):
            self._record_prediction(idle_pred["prediction_kind"])
            return idle_pred

        # 5. Build / compile anticipation
        build_pred = self._predict_build(combined_context, memory)
        if build_pred and self.should_surface_prediction_now(build_pred["prediction_kind"], build_pred["confidence"], combined_context):
            self._record_prediction(build_pred["prediction_kind"])
            return build_pred
            
        # 6. Focus mode anticipation
        focus_pred = self._predict_focus_mode(combined_context, memory)
        if focus_pred and self.should_surface_prediction_now(focus_pred["prediction_kind"], focus_pred["confidence"], combined_context):
            self._record_prediction(focus_pred["prediction_kind"])
            return focus_pred

        # 7. Context drift detection (Phase H++)
        drift_pred = self._predict_context_drift(combined_context, memory)
        if drift_pred and self.should_surface_prediction_now(drift_pred["prediction_kind"], drift_pred["confidence"], combined_context):
            self._record_prediction(drift_pred["prediction_kind"])
            return drift_pred

        # 8. Latent task detection (Phase H++)
        latent_pred = self._predict_latent_task(combined_context, memory)
        if latent_pred and self.should_surface_prediction_now(latent_pred["prediction_kind"], latent_pred["confidence"], combined_context):
            self._record_prediction(latent_pred["prediction_kind"])
            return latent_pred

        return None

    def _predict_resume_flow(self, context: dict, memory: dict) -> dict | None:
        desktop = context.get("desktop_state", {})
        active_ws = desktop.get("workspace", "")
        
        recent_session = memory.get("recent_session", {})
        last_ws = recent_session.get("workspace", "")
        unfinished = recent_session.get("unfinished_work", False)
        active_file = context.get("active_file")
        repeated_file = active_file and active_file in recent_session.get("files", [])

        if active_ws and active_ws == last_ws and unfinished and repeated_file:
            return {
                "prediction_kind": "resume_flow",
                "confidence": 0.85,
                "reason": "workspace_match + repeated_file + unfinished_work",
                "user_facing_text": "You're back in the same auth flow as yesterday.",
                "suggestion_label": "Resume auth work",
                "suggested_action": {
                    "kind": "resume_context",
                    "payload": {}
                },
                "preload_actions": [
                    {"kind": "prepare_summary", "payload": {}},
                    {"kind": "prepare_plan", "payload": {}}
                ]
            }
        return None

    def _predict_debugging(self, context: dict, memory: dict) -> dict | None:
        desktop = context.get("desktop_state", {})
        recent_errors = memory.get("recent_errors", [])
        active_file = context.get("active_file")
        
        if recent_errors and active_file and active_file == memory.get("last_error_file"):
            return {
                "prediction_kind": "debugging_continuation",
                "confidence": 0.8,
                "reason": "repeated_file + earlier_errors",
                "user_facing_text": "This still looks like the same debugging loop around user.py.",
                "suggestion_label": "Trace the failing path",
                "suggested_action": {
                    "kind": "trace_error",
                    "payload": {}
                },
                "preload_actions": [
                    {"kind": "prepare_error_summary", "payload": {}}
                ]
            }
        return None
        
    def _predict_app_sequence(self, context: dict, memory: dict) -> dict | None:
        patterns = memory.get("app_patterns", [])
        current_app = context.get("desktop_state", {}).get("active_app", "")
        
        for pattern in patterns:
            if pattern.get("from") == current_app and pattern.get("confidence", 0) > 0.7:
                next_app = pattern.get("to")
                return {
                    "prediction_kind": "app_sequence",
                    "confidence": pattern.get("confidence", 0.75),
                    "reason": f"common pattern {current_app} -> {next_app}",
                    "user_facing_text": f"You usually open {next_app} after this file flow.",
                    "suggestion_label": f"Open {next_app}",
                    "suggested_action": {
                        "kind": "open_app",
                        "payload": {"app": next_app}
                    },
                    "preload_actions": []
                }
        return None

    def _predict_idle_resume(self, context: dict, memory: dict) -> dict | None:
        desktop = context.get("desktop_state", {})
        if desktop.get("idle_recovery", False):
            if memory.get("active_unfinished_work", False):
                return {
                    "prediction_kind": "idle_resume",
                    "confidence": 0.9,
                    "reason": "idle_recovery + unfinished_work",
                    "user_facing_text": "You paused in the middle of the continuity task.",
                    "suggestion_label": "Recap where I left off",
                    "suggested_action": {
                        "kind": "recap_task",
                        "payload": {}
                    },
                    "preload_actions": [
                        {"kind": "prepare_summary", "payload": {}}
                    ]
                }
        return None

    def _predict_build(self, context: dict, memory: dict) -> dict | None:
        desktop = context.get("desktop_state", {})
        if desktop.get("cpu_spike", False) and desktop.get("active_app") in ["terminal", "build_tool", "cargo", "make"]:
            return {
                "prediction_kind": "build_anticipation",
                "confidence": 0.85,
                "reason": "cpu_spike + terminal + recent_edits",
                "user_facing_text": "This looks like active build pressure rather than random system load.",
                "suggestion_label": "Check what's consuming CPU",
                "suggested_action": {
                    "kind": "check_cpu",
                    "payload": {}
                },
                "preload_actions": []
            }
        return None

    def _predict_focus_mode(self, context: dict, memory: dict) -> dict | None:
        desktop = context.get("desktop_state", {})
        if desktop.get("rapid_switching", False) and desktop.get("window_count", 0) > 5:
            return {
                "prediction_kind": "focus_mode",
                "confidence": 0.75,
                "reason": "rapid_switching + high_clutter",
                "user_facing_text": "You're spreading attention across several windows.",
                "suggestion_label": "Enter focus mode",
                "suggested_action": {
                    "kind": "enter_focus",
                    "payload": {}
                },
                "preload_actions": []
            }
        return None

    # ── Phase H++ patterns ──

    def _predict_context_drift(self, context: dict, memory: dict) -> dict | None:
        """Detect context drift: user switching between tasks too often.

        Signals: high window switch count + multiple distinct files + no focus target
        """
        desktop = context.get("desktop_state", {})
        switch_count = desktop.get("window_switch_count", 0) or context.get("window_switch_count", 0)
        recent_files = context.get("recent_files", [])

        # Count distinct files
        distinct_files = set()
        for f in recent_files:
            path = f.get("path", f) if isinstance(f, dict) else str(f)
            if path:
                distinct_files.add(path)

        if switch_count >= 8 and len(distinct_files) >= 4:
            most_returned = context.get("most_returned_file", "")
            if not most_returned:
                return {
                    "prediction_kind": "context_drift",
                    "confidence": 0.7,
                    "reason": "high_switching + many_files + no_focus",
                    "user_facing_text": "You've been drifting across several files without settling. Want to pick a focus?",
                    "suggestion_label": "Choose a focus target",
                    "suggested_action": {
                        "kind": "suggest_focus",
                        "payload": {"files": list(distinct_files)[:5]}
                    },
                    "preload_actions": []
                }
        return None

    def _predict_latent_task(self, context: dict, memory: dict) -> dict | None:
        """Detect latent task: file touched repeatedly but work is incomplete.

        Signals: file accessed many times + session is long + no completion marker
        """
        most_returned = context.get("most_returned_file", "")
        file_counts = context.get("file_access_counts", {})

        # Derive from recent files if counts not available
        if not file_counts:
            recent = context.get("recent_files", [])
            counts = {}
            for f in recent:
                path = f.get("path", f) if isinstance(f, dict) else str(f)
                if path:
                    counts[path] = counts.get(path, 0) + 1
            file_counts = counts

        if not file_counts:
            return None

        top_file = max(file_counts, key=file_counts.get)
        top_count = file_counts[top_file]

        session_min = context.get("session_duration_minutes", 0)

        # File accessed 6+ times in a 30+ min session with no completion
        if top_count >= 6 and session_min >= 30:
            import os
            short = os.path.basename(top_file)
            completed = memory.get("completed_tasks", [])
            if top_file not in completed:
                return {
                    "prediction_kind": "latent_task",
                    "confidence": 0.72,
                    "reason": f"repeated_access({top_count}x) + long_session({session_min:.0f}min) + incomplete",
                    "user_facing_text": f"You keep returning to `{short}` but it doesn't seem resolved. Need help?",
                    "suggestion_label": f"Help with {short}",
                    "suggested_action": {
                        "kind": "assist_file",
                        "payload": {"file": top_file}
                    },
                    "preload_actions": [
                        {"kind": "prepare_file_summary", "payload": {"file": top_file}}
                    ]
                }
        return None
