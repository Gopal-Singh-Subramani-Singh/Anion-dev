#!/usr/8bin/env python3
"""
Phase 12.1 Real Conversational Validation Script
"""
import os
import sys
import unittest
from unittest.mock import MagicMock
import json

sys.path.insert(0, os.path.abspath(os.path.dirname(__file__)))

from PySide6.QtCore import QCoreApplication

from anion_assistant import QUERY_COMMAND, QUERY_HYBRID, QUERY_QUERY, classify_message
from anion_ui_qt.backend import AnionBackend, AssistantChatModel, AssistantChatRow

app = QCoreApplication.instance()
if app is None:
    app = QCoreApplication(sys.argv)

class _FakeBridge:
    def __init__(self):
        self.executed = False
        self.approved = False
        self.reverted = False

    def create_plan(self, _query):
        return {
            "id": "plan-123",
            "intent": "Open browser",
            "steps": [{"tool": "system.run_safe_command", "args": {"command": "xdg-open https://example.com"}}],
            "confidence": 0.88,
        }

    def approve_plan(self, _plan_id):
        self.approved = True
        return True

    def execute_plan(self, _plan_id):
        self.executed = True
        return True
        
    def rollback_plan_step(self, _plan_id, _step_id):
        self.reverted = True
        return True

    def get_active_workspace(self):
        return {"name": "anion"}


class TestPhase12_1_Validation(unittest.TestCase):

    def setUp(self):
        self.backend = AnionBackend("/tmp/fake.sock")
        self.backend._start_worker = lambda fn, done, err: done(fn())
        self.logged_events = []
        self.backend._log_ui_event = lambda event, data: self.logged_events.append((event, data))
        self.bridge = _FakeBridge()
        self.backend._dbus_bridge = self.bridge
        self.backend._assistant_collect_context = MagicMock(return_value={
            "events": [{"event": "Opened file anion_fs.py", "timestamp": "2026-04-20T10:00:00Z"}],
            "memory": [{"key": "favorite editor", "value": "vscode"}],
            "files": [{"path": "/tmp/a.py", "score": 0.91}],
            "behavior": [],
            "workspace": "anion"
        })
        self.backend._assistant_llm_explain = MagicMock(return_value="This is an explanation.")

    def test_command_flow(self):
        self.backend.sendAssistantMessage("open browser")
        
        # Check classification
        self.assertEqual(classify_message("open browser"), QUERY_COMMAND)
        
        # Check observability events
        events = [e[0] for e in self.logged_events]
        self.assertIn("assistant.command_validated", events)
        
        # Check plan generation (no automatic execution)
        self.assertEqual(self.backend.assistantPendingPlanId, "plan-123")
        self.assertFalse(self.bridge.executed)
        
        # Check execute and approval
        self.backend.approveAssistantPendingPlan()
        self.assertTrue(self.bridge.approved)
        
        self.backend.executeAssistantPendingPlan()
        self.assertTrue(self.bridge.executed)
        
    def test_query_flow(self):
        self.backend.sendAssistantMessage("what am I doing?")
        
        # Check classification
        self.assertEqual(classify_message("what am I doing?"), QUERY_QUERY)
        
        # Check observability
        events = [e[0] for e in self.logged_events]
        self.assertIn("assistant.query_validated", events)
        
        # Check UI model has grounded text
        model = self.backend.assistantChatModel
        found = False
        for i in range(model.rowCount()):
            idx = model.index(i, 0)
            sender = model.data(idx, AssistantChatModel.SenderRole)
            text = model.data(idx, AssistantChatModel.TextRole) or ""
            if sender == "assistant" and "explanation" in text:
                found = True
        self.assertTrue(found)

    def test_hybrid_flow(self):
        self.backend.sendAssistantMessage("what files belong to this project and open the main one")
        
        # Check classification
        self.assertEqual(classify_message("what files belong to this project and open the main one"), QUERY_HYBRID)
        
        # Check events
        events = [e[0] for e in self.logged_events]
        self.assertIn("assistant.command_validated", events)
        self.assertIn("assistant.query_validated", events)
        
        # Check plan + explanation
        self.assertEqual(self.backend.assistantPendingPlanId, "plan-123")
        self.assertFalse(self.bridge.executed)

if __name__ == "__main__":
    unittest.main(verbosity=2)
