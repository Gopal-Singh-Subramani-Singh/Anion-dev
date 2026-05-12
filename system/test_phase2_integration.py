#!/usr/bin/env python3
"""
i am gopal, naam toh suna hoga
Phase 2.2 Integration Tests — D-Bus Service, Routing, Process Tagging
"""

import os
import sys
import json
import time
import shutil
import tempfile
import threading
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from anion_exec import ExecutionEngine
from anion_intent import AnionIntentService

class MockBus:
    """Mock D-Bus for testing intent service."""
    def get(self, service_name, *args):
        mock = MagicMock()
        mock.Search.return_value = "[]"
        mock.GetRecentContexts.return_value = "[]"
        mock.StartScan.return_value = "{}"
        mock.GetDuplicates.return_value = "{}"
        mock.GetActiveWorkspace.return_value = "{}"
        mock.GetWorkspaceHistory.return_value = "[]"
        mock.GetRelevantFacts.return_value = "[]"
        return mock

class IntentServiceIntegrationTest(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp()
        self.db_path = os.path.join(self.tmpdir, "anion_intents.db")
        os.environ["ANION_MODEL"] = "test-model"
        
        # Patch db path to point to temp file
        import anion_intent
        self.original_db_path = anion_intent.DB_PATH
        anion_intent.DB_PATH = self.db_path

        self.bus = MockBus()
        self.service = AnionIntentService(self.bus)
        
        # Capture events
        self.captured_events = []
        mock_logger = MagicMock()
        def log_event(source, event, meta):
            self.captured_events.append({"event": event, "meta": meta})
        mock_logger.log_event = log_event
        self.service.event_logger = mock_logger
        self.service.executor.event_logger = mock_logger
        self.service.executor.explainability.event_logger = mock_logger
        self.service.executor.rollback_manager.event_logger = mock_logger
        self.service.executor.process_tagger.event_logger = mock_logger

    def tearDown(self):
        self.service.conn.close()
        import anion_intent
        anion_intent.DB_PATH = self.original_db_path
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    @patch("anion_intent.AnionIntentService._query_ollama")
    def test_create_plan_auto_route(self, mock_ollama):
        """High confidence plans should be automatically approved."""
        mock_ollama.return_value = {
            "intent": "Search for files",
            "intent_class": "search",
            "steps": [{"tool": "search.query", "args": {"query": "test"}}]
        }

        # CreatePlan should compute confidence > 0.8 (search.query is 0.95)
        res_json = self.service.CreatePlan("search for test")
        res = json.loads(res_json)

        self.assertEqual(res["status"], "APPROVED")
        self.assertTrue(res["approved"])

        # Check emitted events
        routed_events = [e for e in self.captured_events if e["event"] == "intent.plan_routed"]
        self.assertEqual(len(routed_events), 1)
        self.assertEqual(routed_events[0]["meta"]["routing_mode"], "auto")
        self.assertGreater(routed_events[0]["meta"]["confidence"], 0.8)

    @patch("anion_intent.AnionIntentService._query_ollama")
    def test_create_plan_suggest_route(self, mock_ollama):
        """Dangerous commands should route to suggest."""
        mock_ollama.return_value = {
            "intent": "Delete root",
            "intent_class": "system",
            "steps": [{"tool": "system.run_safe_command", "args": {"command": "rm -rf /"}}]
        }

        res_json = self.service.CreatePlan("delete everything")
        res = json.loads(res_json)

        self.assertEqual(res["status"], "CREATED")
        self.assertFalse(res["approved"])

        routed_events = [e for e in self.captured_events if e["event"] == "intent.plan_routed"]
        self.assertEqual(len(routed_events), 1)
        self.assertEqual(routed_events[0]["meta"]["routing_mode"], "suggest")

    def test_execute_plan_events(self):
        """Execution should emit structured intent event."""
        # Manually inject an approved plan
        plan_id = "test-exec-1"
        steps = [{"tool": "system.sleep", "args": {"seconds": 0}}]
        self.service.conn.execute("INSERT INTO plans (id, query, intent, intent_class, steps_json, status, approved) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (plan_id, "test", "test", "test", json.dumps(steps), "APPROVED", True))
        self.service.conn.commit()

        # Disable mock GLib wait and instead do inline wait or rely on thread completing.
        # But wait, GLib.idle_add needs a loop. Since we aren't running loop, GLib signals won't fire but logic proceeds.
        # `execute_plan` runs in a background thread.
        res = self.service.ExecutePlan(plan_id)
        self.assertTrue(res)

        # Wait for thread to finish
        time.sleep(0.5)

        # Check intent events
        started_events = [e for e in self.captured_events if e["event"] == "intent.execution_started"]
        self.assertEqual(len(started_events), 1)
        
        finished_events = [e for e in self.captured_events if e["event"] == "intent.execution_finished"]
        self.assertEqual(len(finished_events), 1)
        self.assertEqual(finished_events[0]["meta"]["plan_id"], plan_id)
        self.assertEqual(finished_events[0]["meta"]["status"], "COMPLETED")
        self.assertIn("latency_ms", finished_events[0]["meta"])

    def test_explain_action(self):
        """ExplainAction DBus method should return correct data."""
        action_id = "act-explain-1"
        self.service.executor.explainability.record(action_id=action_id, reasoning="Because test")

        res_json = self.service.ExplainAction(action_id)
        res = json.loads(res_json)

        self.assertFalse(res.get("incomplete", False))
        self.assertIn("Because test", res["reasoning_summary"])

    def test_rollback_action(self):
        """RollbackAction DBus method should revert action."""
        action_id = "act-rollback-1"
        test_dir = os.path.join(self.tmpdir, "rb_test")
        
        self.service.executor.rollback_manager.capture_pre_state(action_id, "fs.create_dir", {"path": test_dir})
        os.makedirs(test_dir, exist_ok=True)
        
        res_json = self.service.RollbackAction(action_id)
        res = json.loads(res_json)

        self.assertTrue(res["ok"])
        self.assertFalse(os.path.exists(test_dir))

    def test_get_process_context(self):
        """GetProcessContext DBus method should return mapped PID."""
        plan_id = "test-plan"
        action_id = "test-action"
        
        # Tag a dummy PID
        self.service.executor.process_tagger.tag(999999, plan_id, action_id)

        res_json = self.service.GetProcessContext(999999)
        res = json.loads(res_json)

        self.assertTrue(res["found"])
        self.assertEqual(res["intent_id"], plan_id)

    def test_invalid_action_id_handled_safely(self):
        """Invalid Action ID in API calls should return handled errors."""
        explain_res = json.loads(self.service.ExplainAction("unknown"))
        self.assertTrue(explain_res["incomplete"])
        
        rollback_res = json.loads(self.service.RollbackAction("unknown"))
        self.assertFalse(rollback_res["ok"])
        
        process_res = json.loads(self.service.GetProcessContext(-1))
        self.assertFalse(process_res["found"])


if __name__ == "__main__":
    unittest.main()
