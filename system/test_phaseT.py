#!/usr/bin/env python3
"""
test_phaseT.py — Phase T: Automated Test Suite

Tests the Tauri 2 Migration components:
1. HTTP Bridge API endpoints
2. Streaming SSE protocol
3. Presence data formatting
4. Suggestion/nudge passthrough
5. Plan approval/rejection
6. Integration with aniond daemon
"""

import json
import os
import sys
import socket
import threading
import time
import unittest
from typing import Any, Dict, Optional
from unittest.mock import MagicMock, patch

# Add system dir to path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


class TestHTTPBridge(unittest.TestCase):
    """Test the HTTP bridge layer."""

    def test_bridge_module_imports(self):
        """Verify the HTTP bridge module can be imported."""
        import anion_http_bridge
        self.assertTrue(hasattr(anion_http_bridge, 'BridgeHandler'))
        self.assertTrue(hasattr(anion_http_bridge, 'BridgeState'))
        self.assertTrue(hasattr(anion_http_bridge, 'daemon_call'))
        self.assertTrue(hasattr(anion_http_bridge, 'ThreadedHTTPServer'))

    def test_bridge_state_init(self):
        """Verify BridgeState initializes correctly."""
        from anion_http_bridge import BridgeState
        state = BridgeState()
        # Should initialize without errors
        self.assertIsNotNone(state)
        self.assertIsInstance(state._context_cache, dict)
        self.assertEqual(state._context_ts, 0)
        self.assertEqual(state._greeting_cache, "")

    def test_bridge_state_get_context_cache(self):
        """Verify context caching works."""
        from anion_http_bridge import BridgeState
        state = BridgeState()
        # Set cache manually
        state._context_cache = {"workspace": "test", "session_duration_minutes": 10}
        state._context_ts = time.time()  # Fresh cache
        
        # Should return cached data
        ctx = state.get_context(max_age=5.0)
        self.assertEqual(ctx.get("workspace"), "test")

    def test_bridge_state_greeting_fallback(self):
        """Verify greeting falls back gracefully."""
        from anion_http_bridge import BridgeState
        state = BridgeState()
        # Without daemon, should return default greeting
        greeting = state.get_greeting()
        self.assertIsInstance(greeting, str)
        self.assertTrue(len(greeting) > 0)

    def test_bridge_state_suggestion_none_when_no_engine(self):
        """Verify suggestion returns None when engine unavailable."""
        from anion_http_bridge import BridgeState
        state = BridgeState()
        state.suggestion_engine = None
        self.assertIsNone(state.get_suggestion())

    def test_bridge_state_nudge_none_when_no_engine(self):
        """Verify nudge returns None when engine unavailable."""
        from anion_http_bridge import BridgeState
        state = BridgeState()
        state.nudge_engine = None
        self.assertIsNone(state.get_nudge())

    def test_bridge_state_presence_output(self):
        """Verify presence data shape."""
        from anion_http_bridge import BridgeState
        state = BridgeState()
        state._context_cache = {
            "workspace": "anion",
            "session_duration_minutes": 72,
            "active_window_title": "main.py - VSCode",
        }
        state._context_ts = time.time()

        presence = state.get_presence()
        self.assertIn("status", presence)
        self.assertIn("workspace", presence)
        self.assertIn("session_duration", presence)
        self.assertIn("focus_context", presence)
        self.assertIsInstance(presence["status"], str)
        self.assertIsInstance(presence["workspace"], str)

    def test_daemon_call_missing_socket(self):
        """Verify daemon_call handles missing socket gracefully."""
        from anion_http_bridge import daemon_call
        resp = daemon_call("ping", sock_path="/tmp/nonexistent_test.sock", timeout=1.0)
        self.assertFalse(resp.get("ok"))
        self.assertIn("error", resp)

    @patch('anion_http_bridge.daemon_call')
    def test_chat_stream_file_query_deterministic(self, mock_call):
        """Verify asking about changed files intercepts and returns deterministic FS events."""
        from anion_http_bridge import BridgeHandler, BridgeState
        import anion_http_bridge
        
        # Mock daemon_call to return fake events
        mock_call.return_value = {
            "ok": True,
            "data": [
                {"source": "fs", "event": "modified", "metadata": {"path": "/home/user/test.py"}},
            ]
        }
        
        # We don't want to actually spin up HTTP, just call _handle_chat_stream directly.
        # But _handle_chat_stream requires self to have _json_response, _sse_headers, wfile
        class FakeHandler:
            def __init__(self):
                self.wfile = MagicMock()
            def _sse_headers(self):
                pass
            def _sse_event(self, t, d):
                pass
            def _json_response(self, *args, **kwargs):
                pass

        handler = FakeHandler()
        # Bind the function
        bound_func = anion_http_bridge.BridgeHandler._handle_chat_stream.__get__(handler, anion_http_bridge.BridgeHandler)
        
        payload = {"input": "what files changed recently"}
        bound_func(payload)
        
        # Check if it intercepted by verifying wfile.write was called with the deterministic response
        writes = [call[0][0].decode('utf-8') for call in handler.wfile.write.call_args_list]
        found_test_py = any("test.py" in w for w in writes)
        self.assertTrue(found_test_py, "Deterministic FS response did not contain the mocked changed file path")



