"""tests/test_voice_pipeline.py — smoke coverage for the VoicePipeline.

Validates pipeline state lifecycle and graceful degradation when the
TTS/STT backends are unavailable. Uses fakes for the TTS router and
voice dynamics so the test runs hermetically without audio hardware.
"""

from __future__ import annotations

from dataclasses import dataclass

import pytest
from assistant.voice_pipeline import VoicePipeline


# ── Fakes ─────────────────────────────────────────────────────────────────
@dataclass
class FakeTTSResult:
    success: bool = True
    audio_path: str = ""
    engine_used: str = "fake-tts"
    error: str = ""


class FakeTTS:
    def __init__(self):
        self.calls = []

    def synthesize(self, text, config):
        self.calls.append((text, config))
        # Empty audio_path means "no playback attempted" — simpler hermetic path.
        return FakeTTSResult(success=True, audio_path="", engine_used="fake-tts")


class FakeDynamics:
    def format_for_speech(self, text, context):
        return {
            "processed_text": text,
            "voice_config": {"speed": 1.0, "pitch": 1.0, "energy": 0.7},
        }


@pytest.fixture
def pipeline():
    # Pass stt_engine=None so the pipeline doesn't try to import a real STT.
    return VoicePipeline(tts_router=FakeTTS(), voice_dynamics=FakeDynamics(),
                         stt_engine=None)


# ── Tests ────────────────────────────────────────────────────────────────-
def test_initial_state_idle(pipeline):
    state = pipeline.get_state()
    assert state["mode"] == "idle"
    assert state["is_speaking"] is False
    assert state["is_listening"] is False


def test_speak_returns_to_idle(pipeline):
    result = pipeline.speak("hello phase test")
    assert result.success is True
    assert pipeline.get_state()["mode"] == "idle"
    assert pipeline.get_state()["is_speaking"] is False
    # TTS was invoked once with the processed text.
    assert pipeline.tts.calls and pipeline.tts.calls[0][0] == "hello phase test"


def test_interrupt_resets_state(pipeline):
    pipeline.start_listening()
    assert pipeline.get_state()["is_listening"] is True
    pipeline.interrupt()
    state = pipeline.get_state()
    assert state["mode"] == "interrupted"
    assert state["is_listening"] is False
    assert state["is_speaking"] is False
    assert state["is_dictating"] is False


def test_listen_without_stt_degrades_cleanly(pipeline):
    # No STT engine attached; start/stop must not raise.
    pipeline.start_listening()
    assert pipeline.get_state()["is_listening"] is True
    text = pipeline.stop_listening()
    assert text == ""
    assert pipeline.get_state()["mode"] == "idle"


def test_dictation_lifecycle(pipeline):
    pipeline.start_dictation()
    assert pipeline.get_state()["is_dictating"] is True
    text = pipeline.stop_dictation()
    assert text == ""
    assert pipeline.get_state()["is_dictating"] is False
    assert pipeline.get_state()["mode"] == "idle"


def test_speak_after_interrupt_works(pipeline):
    pipeline.interrupt()
    # Interrupt sets the flag; subsequent speak should clear it and run.
    result = pipeline.speak("recovery probe")
    assert result.success is True
    assert pipeline.get_state()["mode"] == "idle"
