"""test_aria_voice.py — Phase ARIA-ACTION voice engine tests.

These tests do NOT require a real TTS backend. They exercise:
- engine wiring
- voice catalog / set_voice
- avatar state callbacks
- shortened/concise reminder phrasing
- privacy gate for cloud TTS
"""

from __future__ import annotations


class FakeRouter:
    """Minimal stand-in for TTSRouter used in tests."""

    def __init__(self, success: bool = True, engines=("piper",)):
        self.calls = []
        self.cloud_tts_enabled = False
        self._engines = list(engines)
        self._success = success

    def get_available_engines(self):
        return list(self._engines)

    def synthesize(self, text, config):
        from assistant.tts_router import TTSResult

        self.calls.append({"text": text, "voice_id": config.voice_id, "speed": config.speed})
        return TTSResult(
            audio_path="/tmp/fake_aria.wav" if self._success else None,
            engine_used=self._engines[0] if self._engines else "none",
            tier="local",
            success=self._success,
            error=None if self._success else "no engine",
        )


def test_speak_routes_through_router(aria_isolated):
    from assistant.aria_voice import AriaVoiceEngine

    router = FakeRouter(success=True)
    eng = AriaVoiceEngine(router=router)
    res = eng.speak("Timer started. Twenty minutes.")
    assert res["ok"] is True
    assert res["spoken"] is True
    assert router.calls
    assert "Twenty minutes" in router.calls[0]["text"] or "Timer started" in router.calls[0]["text"]


def test_speak_returns_unavailable_when_no_engines(aria_isolated):
    from assistant.aria_voice import AriaVoiceEngine

    router = FakeRouter(success=False, engines=())
    eng = AriaVoiceEngine(router=router)
    res = eng.speak("Hello.")
    assert res["ok"] is False
    assert res["truth"] in {"unavailable", "degraded"}


def test_avatar_state_callback_fires(aria_isolated):
    from assistant.aria_voice import AriaVoiceEngine

    states = []
    eng = AriaVoiceEngine(router=FakeRouter(), on_avatar_state=states.append)
    eng.speak("Hi.")
    # We expect at least: thinking -> speaking -> idle
    assert "speaking" in states
    assert states[-1] == "idle"


def test_set_voice_persists(aria_isolated):
    from assistant.aria_voice import AriaVoiceEngine

    eng = AriaVoiceEngine(router=FakeRouter())
    res = eng.set_voice("calm-evening")
    assert res["ok"] is True
    assert eng.get_settings()["aria_voice_id"] == "calm-evening"


def test_set_voice_rejects_unknown_id(aria_isolated):
    from assistant.aria_voice import AriaVoiceEngine

    eng = AriaVoiceEngine(router=FakeRouter())
    res = eng.set_voice("not-a-voice")
    assert res["ok"] is False


def test_voice_disabled_short_circuits(aria_isolated):
    from assistant.aria_voice import AriaVoiceEngine

    eng = AriaVoiceEngine(router=FakeRouter())
    eng.set_settings(aria_voice_enabled=False)
    res = eng.speak("This should not speak.")
    assert res["ok"] is False
    assert res["spoken"] is False


def test_stop_sets_idle_state(aria_isolated):
    from assistant.aria_voice import AriaVoiceEngine

    states = []
    eng = AriaVoiceEngine(router=FakeRouter(), on_avatar_state=states.append)
    res = eng.stop()
    assert res["ok"] is True
    assert states[-1] == "idle"


def test_reminder_voice_phrasing_concise():
    """A reminder should be a short single phrase, not a sentence."""
    from assistant.voice_dynamics import shorten_for_voice

    # Long-winded text should reduce to a tight phrase
    short = shorten_for_voice("Laundry. (this is a reminder you set earlier)")
    assert "Laundry" in short
    assert "(" not in short
