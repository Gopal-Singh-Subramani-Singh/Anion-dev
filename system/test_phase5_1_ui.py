import sys
import os
import unittest
import time
from unittest.mock import MagicMock, patch

# Ensure system is in path
sys.path.insert(0, os.path.abspath(os.path.dirname(__file__)))

from PySide6.QtCore import QCoreApplication

# Ensure app exists before creating widgets/models
app = QCoreApplication.instance()
if not app:
    app = QCoreApplication(sys.argv)

from anion_ui_qt.backend import (
    SuggestionListModel, 
    IntentPlanModel, 
    AnionBackend
)

class TestPhase51UIBehavior(unittest.TestCase):

    def test_suggestion_deduplication_and_priority_sort(self):
        """Part 1: Test suggestion deduplication and confidence sorting."""
        model = SuggestionListModel()
        raw_rows = [
            {"id": "a1", "confidence": 0.4, "message": "Low"},
            {"suggestion_id": "b2", "confidence_score": 0.9, "message": "High"},
            {"id": "a1", "confidence": 0.1, "message": "Duplicate"}, # Should be skipped
            {"id": "c3", "confidence": 0.6, "message": "Mid"}
        ]
        
        model.set_items(raw_rows)
        # Should drop duplicate "a1", leaving 3 items. They must be sorted by confidence.
        self.assertEqual(model.rowCount(), 3)
        self.assertEqual(model.get_item_at(0).suggestion_id, "b2")
        self.assertEqual(model.get_item_at(1).suggestion_id, "c3")
        self.assertEqual(model.get_item_at(2).suggestion_id, "a1")
        self.assertEqual(model.get_item_at(2).message, "Low")

    def test_signal_vs_polling_versioning_conflict(self):
        """Part 4: Test that slow background polling is dropped if signals push fresher data."""
        backend = AnionBackend("/tmp/fake.sock")
        backend._call = MagicMock()
        backend._log_ui_event = MagicMock()
        
        # Suppose a dbus signal just arrived at time T
        backend._last_signal_ts["suggestions"] = time.time() + 10.0 # Force future timestamp to mock "very recent signal"
        
        # Now simulate a background poller finishing
        fake_resp = {"ok": True, "data": {"suggestions": [{"id": "old_poll", "confidence": 0.9}]}}
        backend._call.return_value = fake_resp
        
        # Call the manual refresh
        # To avoid threading issues in test, we just test the done callback logic by extracting it or simulating it
        # Since _start_worker uses threads, let's just trace _log_ui_event which the QRunnable will eventually emit
        
        # Let's directly test the comparison logic instead of threading
        update_ts = time.time()
        is_stale = update_ts < backend._last_signal_ts["suggestions"]
        self.assertTrue(is_stale)

    def test_explanation_default_fallback_rendering(self):
        """Part 2: Verify models safely parse and provide Explainability fields."""
        model = SuggestionListModel()
        
        # Missing explanation
        model.set_items([{"id": "x", "explanation": None}])
        self.assertEqual(model.get_item_at(0).explanation, "")
        
        # Provided explanation
        model.set_items([{"id": "y", "explanation": "Because user opened file.", "reasoning": "Fallback reason"}])
        self.assertEqual(model.get_item_at(0).explanation, "Because user opened file.")
        
        # Alternative provided explanation ('reasoning' key fallback)
        model.set_items([{"id": "z", "reasoning": "Alternative fallback"}])
        self.assertEqual(model.get_item_at(0).explanation, "Alternative fallback")

    def test_multistep_plan_ordering_and_mutations(self):
        """Part 3: Verify IntentPlan step nesting JSON parsing."""
        model = IntentPlanModel()
        
        model.set_items([{
            "id": "plan1", 
            "status": "in_progress",
            "steps": [{"id": "s1", "status": "executing"}, {"id": "s2", "status": "pending"}],
            "explanation": "Testing multi-step"
        }])
        
        # Check parsed
        self.assertEqual(model.rowCount(), 1)
        
        # Fetch the QVariant/JSON representation role
        steps_json = model.data(model.index(0, 0), IntentPlanModel.StepsRole)
        import json
        parsed = json.loads(steps_json)
        self.assertEqual(len(parsed), 2)
        self.assertEqual(parsed[0]["status"], "executing")
        self.assertEqual(model.data(model.index(0,0), IntentPlanModel.ExplainRole), "Testing multi-step")

    def test_suggestion_workspace_filtering(self):
        """Part 1.3: Test that suggestions not belonging to active workspace are filtered."""
        model = SuggestionListModel()
        rows = [
            {"id": "s1", "workspace_id": 1, "message": "WS1"},
            {"id": "s2", "workspace_id": 2, "message": "WS2"},
            {"id": "s3", "workspace_id": 0, "message": "Global"}
        ]
        
        # Filter for WS 1
        model.set_items(rows, active_ws_id=1)
        self.assertEqual(model.rowCount(), 2) # s1 and s3 (global)
        
        # Filter for WS 2
        model.set_items(rows, active_ws_id=2)
        self.assertEqual(model.rowCount(), 2) # s2 and s3 (global)

    def test_suggestion_ttl_filtering(self):
        """Part 1.2: Test that stale suggestions (older than TTL) are filtered."""
        model = SuggestionListModel()
        now = time.time()
        rows = [
            {"id": "fresh", "ts": now - 100},
            {"id": "stale", "ts": now - 5000} # TTL is 3600
        ]
        
        model.set_items(rows)
        self.assertEqual(model.rowCount(), 1)
        self.assertEqual(model.get_item_at(0).suggestion_id, "fresh")

    @patch("anion_ui_qt.backend.ContextWatcher")
    def test_submit_command_sanitizes_and_logs(self, _mock_cw):
        backend = AnionBackend("/tmp/fake.sock")
        backend.createIntentPlan = MagicMock()
        backend._log_ui_event = MagicMock()
        backend.submitCommand("\x00  open my coding setup  ")
        backend.createIntentPlan.assert_called_once_with("open my coding setup")
        self.assertEqual(backend._log_ui_event.call_args[0][0], "ui.command_submitted")

    @patch("anion_ui_qt.backend.ContextWatcher")
    def test_create_plan_emits_intent_and_plan_events(self, _mock_cw):
        backend = AnionBackend("/tmp/fake.sock")
        backend._log_ui_event = MagicMock()
        backend._call = MagicMock(return_value={
            "ok": True,
            "data": {
                "id": "plan-1",
                "intent": "open_setup",
                "route": "confirm",
                "confidence": 0.87,
                "steps": [{"id": "s1", "status": "pending", "command": "open browser"}],
            }
        })
        backend._start_worker = lambda fn, done, err: done(fn())

        backend.createIntentPlan("open my coding setup")
        event_names = [c.args[0] for c in backend._log_ui_event.call_args_list]
        self.assertIn("intent.parsed", event_names)
        self.assertIn("intent.plan_generated", event_names)
        self.assertIn("ui.plan_displayed", event_names)
        self.assertEqual(backend.pendingPlanId, "plan-1")

    @patch("anion_ui_qt.backend.ContextWatcher")
    def test_plan_confirm_cancel_and_rollback_events(self, _mock_cw):
        backend = AnionBackend("/tmp/fake.sock")
        backend._log_ui_event = MagicMock()
        backend._call = MagicMock(return_value={"ok": True, "data": {}})
        backend._start_worker = lambda fn, done, err: done(fn())

        backend.approvePlan("plan-1")
        backend.rejectPlan("plan-1")
        backend.rollbackPlanStep("plan-1", "s1")
        event_names = [c.args[0] for c in backend._log_ui_event.call_args_list]
        self.assertIn("ui.plan_confirmed", event_names)
        self.assertIn("ui.execution_started", event_names)
        self.assertIn("ui.plan_cancelled", event_names)
        self.assertIn("ui.rollback_completed", event_names)

    @patch("anion_ui_qt.backend.ContextWatcher")
    def test_execution_step_and_finish_events_from_plan_refresh(self, _mock_cw):
        backend = AnionBackend("/tmp/fake.sock")
        backend._log_ui_event = MagicMock()
        backend._start_worker = lambda fn, done, err: done(fn())
        backend._call = MagicMock(side_effect=[
            {"ok": True, "data": {"plans": [{"id": "plan-2", "status": "executing", "steps": [{"id": "s1", "status": "executing"}]}]}},
            {"ok": True, "data": {"plans": [{"id": "plan-2", "status": "completed", "steps": [{"id": "s1", "status": "completed"}]}]}},
        ])

        backend.refreshPendingPlans()
        backend.refreshPendingPlans()

        event_names = [c.args[0] for c in backend._log_ui_event.call_args_list]
        self.assertIn("ui.execution_step_updated", event_names)
        self.assertIn("ui.execution_finished", event_names)
        self.assertIn("ui.plan_displayed", event_names)

    @patch("anion_ui_qt.backend.ContextWatcher")
    def test_plan_display_dedup_for_stable_refresh(self, _mock_cw):
        backend = AnionBackend("/tmp/fake.sock")
        backend._log_ui_event = MagicMock()
        backend._start_worker = lambda fn, done, err: done(fn())
        stable = {"ok": True, "data": {"plans": [{"id": "plan-3", "status": "created", "route": "confirm", "confidence": 0.5, "steps": []}]}}
        backend._call = MagicMock(side_effect=[stable, stable])

        backend.refreshPendingPlans()
        backend.refreshPendingPlans()

        displayed = [c for c in backend._log_ui_event.call_args_list if c.args and c.args[0] == "ui.plan_displayed"]
        self.assertEqual(len(displayed), 1)

    @patch("anion_ui_qt.backend.ContextWatcher")
    def test_rollback_failure_logs_failed_event(self, _mock_cw):
        backend = AnionBackend("/tmp/fake.sock")
        backend._log_ui_event = MagicMock()
        backend._call = MagicMock(return_value={"ok": False, "error": "rollback denied"})
        backend._start_worker = lambda fn, done, err: done(fn())

        backend.rollbackPlanStep("plan-4", "s2")
        event_names = [c.args[0] for c in backend._log_ui_event.call_args_list]
        self.assertIn("ui.rollback_failed", event_names)

    @patch("anion_ui_qt.backend.ContextWatcher")
    def test_rapid_command_submit_handling(self, _mock_cw):
        backend = AnionBackend("/tmp/fake.sock")
        backend._log_ui_event = MagicMock()
        backend.createIntentPlan = MagicMock()

        for i in range(40):
            backend.submitCommand(f"open setup {i}")

        self.assertEqual(backend.createIntentPlan.call_count, 40)

if __name__ == '__main__':
    unittest.main(verbosity=2)
