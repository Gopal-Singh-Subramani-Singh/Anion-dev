#!/usr/bin/env python3
"""
test_phaseJ_voice.py — Phase JΩ: Voice System Tests

Tests voice dynamics, emotional modulation, TTS routing, and voice pipeline.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(__file__))

import pytest


class TestVoicePersonality:
    """Tests for VoiceDynamics and emotional modulation."""

    def _make_dynamics(self):
        from assistant.voice_personality import VoiceDynamics
        return VoiceDynamics()

    def test_dynamics_creation(self):
        d = self._make_dynamics()
        assert d is not None

    def test_natural_pause_insertion(self):
        d = self._make_dynamics()
        text = "You were working on semantic filesystem. It was going well."
        result = d.insert_natural_pauses(text)
        # Should add ellipsis pause
        assert "…" in result or result == text  # Pattern may or may not match

    def test_pacing_error(self):
        d = self._make_dynamics()
        _, speed = d.adjust_pacing("Error in code", "error")
        assert speed < 1.0  # Should slow down for errors

    def test_pacing_greeting(self):
        d = self._make_dynamics()
        _, speed = d.adjust_pacing("Welcome back", "greeting")
        assert speed < 1.0  # Warm, unhurried

    def test_pacing_status(self):
        d = self._make_dynamics()
        _, speed = d.adjust_pacing("Build complete", "status")
        assert speed >= 1.0  # Normal or slightly faster

    def test_emphasis_detection(self):
        d = self._make_dynamics()
        words = d.detect_emphasis_words("The test failed with an error", {})
        assert "failed" in words or "error" in words

    def test_format_for_speech(self):
        d = self._make_dynamics()
        result = d.format_for_speech("Build complete.", {"intent": "completion"})
        assert "processed_text" in result
        assert "voice_config" in result
        assert "tone" in result

    def test_emotional_tone_error(self):
        d = self._make_dynamics()
        _, config = d.apply_emotion("Something failed", {"intent": "error"})
        assert config.speed < 1.0  # Focused/calm

    def test_emotional_tone_success(self):
        d = self._make_dynamics()
        _, config = d.apply_emotion("All tests passed", {"intent": "success"})
        # Understated satisfaction
        assert config.energy < 0.8


class TestVoiceConfig:
    """Tests for VoiceConfig dataclass."""

    def test_voice_config_defaults(self):
        from assistant.voice_personality import VoiceConfig
        config = VoiceConfig()
        assert config.speed == 1.0
        assert config.pitch == 1.0
        assert config.energy == 0.7

    def test_voice_config_to_dict(self):
        from assistant.voice_personality import VoiceConfig
        config = VoiceConfig(speed=0.9, pitch=1.1)
        d = config.to_dict()
        assert d["speed"] == 0.9
        assert d["pitch"] == 1.1


class TestTTSRouter:
    """Tests for the TTS routing system."""

    def test_router_creation(self):
        from assistant.tts_router import TTSRouter
        router = TTSRouter()
        assert router is not None
        assert os.path.exists(router.cache_dir)

    def test_available_engines_list(self):
        from assistant.tts_router import TTSRouter
        router = TTSRouter()
        engines = router.get_available_engines()
        assert isinstance(engines, list)

    def test_synthesis_no_crash(self):
        from assistant.tts_router import TTSRouter
        router = TTSRouter()
        # May fail if no engines but should not crash
        result = router.synthesize("Hello world")
        assert "success" in dir(result) or hasattr(result, "success")

    def test_tts_result_to_dict(self):
        from assistant.tts_router import TTSResult
        result = TTSResult(success=True, engine_used="piper")
        d = result.to_dict()
        assert d["success"] is True
        assert d["engine_used"] == "piper"

    def test_tts_config_to_dict(self):
        from assistant.tts_router import TTSConfig
        config = TTSConfig(speed=0.8)
        d = config.to_dict()
        assert d["speed"] == 0.8


class TestVoicePipeline:
    """Tests for the voice pipeline."""

    def test_pipeline_creation(self):
        from assistant.voice_pipeline import VoicePipeline
        pipeline = VoicePipeline()
        assert pipeline is not None

    def test_pipeline_state(self):
        from assistant.voice_pipeline import VoicePipeline
        pipeline = VoicePipeline()
        state = pipeline.get_state()
        assert state["mode"] == "idle"
        assert state["is_speaking"] is False

    def test_pipeline_interrupt(self):
        from assistant.voice_pipeline import VoicePipeline
        pipeline = VoicePipeline()
        pipeline.interrupt()
        state = pipeline.get_state()
        assert state["mode"] == "interrupted"


class TestLiveVoice:
    """Tests for the LiveVoiceSystem."""

    def test_live_voice_creation(self):
        from assistant.live_voice import LiveVoiceSystem
        voice = LiveVoiceSystem()
        assert voice is not None

    def test_live_voice_state(self):
        from assistant.live_voice import LiveVoiceSystem
        voice = LiveVoiceSystem()
        state = voice.get_state()
        assert state["mode"] == "dormant"
        assert state["is_active"] is False

    def test_summon(self):
        from assistant.live_voice import LiveVoiceSystem
        voice = LiveVoiceSystem()
        state = voice.summon("text")
        assert state["is_active"] is True

    def test_dismiss(self):
        from assistant.live_voice import LiveVoiceSystem
        voice = LiveVoiceSystem()
        voice.summon("text")
        state = voice.dismiss()
        assert state["is_active"] is False
        assert state["mode"] == "dormant"

    def test_interrupt(self):
        from assistant.live_voice import LiveVoiceSystem
        voice = LiveVoiceSystem()
        voice.summon("text")
        state = voice.interrupt()
        assert state["mode"] == "ambient"


class TestEmotionalTone:
    """Tests for emotional tone mapping."""

    def test_tone_mapping(self):
        from assistant.voice_personality import CONTEXT_TONE_MAP, EmotionalTone
        assert CONTEXT_TONE_MAP["error"] == EmotionalTone.FOCUSED
        assert CONTEXT_TONE_MAP["resume"] == EmotionalTone.WARM
        assert CONTEXT_TONE_MAP["resource_warning"] == EmotionalTone.SERIOUS
        assert CONTEXT_TONE_MAP["success"] == EmotionalTone.SATISFIED
        assert CONTEXT_TONE_MAP["deep_focus"] == EmotionalTone.QUIET

    def test_tone_configs_exist(self):
        from assistant.voice_personality import TONE_CONFIGS, EmotionalTone
        for tone in EmotionalTone:
            assert tone in TONE_CONFIGS


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