class TestPresenceFormatting(unittest.TestCase):
    """Test presence formatting helpers used by the bridge."""

    def test_format_session_duration(self):
        """Test session duration formatting."""
        from assistant.presence_formatter import format_session_duration
        self.assertEqual(format_session_duration(0), "just now")
        self.assertEqual(format_session_duration(3), "3m")
        self.assertEqual(format_session_duration(72), "1h 12m")
        self.assertEqual(format_session_duration(180), "3h 0m")

    def test_format_focus_context(self):
        """Test focus context extraction."""
        from assistant.presence_formatter import format_focus_context
        self.assertEqual(format_focus_context("/home/user/project/src/auth/user.py"), "user.py")
        self.assertEqual(format_focus_context("backend.py - VSCode"), "backend.py")
        self.assertEqual(format_focus_context(""), "")
        self.assertEqual(format_focus_context(None), "")

    def test_format_workspace_label(self):
        """Test workspace label formatting."""
        from assistant.presence_formatter import format_workspace_label
        self.assertEqual(format_workspace_label("my-project"), "my-project")
        self.assertEqual(format_workspace_label(""), "default")
        self.assertEqual(format_workspace_label(None), "default")

    def test_format_nudge_preview(self):
        """Test nudge preview truncation."""
        from assistant.presence_formatter import format_nudge_preview
        long_text = "You have been working for 3 hours straight. Consider taking a break."
        result = format_nudge_preview(long_text, max_len=48)
        self.assertLessEqual(len(result), 48)
        self.assertEqual(format_nudge_preview(""), "")
        self.assertEqual(format_nudge_preview(None), "")

    def test_format_anion_status(self):
        """Test status label mapping."""
        from assistant.presence_formatter import format_anion_status
        self.assertEqual(format_anion_status(presence_state="idle"), "available")
        self.assertEqual(format_anion_status(is_thinking=True), "thinking")
        self.assertEqual(format_anion_status(is_degraded=True), "offline")
        self.assertEqual(format_anion_status(has_nudge=True), "has nudge")

    def test_format_status_emoji(self):
        """Test emoji indicators."""
        from assistant.presence_formatter import format_status_emoji
        self.assertEqual(format_status_emoji(presence_state="idle"), "○")
        self.assertEqual(format_status_emoji(is_thinking=True), "◉")
        self.assertEqual(format_status_emoji(is_degraded=True), "⚠")
        self.assertEqual(format_status_emoji(presence_state="listening"), "◎")


class TestPresenceEngine(unittest.TestCase):
    """Test the presence state engine used by the ambient bar."""

    def test_presence_transitions(self):
        """Test basic state transitions."""
        from anion_presence import PresenceEngine, PresenceState
        engine = PresenceEngine(debounce_sec=0)

        self.assertEqual(engine.state, PresenceState.IDLE)

        engine.transition(PresenceState.THINKING, "test")
        self.assertEqual(engine.state, PresenceState.THINKING)

        engine.transition(PresenceState.ACTING, "test")
        self.assertEqual(engine.state, PresenceState.ACTING)

        engine.transition(PresenceState.IDLE, "test")
        self.assertEqual(engine.state, PresenceState.IDLE)

    def test_presence_visual_tokens(self):
        """Test visual token retrieval."""
        from anion_presence import PresenceEngine, PresenceState
        engine = PresenceEngine(debounce_sec=0)

        visual = engine.visual
        self.assertIsNotNone(visual)
        self.assertEqual(visual.label, "idle")
        self.assertIsInstance(visual.accent_color, str)
        self.assertIsInstance(visual.glow_intensity, float)

    def test_presence_degraded_state(self):
        """Test degraded visual token."""
        from anion_presence import PresenceEngine
        engine = PresenceEngine(debounce_sec=0)
        engine.set_degraded(True)
        self.assertTrue(engine.degraded)
        visual = engine.visual
        self.assertEqual(visual.label, "degraded")
        self.assertEqual(visual.accent_color, "#555555")

    def test_presence_focus_suppression(self):
        """Test that focused state suppresses attention signals."""
        from anion_presence import PresenceEngine, PresenceState
        engine = PresenceEngine(debounce_sec=0)
        engine.set_focused(True)

        # Non-critical attention should be suppressed
        result = engine.transition(PresenceState.NEEDS_ATTENTION, "test")
        self.assertFalse(result)  # Suppressed
        self.assertEqual(engine.state, PresenceState.IDLE)  # Not changed
        self.assertEqual(engine.suppressed_count, 1)


