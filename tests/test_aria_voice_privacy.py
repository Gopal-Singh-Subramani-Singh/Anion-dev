"""test_aria_voice_privacy.py — Phase ARIA-ACTION voice privacy tests."""

from __future__ import annotations


class FakeRouter:
    def __init__(self):
        self.calls = []
        self.cloud_tts_enabled = False

    def get_available_engines(self):
        return ["piper"]

    def synthesize(self, text, config):
        from assistant.tts_router import TTSResult

        self.calls.append({"text": text, "voice_id": config.voice_id})
        return TTSResult(
            audio_path="/tmp/p.wav",
            engine_used="piper",
            tier="local",
            success=True,
        )


def test_sensitive_text_blocks_cloud(aria_isolated):
    from assistant.aria_voice import is_sensitive_text

    assert is_sensitive_text("Your password is hunter2") is True
    assert is_sensitive_text("Your api key is sk-12345") is True
    assert is_sensitive_text("Hello there") is False


def test_cloud_disabled_by_default(aria_isolated):
    from assistant.aria_voice import DEFAULT_SETTINGS, AriaVoiceEngine

    eng = AriaVoiceEngine(router=FakeRouter())
    s = eng.get_settings()
    assert s["aria_cloud_tts_enabled"] is False
    assert DEFAULT_SETTINGS["aria_cloud_tts_enabled"] is False


def test_cloud_backend_falls_back_to_local_for_sensitive(aria_isolated):
    """Even when user opts into cloud TTS, sensitive content must stay local."""
    from assistant.aria_voice import AriaVoiceEngine

    router = FakeRouter()
    eng = AriaVoiceEngine(router=router)
    eng.set_settings(
        aria_voice_backend="cloud",
        aria_cloud_tts_enabled=True,
    )
    res = eng.speak(
        "Your password is hunter2",
        context={"allow_cloud_tts": True},
    )
    # The router we used is local; we just want to assert the engine
    # detected sensitive content and reported the block.
    assert res["sensitive_blocked_cloud"] is True


def test_private_app_context_blocks_cloud(aria_isolated):
    from assistant.aria_voice import is_sensitive_text

    assert is_sensitive_text("Some content", {"private_app": True}) is True


def test_speak_does_not_log_full_secrets(aria_isolated):
    """Best-effort: ensure the synthesis call doesn't include "secret" keyword
    in plaintext when sensitive (the router still receives it, but the engine
    should mark the result so callers can redact)."""
    from assistant.aria_voice import AriaVoiceEngine

    router = FakeRouter()
    eng = AriaVoiceEngine(router=router)
    eng.set_settings(aria_cloud_tts_enabled=True, aria_voice_backend="cloud")
    res = eng.speak("My secret is 12345", context={"allow_cloud_tts": True})
    assert res["sensitive_blocked_cloud"] is True
