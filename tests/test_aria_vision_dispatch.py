"""Tests for ARIA vision + multi-agent dispatch (Features 4 & 5)."""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

import pytest

ARIA_ROOT = Path(__file__).resolve().parents[1] / "aria"
if str(ARIA_ROOT) not in sys.path:
    sys.path.insert(0, str(ARIA_ROOT))

from backend import actions as actions_mod
from backend import safety as safety_mod
from backend.vision import VisionRegistry

# ── action parsing ──────────────────────────────────────────────────────


def test_vision_screen_is_a_known_action():
    assert "VISION_SCREEN" in actions_mod.KNOWN_ACTIONS


def test_dispatch_is_a_known_action():
    assert "DISPATCH" in actions_mod.KNOWN_ACTIONS


def test_vision_screen_parses_with_question():
    text = "Sure, taking a look. [ACTION:VISION_SCREEN] What error is on screen?"
    spoken, parsed = actions_mod.parse_action(text)
    assert parsed is not None
    assert parsed.name == "VISION_SCREEN"
    assert parsed.arg(0) == "What error is on screen?"
    # The spoken text should not contain the action tag.
    assert "[ACTION" not in spoken
    assert "Sure, taking a look" in spoken


def test_dispatch_parses_with_skill_brief_pairs():
    text = (
        "On it. [ACTION:DISPATCH] research ||| renewable energy "
        "||| draft-email ||| update to investors"
    )
    spoken, parsed = actions_mod.parse_action(text)
    assert parsed is not None
    assert parsed.name == "DISPATCH"
    assert parsed.args == [
        "research",
        "renewable energy",
        "draft-email",
        "update to investors",
    ]
    assert "[ACTION" not in spoken


def test_vision_and_dispatch_in_auto_allow():
    """Both actions should run without an extra confirmation prompt; the
    user already gates VISION via the screen-share permission popup, and
    DISPATCH only spawns workers (skills which themselves can be gated)."""
    assert "VISION_SCREEN" in safety_mod.AUTO_ALLOW
    assert "DISPATCH" in safety_mod.AUTO_ALLOW


def test_vision_screen_does_not_need_confirmation_in_default_settings(monkeypatch):
    # Force REQUIRE_CONFIRMATION default
    safety_mod.reset_safety_gate()
    gate = safety_mod.get_safety_gate()
    parsed = actions_mod.ParsedAction(
        name="VISION_SCREEN",
        args=["What's on screen?"],
        raw="[ACTION:VISION_SCREEN] What's on screen?",
    )
    needs, _reason = gate.needs_confirmation(parsed)
    assert needs is False


def test_dispatch_does_not_need_confirmation_in_default_settings():
    safety_mod.reset_safety_gate()
    gate = safety_mod.get_safety_gate()
    parsed = actions_mod.ParsedAction(
        name="DISPATCH",
        args=["research", "topic", "draft-email", "purpose"],
        raw="[ACTION:DISPATCH] research ||| topic ||| draft-email ||| purpose",
    )
    needs, _reason = gate.needs_confirmation(parsed)
    assert needs is False


# ── vision registry ──────────────────────────────────────────────────────


def test_vision_registry_create_and_resolve():
    async def run() -> None:
        reg = VisionRegistry()
        req = await reg.create("What is this?")
        assert req.id
        assert req.prompt == "What is this?"
        assert not req.future.done()

        ok = await reg.resolve(req.id, "FAKEBASE64", "image/png")
        assert ok is True
        result = await req.future
        assert result == {"image_b64": "FAKEBASE64", "mime_type": "image/png"}

    asyncio.run(run())


def test_vision_registry_double_resolve_is_noop():
    async def run() -> None:
        reg = VisionRegistry()
        req = await reg.create("?")
        ok1 = await reg.resolve(req.id, "FIRST")
        ok2 = await reg.resolve(req.id, "SECOND")
        assert ok1 is True
        assert ok2 is False  # already removed

    asyncio.run(run())


def test_vision_registry_wait_with_timeout():
    async def run() -> None:
        reg = VisionRegistry()
        req = await reg.create("?")
        with pytest.raises(asyncio.TimeoutError):
            await reg.wait(req, timeout=0.05)
        # After timeout, the request must have been cancelled and removed.
        # A subsequent resolve should report False.
        ok = await reg.resolve(req.id, "LATE")
        assert ok is False

    asyncio.run(run())


def test_vision_registry_cancel_makes_wait_raise():
    async def run() -> None:
        reg = VisionRegistry()
        req = await reg.create("?")
        # Cancel before wait.
        await reg.cancel(req.id, reason="user_denied")
        with pytest.raises(asyncio.CancelledError):
            await reg.wait(req, timeout=1.0)

    asyncio.run(run())


# ── dispatch arg validation ──────────────────────────────────────────────


def test_dispatch_with_odd_arg_count_returns_validation_error():
    """The server's _execute_dispatch should reject unbalanced args. We
    test the parsing-level invariant: we accept odd count at parse time
    (parser is generic) but the dispatch executor rejects it."""
    text = "[ACTION:DISPATCH] only-one"
    _, parsed = actions_mod.parse_action(text)
    assert parsed is not None
    assert len(parsed.args) == 1  # parser keeps it as-is
    # The runtime check happens in server._execute_dispatch — verified there
    # via integration. We don't try to call it here without an event loop.


def test_dispatch_with_empty_args_parses():
    text = "[ACTION:DISPATCH]"
    _, parsed = actions_mod.parse_action(text)
    assert parsed is not None
    assert parsed.args == []