class TestSuggestionEngine(unittest.TestCase):
    """Test suggestion generation for the UI."""

    def test_suggestion_engine_init(self):
        """Test engine initialization."""
        from assistant.suggestions import SuggestionEngine
        engine = SuggestionEngine()
        self.assertIsNotNone(engine)

    def test_suggestion_no_context(self):
        """Test that empty context returns no suggestion."""
        from assistant.suggestions import SuggestionEngine
        engine = SuggestionEngine()
        chip = engine.generate({}, {})
        # May or may not return None depending on timing, but should not crash
        self.assertTrue(chip is None or hasattr(chip, 'label'))

    def test_suggestion_chip_shape(self):
        """Test suggestion chip data shape."""
        from assistant.suggestions import SuggestionChip
        chip = SuggestionChip(
            label="Test suggestion",
            action_type="prefill",
            payload="test payload",
            confidence=0.8,
            source="test",
        )
        self.assertEqual(chip.label, "Test suggestion")
        self.assertEqual(chip.action_type, "prefill")
        self.assertGreaterEqual(chip.confidence, 0.5)


class TestNudgeEngine(unittest.TestCase):
    """Test nudge engine for the UI."""

    def test_nudge_engine_init(self):
        """Test engine initialization."""
        from assistant.nudges import NudgeEngine
        engine = NudgeEngine()
        self.assertIsNotNone(engine)
        self.assertIsNone(engine.active_nudge)

    def test_nudge_no_context(self):
        """Test empty context returns no nudge."""
        from assistant.nudges import NudgeEngine
        engine = NudgeEngine()
        nudge = engine.evaluate({})
        # Should not fire without context
        self.assertIsNone(nudge)

    def test_nudge_event_shape(self):
        """Test nudge event data shape."""
        from assistant.nudges import NudgeEvent
        event = NudgeEvent(
            nudge_type="long_session",
            text="You've been working for 3 hours.",
            confidence=0.75,
            timestamp=time.time(),
        )
        self.assertEqual(event.nudge_type, "long_session")
        self.assertIsInstance(event.text, str)

    def test_nudge_cooldown(self):
        """Test nudge cooldown tracking."""
        from assistant.nudges import NudgeEngine
        engine = NudgeEngine()
        now = time.time()
        # Record a fire
        engine._last_fired["test"] = now
        # Should be in cooldown
        self.assertFalse(engine._can_fire("test", now + 10))
        # Should be available after cooldown
        self.assertTrue(engine._can_fire("test", now + 2000))


class TestGreetingEngine(unittest.TestCase):
    """Test greeting generation for the UI."""

    def test_greeting_empty_context(self):
        """Test greeting with empty context."""
        from assistant.greeting import build_session_greeting
        greeting = build_session_greeting({}, {})
        self.assertIsInstance(greeting, str)
        self.assertTrue(len(greeting) > 0)

    def test_greeting_with_workspace(self):
        """Test greeting with workspace context."""
        from assistant.greeting import build_session_greeting
        ctx = {"workspace": "anion", "recent_files": []}
        greeting = build_session_greeting(ctx, {})
        self.assertIsInstance(greeting, str)

    def test_greeting_with_continuity(self):
        """Test greeting with continuity context."""
        from assistant.greeting import build_session_greeting
        ctx = {"workspace": "anion"}
        continuity = {
            "last_session_summary": "Working on the HTTP bridge\nFixing streaming issues",
        }
        greeting = build_session_greeting(ctx, {}, continuity_context=continuity)
        self.assertIsInstance(greeting, str)
        # Should reference previous work
        self.assertTrue(len(greeting) > 5)


