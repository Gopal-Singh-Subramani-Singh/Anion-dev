"""test_aria_voice_multilingual.py — Phase ARIA-ACTION multilingual voice tests."""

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
            audio_path="/tmp/m.wav", engine_used="piper", tier="local", success=True
        )


def test_detect_language_devanagari(aria_isolated):
    from assistant.aria_voice import detect_language

    assert detect_language("नमस्ते दुनिया") == "hi"


def test_detect_language_telugu(aria_isolated):
    from assistant.aria_voice import detect_language

    assert detect_language("హలో ప్రపంచం") == "te"


def test_detect_language_tamil(aria_isolated):
    from assistant.aria_voice import detect_language

    assert detect_language("வணக்கம் உலகம்") == "ta"


def test_detect_language_default_english(aria_isolated):
    from assistant.aria_voice import detect_language

    assert detect_language("hello world") == "en"


def test_speak_picks_matching_language_voice(aria_isolated):
    from assistant.aria_voice import AriaVoiceEngine

    router = FakeRouter()
    eng = AriaVoiceEngine(router=router)
    res = eng.speak("नमस्ते")
    assert res["ok"] is True
    assert res["language"] == "hi"
    assert res["voice_id"] == "hi-natural"
    assert router.calls[-1]["voice_id"] == "hi-natural"


def test_speak_falls_back_gracefully_for_unsupported_language(aria_isolated):
    """If language is set explicitly to a code we don't have a voice for,
    engine must still speak and surface a clear fallback message."""
    from assistant.aria_voice import VOICE_CATALOG, AriaVoiceEngine

    # Find a language not in catalog
    catalog_langs = {v["language"] for v in VOICE_CATALOG}
    # Pick something we definitely don't have, e.g. Japanese 'ja'
    assert "ja" not in catalog_langs

    router = FakeRouter()
    eng = AriaVoiceEngine(router=router)
    eng.set_settings(aria_voice_language="ja")
    res = eng.speak("hello")
    assert res["ok"] is True
    assert res["fallback_used"] is True
    assert "voice" in res["fallback_message"].lower()


def test_voice_catalog_covers_required_languages(aria_isolated):
    from assistant.aria_voice import VOICE_CATALOG

    langs = {v["language"] for v in VOICE_CATALOG}
    # Spec requires at least these as initial targets
    required = {"en", "hi", "te", "ta", "es", "fr", "de"}
    missing = required - langs
    assert not missing, f"Missing languages: {missing}"
