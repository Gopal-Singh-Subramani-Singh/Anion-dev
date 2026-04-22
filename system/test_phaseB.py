#!/usr/bin/env python3
"""
test_phaseB.py — Phase B: Real System + Live Awareness Test Suite

Tests for:
1. SQLite WAL mode - verification of pragmas
2. Awareness Engine - window tracking, idle, resources, time-of-day
3. Prompt Builder - enrichment with awareness signals
4. Nudge Engine - Phase B triggers (CPU spike, idle recovery, rapid switching)
5. Suggestion Engine - Phase B generators (active file, time-of-day)
6. Daemon Integration - awareness RPCs
"""

import json
import os
import sys
import time
import unittest
import sqlite3
import tempfile
from unittest.mock import MagicMock, patch

# Ensure system dir is in path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from anion_awareness import AwarenessEngine, WindowState
from assistant.prompt_builder import build_enriched_prompt
from assistant.nudges import NudgeEngine
from assistant.suggestions import SuggestionEngine

class TestWALMode(unittest.TestCase):
    def test_wal_enabled(self):
        from anion_ct import EventLogger
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = os.path.join(tmpdir, "test.db")
            logger = EventLogger(db_path=db_path)
            
            # Check journal mode
            with logger._lock:
                cur = logger._conn.cursor()
                cur.execute("PRAGMA journal_mode;")
                mode = cur.fetchone()[0]
                self.assertEqual(mode.lower(), "wal")
                
                cur.execute("PRAGMA synchronous;")
                sync = cur.fetchone()[0]
                # NORMAL is 1
                self.assertEqual(sync, 1)

class TestAwarenessEngine(unittest.TestCase):
    def setUp(self):
        self.mock_logger = MagicMock()
        self.engine = AwarenessEngine(event_logger=self.mock_logger)

    def test_time_of_day_classification(self):
        from anion_awareness import _time_of_day
        self.assertEqual(_time_of_day(8), "morning")
        self.assertEqual(_time_of_day(14), "afternoon")
        self.assertEqual(_time_of_day(19), "evening")
        self.assertEqual(_time_of_day(2), "night")

    def test_snapshot_structure(self):
        snap = self.engine.get_snapshot()
        self.assertTrue(has_member(snap, "active_window"))
        self.assertTrue(has_member(snap, "cpu_percent"))
        self.assertTrue(has_member(snap, "session_minutes"))

    def test_window_tracking_logic(self):
        # Manually trigger the logic that would be in the loop
        with self.engine._lock:
            self.engine._current_window = WindowState(app="OldApp", title="OldTitle")
        
        # Mock xdotool return
        with patch('anion_awareness._get_active_window_xdotool') as mock_x:
            mock_x.return_value = {"app": "NewApp", "title": "NewTitle"}
            
            # Simulate one tick of the loop logic
            info = mock_x.return_value
            with self.engine._lock:
                old = self.engine._current_window
                if info["app"] != old.app or info["title"] != old.title:
                    self.engine._current_window = WindowState(app=info["app"], title=info["title"])
                    self.engine._emit_event("window_focus", {"app": info["app"], "title": info["title"]})
            
            self.assertEqual(self.engine._current_window.app, "NewApp")
            self.mock_logger.log_event.assert_called()

def has_member(obj, name):
    return hasattr(obj, name) or (isinstance(obj, dict) and name in obj)

class TestPromptBuilderAwareness(unittest.TestCase):
    def test_awareness_signals_in_prompt(self):
        context = {
            "active_window": "Code",
            "active_window_title": "main.py",
            "session_duration_minutes": 45,
            "idle_state": False,
            "cpu_percent": 12.5,
            "ram_percent": 40.0,
            "time_of_day": "afternoon"
        }
        result = build_enriched_prompt("Hello", context, {})
        prompt = result["user_prompt"]
        
        self.assertIn("Focused: Code (main.py)", prompt)
        self.assertIn("Session: 45 min", prompt)
        self.assertIn("Idle: no", prompt)
        self.assertIn("CPU 12.5%", prompt)
        self.assertIn("Time: afternoon", prompt)

class TestNudgeEnginePhaseB(unittest.TestCase):
    def setUp(self):
        self.engine = NudgeEngine()
        self.engine._last_user_input_time = 0 # Ensure not suppressed

    def test_cpu_spike_nudge(self):
        context = {"cpu_percent": 95.0, "active_window": "Compiler"}
        nudge = self.engine.evaluate(context)
        self.assertIsNotNone(nudge)
        self.assertEqual(nudge.nudge_type, "cpu_spike")
        self.assertIn("95%", nudge.text)

    def test_rapid_switching_nudge(self):
        context = {"window_switch_count": 10}
        nudge = self.engine.evaluate(context)
        self.assertIsNotNone(nudge)
        self.assertEqual(nudge.nudge_type, "rapid_switching")

    def test_idle_recovery_nudge(self):
        # Simulate transition: was idle, now not idle
        self.engine._was_idle = True
        self.engine._idle_start_time = time.time() - 900 # 15 mins ago
        
        context = {
            "idle_state": False,
            "idle_seconds": 0,
            "most_returned_file": "project.py"
        }
        nudge = self.engine.evaluate(context)
        self.assertIsNotNone(nudge)
        self.assertEqual(nudge.nudge_type, "idle_recovery")
        self.assertIn("15 minutes", nudge.text)
        self.assertIn("project.py", nudge.text)

class TestSuggestionEnginePhaseB(unittest.TestCase):
    def setUp(self):
        self.engine = SuggestionEngine()

    def test_active_file_suggestion(self):
        context = {
            "active_window_title": "utils.py - Visual Studio Code",
            "session_duration_minutes": 65
        }
        chip = self.engine.generate(context, {})
        self.assertIsNotNone(chip)
        self.assertIn("Summarize utils.py", chip.label)

    def test_night_time_suggestion(self):
        context = {
            "time_of_day": "night",
            "session_duration_minutes": 150
        }
        chip = self.engine.generate(context, {})
        self.assertIsNotNone(chip)
        self.assertIn("Save & wind down", chip.label)

class TestDaemonAwarenessRPC(unittest.TestCase):
    def test_awareness_snapshot_rpc(self):
        from aniond import handle_request
        mock_logger = MagicMock()
        mock_awareness = MagicMock()
        
        # Mock the global engine in aniond
        import aniond
        aniond._awareness_engine = mock_awareness
        
        mock_snap = MagicMock()
        mock_snap.active_window = "Terminal"
        mock_snap.cpu_percent = 5.0
        mock_snap.session_minutes = 10.0
        mock_snap.idle_seconds = 0
        mock_snap.idle_state = False
        mock_snap.ram_percent = 20.0
        mock_snap.time_of_day = "morning"
        mock_snap.hour = 9
        mock_snap.recent_files = []
        mock_snap.window_switch_count = 0
        mock_snap.timestamp = "2026-04-22T10:00:00Z"
        
        mock_awareness.get_snapshot.return_value = mock_snap
        
        req = {"op": "awareness_snapshot", "payload": {}}
        resp = handle_request(req, mock_logger)
        
        self.assertTrue(resp["ok"])
        self.assertEqual(resp["data"]["active_window"], "Terminal")

if __name__ == "__main__":
    unittest.main()