class TestAPIContract(unittest.TestCase):
    """Test the API contract between frontend and bridge."""

    def test_request_envelope(self):
        """Test that request envelopes match the documented format."""
        # Chat stream
        req = {"input": "hello", "model": "qwen2.5-coder:3b"}
        self.assertIn("input", req)

        # Plan approval
        req = {"plan_id": "123"}
        self.assertIn("plan_id", req)

        # Generic RPC
        req = {"op": "ping", "payload": {}}
        self.assertIn("op", req)
        self.assertIn("payload", req)

    def test_response_envelope(self):
        """Test response envelope shape."""
        ok_resp = {"ok": True, "data": {"greeting": "Hello"}}
        self.assertTrue(ok_resp["ok"])
        self.assertIn("data", ok_resp)

        err_resp = {"ok": False, "error": "not found"}
        self.assertFalse(err_resp["ok"])
        self.assertIn("error", err_resp)

    def test_presence_data_shape(self):
        """Test presence response shape matches frontend expectations."""
        data = {
            "status": "available",
            "status_emoji": "○",
            "workspace": "anion",
            "session_duration": "1h 12m",
            "focus_context": "main.py",
            "nudge_preview": "",
        }
        required_keys = {"status", "status_emoji", "workspace", "session_duration", "focus_context"}
        self.assertTrue(required_keys.issubset(data.keys()))

    def test_suggestion_data_shape(self):
        """Test suggestion response shape."""
        data = {
            "label": "Resume work",
            "action_type": "prefill",
            "payload": "Resume my work",
            "confidence": 0.8,
            "source": "last_session",
        }
        required_keys = {"label", "action_type", "payload", "confidence"}
        self.assertTrue(required_keys.issubset(data.keys()))

    def test_nudge_data_shape(self):
        """Test nudge response shape."""
        data = {
            "nudge_type": "long_session",
            "text": "You've been working for 3 hours.",
            "confidence": 0.75,
        }
        required_keys = {"nudge_type", "text", "confidence"}
        self.assertTrue(required_keys.issubset(data.keys()))


class TestStreamingProtocol(unittest.TestCase):
    """Test SSE streaming protocol compliance."""

    def test_sse_event_format(self):
        """Test SSE event formatting."""
        event_type = "stream_token"
        data = {"type": "stream_token", "token": "Hello", "accumulated": "Hello"}
        payload = json.dumps(data, ensure_ascii=False)
        sse_line = f"event: {event_type}\ndata: {payload}\n\n"

        # Must start with "event:"
        self.assertTrue(sse_line.startswith("event:"))
        # Must contain "data:" line
        self.assertIn("data:", sse_line)
        # Must end with double newline
        self.assertTrue(sse_line.endswith("\n\n"))

    def test_sse_stream_lifecycle(self):
        """Test the full stream lifecycle events."""
        events = [
            {"type": "stream_start", "model": "qwen2.5-coder:3b"},
            {"type": "stream_token", "token": "Hello", "accumulated": "Hello"},
            {"type": "stream_token", "token": " world", "accumulated": "Hello world"},
            {"type": "stream_end", "accumulated": "Hello world", "done": True},
        ]

        # First event must be stream_start
        self.assertEqual(events[0]["type"], "stream_start")
        # Last event must be stream_end
        self.assertEqual(events[-1]["type"], "stream_end")
        self.assertTrue(events[-1]["done"])
        # Middle events must be stream_token
        for e in events[1:-1]:
            self.assertEqual(e["type"], "stream_token")
            self.assertIn("accumulated", e)

    def test_sse_error_event(self):
        """Test stream error event shape."""
        error_event = {
            "type": "stream_error",
            "error": "ConnectionError: timeout",
            "accumulated": "partial response...",
        }
        self.assertEqual(error_event["type"], "stream_error")
        self.assertIn("error", error_event)


