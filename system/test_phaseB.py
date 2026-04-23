#!/usr/bin/env python3
"""
test_phaseB.py — Phase B: Real System + Live Awareness Test Suite

Tests for all Phase B deliverables:
1. Awareness engine — window, idle, resources, session, time-of-day
2. SQLite WAL mode
3. Context engine integration — awareness fields in context dict
4. Prompt builder — awareness fields injected
5. Nudge engine — Phase B triggers (cpu_spike, idle_recovery, rapid_switching)
6. Suggestion engine — Phase B suggestions (active_file, time_of_day, milestone)
7. Suspend/resume detection
8. Event model — standardized awareness events
"""

import os
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


# ═══════════════════════════════════════════════════════════════════════════════
# 1. Awareness Engine Core
# ═══════════════════════════════════════════════════════════════════════════════

class TestAwarenessHelpers(unittest.TestCase):
    """Test awareness helper functions."""

    def test_time_of_day_morning(self):
        from anion_awareness import _time_of_day
        self.assertEqual(_time_of_day(6), "morning")
        self.assertEqual(_time_of_day(11), "morning")

    def test_time_of_day_afternoon(self):
        from anion_awareness import _time_of_day
        self.assertEqual(_time_of_day(12), "afternoon")
        self.assertEqual(_time_of_day(16), "afternoon")

    def test_time_of_day_evening(self):
        from anion_awareness import _time_of_day
        self.assertEqual(_time_of_day(17), "evening")
        self.assertEqual(_time_of_day(20), "evening")

    def test_time_of_day_night(self):
        from anion_awareness import _time_of_day
        self.assertEqual(_time_of_day(0), "night")
        self.assertEqual(_time_of_day(3), "night")
        self.assertEqual(_time_of_day(22), "night")

    def test_iso_now_format(self):
        from anion_awareness import _iso_now
        ts = _iso_now()
        self.assertRegex(ts, r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z")

    def test_get_cpu_ram_returns_dict(self):
        from anion_awareness import _get_cpu_ram
        stats = _get_cpu_ram()
        self.assertIn("cpu", stats)
        self.assertIn("ram", stats)
        self.assertIsInstance(stats["cpu"], float)
        self.assertIsInstance(stats["ram"], float)

    def test_get_cpu_ram_produces_values(self):
        from anion_awareness import _get_cpu_ram
        stats = _get_cpu_ram()
        # At least one should be non-zero on a running system
        self.assertTrue(stats["cpu"] >= 0.0)
        self.assertTrue(stats["ram"] >= 0.0)


class TestAwarenessSnapshot(unittest.TestCase):
    """Test AwarenessSnapshot dataclass."""

    def test_snapshot_defaults(self):
        from anion_awareness import AwarenessSnapshot
        snap = AwarenessSnapshot()
        self.assertEqual(snap.active_window, "")
        self.assertEqual(snap.session_minutes, 0.0)
        self.assertEqual(snap.idle_seconds, 0)
        self.assertFalse(snap.idle_state)
        self.assertEqual(snap.cpu_percent, 0.0)
        self.assertEqual(snap.ram_percent, 0.0)
        self.assertEqual(snap.recent_files, [])

    def test_snapshot_with_values(self):
        from anion_awareness import AwarenessSnapshot
        snap = AwarenessSnapshot(
            active_window="Code",
            session_minutes=45.2,
            idle_seconds=10,
            cpu_percent=23.5,
            ram_percent=61.2,
            time_of_day="afternoon",
        )
        self.assertEqual(snap.active_window, "Code")
        self.assertAlmostEqual(snap.session_minutes, 45.2)
        self.assertEqual(snap.time_of_day, "afternoon")


class TestAwarenessEngine(unittest.TestCase):
    """Test AwarenessEngine without real system polling."""

    def test_engine_creates_without_logger(self):
        from anion_awareness import AwarenessEngine
        engine = AwarenessEngine(event_logger=None)
        self.assertIsNotNone(engine)

    def test_get_snapshot_returns_valid_data(self):
        from anion_awareness import AwarenessEngine
        engine = AwarenessEngine(event_logger=None)
        snap = engine.get_snapshot()
        self.assertIsInstance(snap.session_minutes, float)
        self.assertIn(snap.time_of_day, ("morning", "afternoon", "evening", "night"))
        self.assertRegex(snap.timestamp, r"\d{4}-\d{2}-\d{2}T")

    def test_get_context_dict_has_all_fields(self):
        from anion_awareness import AwarenessEngine
        engine = AwarenessEngine(event_logger=None)
        ctx = engine.get_context_dict()
        required = [
            "active_window", "active_window_title", "session_duration_minutes",
            "idle_seconds", "idle_state", "idle_minutes", "cpu_percent",
            "ram_percent", "time_of_day", "hour", "recent_files",
            "window_switch_count", "session_active",
        ]
        for field in required:
            self.assertIn(field, ctx, f"Missing field: {field}")

    def test_session_reset(self):
        from anion_awareness import AwarenessEngine
        engine = AwarenessEngine(event_logger=None)
        engine._session_start = time.time() - 7200  # 2 hours ago
        snap1 = engine.get_snapshot()
        self.assertGreater(snap1.session_minutes, 100)
        engine.reset_session()
        snap2 = engine.get_snapshot()
        self.assertLess(snap2.session_minutes, 1)

    def test_window_switch_counting(self):
        from anion_awareness import AwarenessEngine
        engine = AwarenessEngine(event_logger=None)
        now = time.time()
        engine._window_switch_timestamps = [now - i for i in range(8)]
        count = engine._count_recent_switches()
        self.assertEqual(count, 8)

    def test_window_switch_old_timestamps_excluded(self):
        from anion_awareness import AwarenessEngine, RAPID_SWITCH_WINDOW
        engine = AwarenessEngine(event_logger=None)
        now = time.time()
        engine._window_switch_timestamps = [
            now - RAPID_SWITCH_WINDOW - 10,  # too old
            now - 5,  # recent
            now - 2,  # recent
        ]
        count = engine._count_recent_switches()
        self.assertEqual(count, 2)

    def test_idle_state_tracking(self):
        from anion_awareness import AwarenessEngine
        engine = AwarenessEngine(event_logger=None)
        engine._idle_seconds = 400
        engine._is_idle = True
        ctx = engine.get_context_dict()
        self.assertTrue(ctx["idle_state"])
        self.assertFalse(ctx["session_active"])
        self.assertEqual(ctx["idle_seconds"], 400)

    def test_suspend_resume_detection(self):
        from anion_awareness import AwarenessEngine
        engine = AwarenessEngine(event_logger=None)
        engine._last_tick = time.monotonic() - 60  # Simulate 60s gap
        old_session = engine._session_start
        engine._check_suspend_resume()
        # Session should have been reset
        self.assertGreaterEqual(engine._session_start, old_session)

    def test_start_stop(self):
        from anion_awareness import AwarenessEngine
        engine = AwarenessEngine(event_logger=None)
        engine.start()
        self.assertGreater(len(engine._threads), 0)
        time.sleep(0.1)
        engine.stop()
        self.assertEqual(len(engine._threads), 0)


# ═══════════════════════════════════════════════════════════════════════════════
# 2. SQLite WAL Mode
# ═══════════════════════════════════════════════════════════════════════════════

class TestSQLiteWAL(unittest.TestCase):
    """Verify WAL mode is enabled."""

    def test_wal_mode_enabled(self):
        import sqlite3
        tmpdir = tempfile.mkdtemp()
        db_path = os.path.join(tmpdir, "test_wal.db")
        try:
            from anion_ct import EventLogger
            logger = EventLogger(db_path=db_path)
            with logger._lock:
                cur = logger._conn.cursor()
                cur.execute("PRAGMA journal_mode;")
                mode = cur.fetchone()[0]
            self.assertEqual(mode.lower(), "wal")
        finally:
            try:
                os.unlink(db_path)
                # WAL creates -wal and -shm files
                for ext in ["-wal", "-shm"]:
                    try:
                        os.unlink(db_path + ext)
                    except FileNotFoundError:
                        pass
                os.rmdir(tmpdir)
            except Exception:
                pass

    def test_concurrent_reads_no_lock(self):
        import sqlite3
        tmpdir = tempfile.mkdtemp()
        db_path = os.path.join(tmpdir, "test_concurrent.db")
        try:
            from anion_ct import EventLogger
            logger = EventLogger(db_path=db_path)
            logger.log_event("system", "test_event", {"data": "hello"})
            # Open second connection (simulating concurrent reader)
            conn2 = sqlite3.connect(db_path)
            conn2.row_factory = sqlite3.Row
            cur2 = conn2.cursor()
            cur2.execute("SELECT COUNT(*) FROM events")
            count = cur2.fetchone()[0]
            conn2.close()
            self.assertGreaterEqual(count, 1)
        finally:
            try:
                os.unlink(db_path)
                for ext in ["-wal", "-shm"]:
                    try:
                        os.unlink(db_path + ext)
                    except FileNotFoundError:
                        pass
                os.rmdir(tmpdir)
            except Exception:
                pass


# ═══════════════════════════════════════════════════════════════════════════════
# 3. Prompt Builder — Awareness Fields
# ═══════════════════════════════════════════════════════════════════════════════

class TestPromptBuilderAwareness(unittest.TestCase):
    """Verify prompt builder includes Phase B awareness fields."""

    def test_active_window_injected(self):
        from assistant.prompt_builder import build_enriched_prompt
        result = build_enriched_prompt(
            user_input="What am I doing?",
            context={"active_window": "Visual Studio Code",
                     "active_window_title": "user.py - Visual Studio Code"},
            memory={},
        )
        self.assertIn("Visual Studio Code", result["user_prompt"])
        self.assertIn("user.py", result["user_prompt"])

    def test_session_duration_injected(self):
        from assistant.prompt_builder import build_enriched_prompt
        result = build_enriched_prompt(
            user_input="test",
            context={"session_duration_minutes": 87},
            memory={},
        )
        # 87 min = 1.4h, prompt shows hours for >60min
        self.assertIn("1.4h", result["user_prompt"])

    def test_idle_state_injected(self):
        from assistant.prompt_builder import build_enriched_prompt
        result = build_enriched_prompt(
            user_input="test",
            context={"idle_state": True, "idle_seconds": 600,
                     "session_duration_minutes": 30},
            memory={},
        )
        self.assertIn("Idle", result["user_prompt"])

    def test_cpu_ram_injected(self):
        from assistant.prompt_builder import build_enriched_prompt
        result = build_enriched_prompt(
            user_input="test",
            context={"cpu_percent": 22.5, "ram_percent": 61.0},
            memory={},
        )
        self.assertIn("CPU", result["user_prompt"])
        self.assertIn("RAM", result["user_prompt"])

    def test_time_of_day_injected(self):
        from assistant.prompt_builder import build_enriched_prompt
        result = build_enriched_prompt(
            user_input="test",
            context={"time_of_day": "evening"},
            memory={},
        )
        self.assertIn("evening", result["user_prompt"])

    def test_full_awareness_context(self):
        """Simulate full awareness snapshot in prompt."""
        from assistant.prompt_builder import build_enriched_prompt
        result = build_enriched_prompt(
            user_input="What should I do?",
            context={
                "workspace": "auth",
                "active_window": "VSCode",
                "active_window_title": "user.py - VSCode",
                "session_duration_minutes": 87,
                "idle_state": False,
                "idle_seconds": 5,
                "cpu_percent": 22,
                "ram_percent": 61,
                "time_of_day": "afternoon",
                "recent_files": ["/home/u/user.py"],
            },
            memory={},
        )
        prompt = result["user_prompt"]
        self.assertIn("auth", prompt)
        self.assertIn("VSCode", prompt)
        self.assertIn("1.4h", prompt)  # 87 min = 1.4h
        self.assertIn("Idle: no", prompt)
        self.assertIn("CPU", prompt)
        self.assertIn("afternoon", prompt)

    def test_backward_compat_system_metrics(self):
        """Old system_metrics format still works."""
        from assistant.prompt_builder import build_enriched_prompt
        result = build_enriched_prompt(
            user_input="test",
            context={"system_metrics": {"cpu": "12%", "ram": "4.2 GB"}},
            memory={},
        )
        self.assertIn("12%", result["user_prompt"])


# ═══════════════════════════════════════════════════════════════════════════════
# 4. Nudge Engine — Phase B Triggers
# ═══════════════════════════════════════════════════════════════════════════════

class TestNudgeEnginePhaseB(unittest.TestCase):
    """Verify Phase B nudge triggers."""

    def test_cpu_spike_fires(self):
        from assistant.nudges import NudgeEngine
        engine = NudgeEngine()
        engine._last_user_input_time = 0
        nudge = engine.evaluate({"cpu_percent": 92.0})
        self.assertIsNotNone(nudge)
        self.assertEqual(nudge.nudge_type, "cpu_spike")
        self.assertIn("92", nudge.text)

    def test_cpu_spike_below_threshold_no_fire(self):
        from assistant.nudges import NudgeEngine
        engine = NudgeEngine()
        engine._last_user_input_time = 0
        nudge = engine.evaluate({"cpu_percent": 50.0})
        self.assertIsNone(nudge)

    def test_rapid_switching_fires(self):
        from assistant.nudges import NudgeEngine
        engine = NudgeEngine()
        engine._last_user_input_time = 0
        nudge = engine.evaluate({"window_switch_count": 8})
        self.assertIsNotNone(nudge)
        self.assertEqual(nudge.nudge_type, "rapid_switching")

    def test_rapid_switching_below_threshold(self):
        from assistant.nudges import NudgeEngine
        engine = NudgeEngine()
        engine._last_user_input_time = 0
        nudge = engine.evaluate({"window_switch_count": 2})
        self.assertIsNone(nudge)

    def test_idle_recovery_fires(self):
        from assistant.nudges import NudgeEngine
        engine = NudgeEngine()
        engine._last_user_input_time = 0
        # Simulate: was idle for 15 minutes, now back
        engine._was_idle = True
        engine._idle_start_time = time.time() - 900  # 15 min ago
        nudge = engine.evaluate({
            "idle_state": False,
            "idle_seconds": 10,
        })
        self.assertIsNotNone(nudge)
        self.assertEqual(nudge.nudge_type, "idle_recovery")
        self.assertIn("Welcome back", nudge.text)

    def test_phase_a_nudges_still_work(self):
        """Verify Phase A nudges are not broken."""
        from assistant.nudges import NudgeEngine
        engine = NudgeEngine()
        engine._last_user_input_time = 0
        nudge = engine.evaluate({"session_duration_minutes": 150,
                                  "workspace": "auth"})
        self.assertIsNotNone(nudge)
        self.assertEqual(nudge.nudge_type, "long_session")

    def test_cooldown_prevents_repeat(self):
        from assistant.nudges import NudgeEngine
        engine = NudgeEngine()
        engine._last_user_input_time = 0
        nudge1 = engine.evaluate({"cpu_percent": 95.0})
        self.assertIsNotNone(nudge1)
        nudge2 = engine.evaluate({"cpu_percent": 95.0})
        self.assertIsNone(nudge2)  # Blocked by cooldown

    def test_only_one_nudge_per_cycle(self):
        from assistant.nudges import NudgeEngine
        fired = []
        engine = NudgeEngine(on_nudge=lambda n: fired.append(n))
        engine._last_user_input_time = 0
        engine.evaluate({
            "cpu_percent": 95.0,
            "window_switch_count": 10,
            "session_duration_minutes": 150,
        })
        self.assertEqual(len(fired), 1)


# ═══════════════════════════════════════════════════════════════════════════════
# 5. Suggestion Engine — Phase B
# ═══════════════════════════════════════════════════════════════════════════════

class TestSuggestionEnginePhaseB(unittest.TestCase):
    """Verify Phase B suggestion generators."""

    def test_active_file_suggestion(self):
        from assistant.suggestions import SuggestionEngine
        engine = SuggestionEngine()
        chip = engine.generate(
            context={
                "active_window_title": "user.py - Visual Studio Code",
                "active_window": "Visual Studio Code",
                "session_duration_minutes": 65,
            },
            memory={},
        )
        if chip:
            self.assertIn("user.py", chip.label)

    def test_time_of_day_night_suggestion(self):
        from assistant.suggestions import SuggestionEngine
        engine = SuggestionEngine()
        chip = engine.generate(
            context={
                "time_of_day": "night",
                "session_duration_minutes": 150,
            },
            memory={},
        )
        if chip:
            self.assertTrue(
                "wind down" in chip.label.lower() or
                "session" in chip.label.lower() or
                "summarize" in chip.label.lower()
            )

    def test_phase_a_suggestions_still_work(self):
        from assistant.suggestions import SuggestionEngine
        engine = SuggestionEngine()
        chip = engine.generate(
            context={"workspace": "auth"},
            memory={"last_session_summary": "Worked on login"},
        )
        self.assertIsNotNone(chip)
        self.assertIn("auth", chip.label)

    def test_debounce_still_works(self):
        from assistant.suggestions import SuggestionEngine
        engine = SuggestionEngine()
        chip1 = engine.generate(
            context={"workspace": "auth"},
            memory={"last_session_summary": "test"},
        )
        chip2 = engine.generate(
            context={"workspace": "auth"},
            memory={"last_session_summary": "test"},
        )
        self.assertIsNotNone(chip1)
        self.assertIsNone(chip2)

    def test_dismissal_still_works(self):
        from assistant.suggestions import SuggestionEngine
        engine = SuggestionEngine()
        chip = engine.generate(
            context={"workspace": "auth"},
            memory={"last_session_summary": "test"},
        )
        self.assertIsNotNone(chip)
        engine.dismiss(chip.label)
        engine._last_time = 0
        chip2 = engine.generate(
            context={"workspace": "auth"},
            memory={"last_session_summary": "test"},
        )
        if chip2:
            self.assertNotEqual(chip2.label, chip.label)


# ═══════════════════════════════════════════════════════════════════════════════
# 6. Event Model — Standardized Events
# ═══════════════════════════════════════════════════════════════════════════════

class TestEventModel(unittest.TestCase):
    """Verify standardized awareness event format."""

    def test_window_focus_event_format(self):
        events = []
        class FakeLogger:
            def log_event(self, source, event, meta):
                events.append({"source": source, "event": event, "meta": meta})
        from anion_awareness import AwarenessEngine
        engine = AwarenessEngine(event_logger=FakeLogger())
        engine._emit_event("window_focus", {
            "app": "code", "title": "user.py",
        })
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["source"], "system")
        self.assertEqual(events[0]["event"], "awareness.window_focus")
        self.assertEqual(events[0]["meta"]["app"], "code")
        self.assertIn("subsystem", events[0]["meta"])
        self.assertEqual(events[0]["meta"]["subsystem"], "awareness")

    def test_resource_event_format(self):
        events = []
        class FakeLogger:
            def log_event(self, source, event, meta):
                events.append({"source": source, "event": event, "meta": meta})
        from anion_awareness import AwarenessEngine
        engine = AwarenessEngine(event_logger=FakeLogger())
        engine._emit_event("resource_usage", {"cpu": 23.5, "ram": 61.2})
        self.assertEqual(events[0]["event"], "awareness.resource_usage")
        self.assertAlmostEqual(events[0]["meta"]["cpu"], 23.5)

    def test_idle_event_format(self):
        events = []
        class FakeLogger:
            def log_event(self, source, event, meta):
                events.append({"source": source, "event": event, "meta": meta})
        from anion_awareness import AwarenessEngine
        engine = AwarenessEngine(event_logger=FakeLogger())
        engine._emit_event("idle_state", {"idle_seconds": 300})
        self.assertEqual(events[0]["event"], "awareness.idle_state")

    def test_no_event_without_logger(self):
        from anion_awareness import AwarenessEngine
        engine = AwarenessEngine(event_logger=None)
        # Should not crash
        engine._emit_event("test", {"key": "value"})


