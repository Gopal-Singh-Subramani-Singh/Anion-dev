#!/usr/view/env python3
"""
Anion Phase 9.1: Assistant Test Suite
Tests for:
- End-to-End Command Validation
- Step-Level Execution Feedback
- Explainability UX correctness
- Failure and rollback behavior verification
"""

import datetime as dt
import json
import os
import sqlite3
import sys
import tempfile
import time
import unittest
from unittest.mock import MagicMock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from system.anion_exec import ExecutionEngine, ConfidenceRouter
from system.anion_ct import EventLogger

class TestPhase9Assistant(unittest.TestCase):

    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="anion_test_p9_1_")
        self.db_path = os.path.join(self.tmpdir, "test_anion.db")
        self.logger = EventLogger(db_path=self.db_path)
        self.executor = ExecutionEngine(bus=None)
        self.executor.event_logger = self.logger

    def test_step_level_execution_feedback(self):
        """Verify that progress_callback is invoked accurately on step state changes."""
        plan = {
            "id": "plan_test_1",
            "steps": [
                {"tool": "fs.create_dir", "args": {"path": os.path.join(self.tmpdir, "test_dir_1")}},
                {"tool": "fs.create_dir", "args": {"path": os.path.join(self.tmpdir, "test_dir_2")}}
            ]
        }
        
        progress_calls = []
        def progress_callback(status, steps):
            # Capture a snapshot of the steps status
            progress_calls.append([(s.get("tool"), s.get("status")) for s in steps])
            
        def completion_callback(status, steps):
            pass

        self.executor.execute_plan(plan, callback=completion_callback, progress_callback=progress_callback)
        
        # Wait for completion
        time.sleep(0.5)
        
        self.assertTrue(len(progress_calls) >= 4, "Should have multiple progress callback invocations.")
        
        # Verify that we transitioned through 'executing' states
        executing_seen = False
        for call_state in progress_calls:
            for tool, status in call_state:
                if status == "executing":
                    executing_seen = True
        self.assertTrue(executing_seen, "Step level 'executing' status was never emitted via progress callback")

    def test_explainability_store(self):
        """Verify Explainability layer correctly generates and handles missing data."""
        self.executor.explainability.record(
            action_id="act_test_explain",
            intent_source="user asked to open terminal",
            reasoning="opening terminal because user asked",
            confidence=0.9
        )
        
        res = self.executor.explain_action("act_test_explain")
        self.assertEqual(res.get("action_id"), "act_test_explain")
        self.assertEqual(res.get("confidence_score"), 0.9)
        self.assertFalse(res.get("incomplete"))
        
        # Missing action
        res_missing = self.executor.explain_action("act_missing")
        self.assertTrue(res_missing.get("incomplete"))
        self.assertEqual(res_missing.get("error"), "not_found")

    def test_rollback_correctness(self):
        """Verify rollback restores state properly."""
        test_dir = os.path.join(self.tmpdir, "rollback_dir")
        
        plan = {
            "id": "plan_test_rollback",
            "steps": [
                {"tool": "fs.create_dir", "action_id": "act_rb_1", "args": {"path": test_dir}},
            ]
        }
        
        self.executor.execute_plan(plan)
        time.sleep(0.2)
        
        self.assertTrue(os.path.isdir(test_dir), "Directory should have been created")
        
        res = self.executor.rollback_action("act_rb_1")
        self.assertTrue(res.get("ok"), "Rollback should succeed")
        
        self.assertFalse(os.path.isdir(test_dir), "Directory should have been rolled back (removed)")
        
        # Idempotency
        res2 = self.executor.rollback_action("act_rb_1")
        self.assertTrue(res2.get("ok"))
        self.assertEqual(res2.get("result"), "already_rolled_back")

if __name__ == "__main__":
    unittest.main()
