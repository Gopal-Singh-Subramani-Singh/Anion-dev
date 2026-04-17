import sys
import os
import unittest
import time
from unittest.mock import MagicMock, patch

# Ensure system is in path
sys.path.insert(0, os.path.abspath(os.path.dirname(__file__)))

# Need to start QApplication before importing QObjects sometimes, but Qt handles it automatically in PySide6 nicely if we use a fixture
from PySide6.QtCore import QCoreApplication

# Ensure app exists before creating widgets/models
app = QCoreApplication.instance()
if not app:
    app = QCoreApplication(sys.argv)

from anion_ui_qt.backend import (
    CoalescingTimer, 
    ExecutionState, 
    SuggestionListModel, 
    IntentPlanModel, 
    AnionBackend
)

class TestPhase5UIHardening(unittest.TestCase):

    def test_coalescing_timer(self):
        """Component 1: Test that rapid updates are coalesced into a single apply call."""
        results = []
        
        def apply_fn(data):
            results.append(data)
            
        ct = CoalescingTimer(apply_fn, interval_ms=50)
        
        # Schedule multiple rapid updates
        ct.schedule([1])
        ct.schedule([1, 2])
        ct.schedule([1, 2, 3])
        
        # Initial state should be empty (waiting for timer)
        self.assertEqual(len(results), 0)
        
        # Wait for timer
        app.processEvents()
        time.sleep(0.1)
        app.processEvents()
        
        # Should only run once with the most recent data
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0], [1, 2, 3])

    def test_execution_state_normalization(self):
        """Component 3: Test strict state machine mapping from daemon free-form strings."""
        self.assertEqual(ExecutionState.normalize("created"), ExecutionState.CREATED)
        self.assertEqual(ExecutionState.normalize("PENDING"), ExecutionState.CREATED)
        self.assertEqual(ExecutionState.normalize("in_progress"), ExecutionState.EXECUTING)
        self.assertEqual(ExecutionState.normalize("success"), ExecutionState.COMPLETED)
        self.assertEqual(ExecutionState.normalize("error"), ExecutionState.FAILED)
        self.assertEqual(ExecutionState.normalize("unknown_random_string"), ExecutionState.CREATED)

    def test_model_error_resilience(self):
        """Component 5: Test that malformed data gracefully skips instead of crashing models."""
        # 1. SuggestionListModel
        sug_model = SuggestionListModel()
        bad_rows = [
            {"type": "valid1", "confidence": 0.9},
            None,  # Invalid: None
            "not a dict", # Invalid: str (will fail .get())
            {"type": "valid2", "confidence_score": 0.8} # Valid array format variant
        ]
        
        try:
            sug_model.set_items(bad_rows)
        except Exception as e:
            self.fail(f"SuggestionListModel.set_items crashed on bad data: {e}")
            
        self.assertEqual(sug_model.rowCount(), 2)

        # 2. IntentPlanModel
        plan_model = IntentPlanModel()
        bad_plans = [
            {"id": "p1", "intent": "valid1", "steps_json": "invalid json {["},
            {"id": "p2", "intent": "valid2", "steps": [{"cmd": "ls"}]},
            {"id": "p3", "intent": "valid3", "steps": None}
        ]
        
        try:
            plan_model.set_items(bad_plans)
        except Exception as e:
            self.fail(f"IntentPlanModel.set_items crashed on bad data: {e}")
            
        self.assertEqual(plan_model.rowCount(), 3)

    @patch("anion_ui_qt.backend.daemon_call")
    @patch("anion_ui_qt.backend.ContextWatcher")
    def test_tab_aware_polling_and_health(self, mock_cw, mock_dc):
        """Component 2 & 5: Verify tab-aware polling and service health tracking."""
        backend = AnionBackend("/tmp/fake.sock")
        
        # Stop initial auto-start for testing predictability
        backend._stop_all_tab_timers()
        
        # Test setting tab 3 (Context)
        backend.setActiveTab(3)
        self.assertFalse(backend._activity_timer.isActive())
        self.assertFalse(backend._goals_timer.isActive())
        self.assertTrue(backend._context_snap_timer.isActive())
        
        # Test setting tab 4 (Workspace)
        backend.setActiveTab(4)
        self.assertFalse(backend._context_snap_timer.isActive())
        self.assertTrue(backend._workspace_timer.isActive())
        
        # Test service health tracking
        self.assertFalse(backend._service_health["daemon"])
        
        # Simulate a reconnection event when previously disconnected
        backend._was_disconnected = True
        
        # Since timer was manually stopped, let's stop it again just to be safe
        backend._stop_all_tab_timers()
        
        # Signal that daemon is healthy again -> Should auto-restore the active tab's timer
        backend._update_service_health("daemon", True)
        self.assertTrue(backend._service_health["daemon"])
        self.assertFalse(backend._was_disconnected)
        self.assertTrue(backend._workspace_timer.isActive()) # Since active tab is 4

    @patch("anion_ui_qt.backend.ContextWatcher")
    def test_ui_event_logging_format(self, mock_cw):
        """Component 7: Verify UI events are formatted correctly when logged."""
        backend = AnionBackend("/tmp/fake.sock")
        backend._call = MagicMock()
        
        # Log an event
        backend._log_ui_event("ui.test_event", {"some": "data"})
        
        # Verify exact RPC structure expected by EventLogger
        backend._call.assert_called_with("events_log", {
            "source": "ui",
            "event": "ui.test_event",
            "metadata": {"some": "data"}
        }, timeout=2.0)


if __name__ == '__main__':
    unittest.main(verbosity=2)
