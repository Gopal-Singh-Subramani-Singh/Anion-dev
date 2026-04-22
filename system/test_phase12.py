#!/usr/bin/env python3
"""
Anion Phase 12: Conversational Assistant Layer tests.
"""

import os
import sys
import unittest
from unittest.mock import MagicMock

sys.path.insert(0, os.path.abspath(os.path.dirname(__file__)))

from PySide6.QtCore import QCoreApplication

from anion_assistant import (
    QUERY_COMMAND,
    QUERY_HYBRID,
    QUERY_QUERY,
    AssistantSessionMemory,
    build_assistant_suggestions,
    build_grounded_response,
    classify_message,
)
from anion_ui_qt.backend import AnionBackend, AssistantChatModel, AssistantChatRow


app = QCoreApplication.instance()
if app is None:
    app = QCoreApplication(sys.argv)


class _FakeBridge:
    def __init__(self):
        self.executed = False
        self.approved = False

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

    def get_active_workspace(self):
        return {"name": "anion"}


class TestPhase12Classification(unittest.TestCase):

    def test_classify_query(self):
        self.assertEqual(classify_message("what changed today?"), QUERY_QUERY)

    def test_classify_command(self):
        self.assertEqual(classify_message("open browser"), QUERY_COMMAND)

    def test_classify_hybrid(self):
        self.assertEqual(classify_message("what changed today and open browser"), QUERY_HYBRID)


class TestPhase12Grounding(unittest.TestCase):

    def test_grounded_response_related_files(self):
        session = AssistantSessionMemory()
        ctx = {
            "events": [],
            "memory": [],
            "files": [{"path": "/tmp/a.py", "score": 0.91}],
            "behavior": [],
            "workspace": "anion",
        }
        out = build_grounded_response("show related files", ctx, session)
        self.assertIn("Related files", out)
        self.assertIn("/tmp/a.py", out)

    def test_grounded_response_no_context(self):
        session = AssistantSessionMemory()
        out = build_grounded_response("what am i doing?", {}, session)
        self.assertEqual(out, "I don't have enough context.")

    def test_suggestion_includes_reason_confidence(self):
        sugg = build_assistant_suggestions(
            QUERY_HYBRID,
            {"files": [{"path": "x.py", "score": 0.7}]},
            has_plan=True,
        )
        self.assertGreaterEqual(len(sugg), 2)
        self.assertTrue(all(s.reason for s in sugg))
        self.assertTrue(all(0.0 <= s.confidence <= 1.0 for s in sugg))


class TestPhase12BackendRouting(unittest.TestCase):

    def _sync_backend(self):
        backend = AnionBackend("/tmp/fake.sock")
        backend._start_worker = lambda fn, done, err: done(fn())
        backend._log_ui_event = MagicMock()
        return backend

    def test_command_routes_to_plan_not_execute(self):
        backend = self._sync_backend()
        fake = _FakeBridge()
        backend._dbus_bridge = fake
        backend._assistant_collect_context = MagicMock(return_value={
            "events": [], "memory": [], "files": [], "behavior": [], "workspace": "anion"
        })
        backend._assistant_llm_explain = MagicMock(return_value="")

        backend.sendAssistantMessage("open browser")

        self.assertEqual(backend.assistantPendingPlanId, "plan-123")
        self.assertFalse(fake.executed, "Plan must not execute automatically from chat request")

    def test_query_fallback_when_llm_unavailable(self):
        backend = self._sync_backend()
        backend._dbus_bridge = _FakeBridge()
        backend._assistant_collect_context = MagicMock(return_value={
            "events": [{"event": "intent.plan_created", "timestamp": "2026-04-20T10:00:00Z"}],
            "memory": [],
            "files": [],
            "behavior": [],
            "workspace": "anion",
        })
        backend._assistant_llm_explain = MagicMock(return_value="")

        backend.sendAssistantMessage("what am I doing?")

        # Last assistant message should still be grounded, not empty.
        model = backend.assistantChatModel
        found = False
        for i in range(model.rowCount()):
            idx = model.index(i, 0)
            sender = model.data(idx, AssistantChatModel.SenderRole)
            text = model.data(idx, AssistantChatModel.TextRole) or ""
            if sender == "assistant" and "Current context" in text:
                found = True
                break
        self.assertTrue(found)


class TestPhase12UIStability(unittest.TestCase):

    def test_chat_model_stable_under_rapid_input(self):
        model = AssistantChatModel()
        for i in range(500):
            model.append(AssistantChatRow(sender="user", kind="user", text=f"msg-{i}", ts="t"))
        self.assertLessEqual(model.rowCount(), 200)


if __name__ == "__main__":
    unittest.main(verbosity=2)
