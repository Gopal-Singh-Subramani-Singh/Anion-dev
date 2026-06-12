"""tests/test_anion_stt.py — voice input (STT) architecture.

Real transcription (whisper.cpp/vosk) + a microphone aren't available in this
headless env, so these exercise the architecture with a fake backend/capture.
The whisper.cpp/vosk code paths are covered for the *unavailable* branch only.
"""

from __future__ import annotations

from anion_stt import (
    AudioCapture,
    FakeSTTBackend,
    HotkeyConfig,
    NullSTTBackend,
    STTEngine,
    VoskBackend,
    WhisperCppBackend,
    select_stt_backend,
)


class FakeCapture:
    def __init__(self):
        self.started = None

    @staticmethod
    def available():
        return True

    def start(self, wav_path):
        self.started = wav_path
        return True

    def stop(self):
        return self.started


def test_fake_backend_transcribes():
    r = FakeSTTBackend("hello anion").transcribe("/x.wav")
    assert r.ok and r.text == "hello anion" and r.engine == "fake"


def test_null_backend_unavailable():
    b = NullSTTBackend()
    assert b.available() is False
    assert b.transcribe("/x.wav").error is not None


def test_whisper_unavailable_without_model():
    b = WhisperCppBackend(model_path="", binary="")
    assert b.available() is False
    r = b.transcribe("/x.wav")  # must not run a subprocess
    assert r.error is not None and r.text == ""


def test_vosk_unavailable_without_model():
    assert VoskBackend(model_path="").available() is False


def test_select_backend_force_and_default():
    assert select_stt_backend({"ANION_STT_BACKEND": "fake"}).name == "fake"
    assert select_stt_backend({"ANION_STT_BACKEND": "null"}).name == "null"
    # Nothing real installed here -> Null.
    assert select_stt_backend({}).name in ("null", "whisper.cpp", "vosk")


def test_hotkey_config_defaults():
    hk = HotkeyConfig()
    assert hk.push_to_talk == "ctrl+space"
    assert isinstance(HotkeyConfig.listener_available(), bool)


def test_engine_transcribe_file_delegates():
    eng = STTEngine(backend=FakeSTTBackend("hi"), capture=FakeCapture())
    assert eng.transcribe_file("/x.wav").text == "hi"


def test_engine_listen_once_with_fake_capture():
    eng = STTEngine(backend=FakeSTTBackend("captured text"), capture=FakeCapture())
    r = eng.listen_once("/tmp/x.wav", seconds=0.0)
    assert r.ok and r.text == "captured text"


def test_listen_once_handles_capture_unavailable():
    class DeadCapture(FakeCapture):
        def start(self, wav_path):
            return False
    eng = STTEngine(backend=FakeSTTBackend(), capture=DeadCapture())
    r = eng.listen_once("/tmp/x.wav", seconds=0.0)
    assert r.error is not None


def test_voice_pipeline_listening_transcribes():
    from assistant.voice_pipeline import VoicePipeline
    eng = STTEngine(backend=FakeSTTBackend("turn on the lights"), capture=FakeCapture())
    vp = VoicePipeline(stt_engine=eng)
    vp.start_listening()
    assert vp.state.is_listening is True
    text = vp.stop_listening()
    assert text == "turn on the lights"
    assert vp.state.current_text == "turn on the lights"
    assert vp.state.is_listening is False


def test_audio_capture_availability_is_bool():
    assert isinstance(AudioCapture.available(), bool)