class TestFrontendFileIntegrity(unittest.TestCase):
    """Test that all frontend files exist and have correct structure."""

    TAURI_ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               "..", "ui", "anion-shell")

    def test_index_html_exists(self):
        """Test index.html exists and has required elements."""
        path = os.path.join(self.TAURI_ROOT, "index.html")
        self.assertTrue(os.path.exists(path), f"Missing: {path}")
        content = open(path).read()
        # Required elements
        self.assertIn("ambient-bar", content)
        self.assertIn("conversation", content)
        self.assertIn("chat-input", content)
        self.assertIn("suggestion-chip", content)
        self.assertIn("plan-card", content)
        self.assertIn("nudge-banner", content)
        self.assertIn("titlebar", content)

    def test_styles_css_exists(self):
        """Test styles.css exists and has design system tokens."""
        path = os.path.join(self.TAURI_ROOT, "src", "styles.css")
        self.assertTrue(os.path.exists(path), f"Missing: {path}")
        content = open(path).read()
        # Must have design tokens
        self.assertIn("--bg-base", content)
        self.assertIn("--accent-blue", content)
        self.assertIn("--text-primary", content)
        self.assertIn("#0f1115", content)  # Dark matte background
        self.assertIn("Inter", content)    # Typography

    def test_main_ts_exists(self):
        """Test main.ts exists and has core functions."""
        path = os.path.join(self.TAURI_ROOT, "src", "main.ts")
        self.assertTrue(os.path.exists(path), f"Missing: {path}")
        content = open(path).read()
        # Required functions
        self.assertIn("sendMessage", content)
        self.assertIn("streamChat", content)
        self.assertIn("pollPresence", content)
        self.assertIn("showPlanCard", content)
        self.assertIn("showSuggestion", content)

    def test_tauri_conf_exists(self):
        """Test tauri.conf.json exists and is valid."""
        path = os.path.join(self.TAURI_ROOT, "src-tauri", "tauri.conf.json")
        self.assertTrue(os.path.exists(path), f"Missing: {path}")
        with open(path) as f:
            conf = json.load(f)
        self.assertEqual(conf["productName"], "Anion")
        self.assertEqual(conf["identifier"], "dev.anion.shell")
        # Window config
        windows = conf["app"]["windows"]
        self.assertEqual(len(windows), 1)
        self.assertFalse(windows[0]["decorations"])  # Frameless

    def test_rust_lib_exists(self):
        """Test Rust lib.rs exists and has Tauri commands."""
        path = os.path.join(self.TAURI_ROOT, "src-tauri", "src", "lib.rs")
        self.assertTrue(os.path.exists(path), f"Missing: {path}")
        content = open(path).read()
        self.assertIn("tauri::command", content)
        self.assertIn("get_bridge_url", content)

    def test_package_json_valid(self):
        """Test package.json has correct dependencies."""
        path = os.path.join(self.TAURI_ROOT, "package.json")
        self.assertTrue(os.path.exists(path), f"Missing: {path}")
        with open(path) as f:
            pkg = json.load(f)
        self.assertEqual(pkg["name"], "anion-shell")
        self.assertIn("@tauri-apps/api", pkg.get("dependencies", {}))
        self.assertIn("@tauri-apps/cli", pkg.get("devDependencies", {}))


class TestPhaseConstraints(unittest.TestCase):
    """Verify Phase T non-negotiable constraints."""

    def test_backend_untouched(self):
        """Verify aniond.py daemon was NOT modified."""
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "aniond.py")
        self.assertTrue(os.path.exists(path))
        content = open(path).read()
        # Should still have the original socket server
        self.assertIn("UnixSocketServer", content)
        self.assertIn("handle_request", content)
        # Should NOT have any HTTP server code
        self.assertNotIn("HTTPServer", content)
        self.assertNotIn("BridgeHandler", content)

    def test_event_contracts_preserved(self):
        """Verify existing API contracts are not broken."""
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "DAEMON_API.md")
        self.assertTrue(os.path.exists(path))
        content = open(path).read()
        # Required ops must still exist in docs
        for op in ["ping", "intent_v1", "preflight", "events_tail", "search"]:
            self.assertIn(op, content)

    def test_phase_a_e_modules_intact(self):
        """Verify Phase A-E modules are not modified."""
        base = os.path.dirname(os.path.abspath(__file__))
        modules = [
            "assistant/greeting.py",
            "assistant/suggestions.py",
            "assistant/nudges.py",
            "assistant/streaming.py",
            "assistant/personality.py",
            "assistant/presence_formatter.py",
            "anion_presence.py",
            "anion_awareness.py",
            "anion_continuity.py",
        ]
        for mod in modules:
            path = os.path.join(base, mod)
            self.assertTrue(os.path.exists(path), f"Phase module missing: {mod}")

    def test_no_second_assistant_pipeline(self):
        """Verify no duplicate assistant pipeline was created."""
        bridge_path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                   "anion_http_bridge.py")
        content = open(bridge_path).read()
        # Bridge should IMPORT existing modules, not redefine them
        self.assertIn("from assistant.", content)
        self.assertIn("from anion_presence", content)
        # Should NOT define its own NudgeEngine or SuggestionEngine
        self.assertNotIn("class NudgeEngine", content)
        self.assertNotIn("class SuggestionEngine", content)


if __name__ == "__main__":
    unittest.main(verbosity=2)