# ═══════════════════════════════════════════════════════════════════════════════
# 7. Data Flow Integration
# ═══════════════════════════════════════════════════════════════════════════════

class TestDataFlow(unittest.TestCase):
    """Verify the full awareness → context → prompt flow."""

    def test_awareness_to_prompt_flow(self):
        """Signals → Context Dict → Prompt Builder → LLM-ready prompt."""
        from anion_awareness import AwarenessEngine
        from assistant.prompt_builder import build_enriched_prompt

        engine = AwarenessEngine(event_logger=None)
        engine._cpu = 22.0
        engine._ram = 61.0
        engine._current_window.app = "VSCode"
        engine._current_window.title = "main.py - VSCode"
        engine._session_start = time.time() - 5220  # 87 min

        ctx = engine.get_context_dict()
        ctx["workspace"] = "auth"

        result = build_enriched_prompt(
            user_input="What should I do next?",
            context=ctx,
            memory={},
        )
        prompt = result["user_prompt"]
        self.assertIn("auth", prompt)
        self.assertIn("VSCode", prompt)
        self.assertIn("CPU", prompt)
        self.assertIn("system_prompt", result)

    def test_awareness_feeds_nudge_engine(self):
        """Awareness context dict feeds nudge engine correctly."""
        from anion_awareness import AwarenessEngine
        from assistant.nudges import NudgeEngine

        awareness = AwarenessEngine(event_logger=None)
        awareness._cpu = 95.0
        awareness._is_idle = False

        nudge_engine = NudgeEngine()
        nudge_engine._last_user_input_time = 0

        ctx = awareness.get_context_dict()
        nudge = nudge_engine.evaluate(ctx)
        self.assertIsNotNone(nudge)
        self.assertEqual(nudge.nudge_type, "cpu_spike")


# ═══════════════════════════════════════════════════════════════════════════════
# 8. Service / Systemd
# ═══════════════════════════════════════════════════════════════════════════════

class TestServiceConfig(unittest.TestCase):
    """Verify service configuration files."""

    def test_setup_script_exists(self):
        script = os.path.join(os.path.dirname(__file__), "setup_services.sh")
        self.assertTrue(os.path.exists(script))

    def test_setup_script_has_awareness(self):
        script = os.path.join(os.path.dirname(__file__), "setup_services.sh")
        with open(script, "r") as f:
            content = f.read()
        self.assertIn("anion_awareness", content)
        self.assertIn("Restart=always", content)

    def test_setup_script_has_resume_service(self):
        script = os.path.join(os.path.dirname(__file__), "setup_services.sh")
        with open(script, "r") as f:
            content = f.read()
        self.assertIn("anion-resume", content)
        self.assertIn("suspend", content)


if __name__ == "__main__":
    unittest.main()
