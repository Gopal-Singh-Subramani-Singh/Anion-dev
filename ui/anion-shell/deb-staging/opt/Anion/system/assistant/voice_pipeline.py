#!/usr/bin/env python3
"""
assistant/voice_pipeline.py — Phase JΩ: Voice Processing Pipeline

End-to-end pipeline for voice input and output:
  Input:  audio → STT → text → intent
  Output: text → voice dynamics → TTS → audio playback

Supports:
- Push-to-talk
- Voice interruption (stop TTS + cancel inference)
- Streaming TTS output
- Dictation mode with rewrite
"""

from __future__ import annotations

import logging
import os
import threading
import time
from dataclasses import dataclass
from enum import Enum
from typing import Any

from .tts_router import TTSConfig, TTSResult, TTSRouter
from .voice_personality import VoiceDynamics

logger = logging.getLogger("anion.voice_pipeline")


class VoiceMode(Enum):
    IDLE = "idle"
    LISTENING = "listening"
    PROCESSING = "processing"
    SPEAKING = "speaking"
    DICTATING = "dictating"
    INTERRUPTED = "interrupted"


@dataclass
class VoiceState:
    """Current state of the voice pipeline."""
    mode: VoiceMode = VoiceMode.IDLE
    is_speaking: bool = False
    is_listening: bool = False
    is_dictating: bool = False
    current_text: str = ""
    volume_level: float = 0.0
    active_engine: str = "none"
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "mode": self.mode.value,
            "is_speaking": self.is_speaking,
            "is_listening": self.is_listening,
            "is_dictating": self.is_dictating,
            "current_text": self.current_text,
            "volume_level": self.volume_level,
            "active_engine": self.active_engine,
            "error": self.error,
        }


class VoicePipeline:
    """
    End-to-end voice processing pipeline for the Live Companion.
    
    Manages the full lifecycle: listening → processing → speaking,
    with interruption support at any stage.
    """

    def __init__(self, tts_router: TTSRouter | None = None,
                 voice_dynamics: VoiceDynamics | None = None,
                 stt_engine: Any | None = None):
        self.tts = tts_router or TTSRouter()
        self.dynamics = voice_dynamics or VoiceDynamics()
        # Voice INPUT (STT). Lazy/optional so the pipeline still imports on a
        # box without an STT backend; degrades to "no transcription" cleanly.
        if stt_engine is None:
            try:
                from anion_stt import STTEngine
                stt_engine = STTEngine()
            except Exception:
                stt_engine = None
        self.stt = stt_engine
        self.state = VoiceState()
        self._interrupt_flag = threading.Event()
        self._playback_thread: threading.Thread | None = None
        self._capture_wav: str | None = None
        self._lock = threading.Lock()

    def speak(self, text: str, context: dict[str, Any] | None = None) -> TTSResult:
        """
        Synthesize and speak text with emotional modulation.
        
        The text is processed through voice dynamics for natural pacing,
        then sent to the TTS engine.
        """
        context = context or {}
        self._interrupt_flag.clear()

        with self._lock:
            self.state.mode = VoiceMode.PROCESSING
            self.state.is_speaking = False
            self.state.current_text = text

        # Apply voice dynamics
        voice_data = self.dynamics.format_for_speech(text, context)
        processed_text = voice_data["processed_text"]
        voice_config = voice_data["voice_config"]

        # Build TTS config from voice dynamics
        tts_config = TTSConfig(
            speed=voice_config.get("speed", 1.0),
            pitch=voice_config.get("pitch", 1.0),
            energy=voice_config.get("energy", 0.7),
        )

        # Check for interruption
        if self._interrupt_flag.is_set():
            with self._lock:
                self.state.mode = VoiceMode.INTERRUPTED
            return TTSResult(success=False, error="Interrupted before synthesis")

        # Synthesize
        with self._lock:
            self.state.mode = VoiceMode.SPEAKING
            self.state.is_speaking = True

        result = self.tts.synthesize(processed_text, tts_config)

        if result.success and result.audio_path:
            self.state.active_engine = result.engine_used
            # Play audio (async)
            if not self._interrupt_flag.is_set():
                self._play_audio(result.audio_path)
                if self._playback_thread:
                    self._playback_thread.join()

        with self._lock:
            self.state.mode = VoiceMode.IDLE
            self.state.is_speaking = False
            self.state.current_text = ""

        return result

    def interrupt(self):
        """
        Immediately stop all voice activity.
        
        - Stops TTS synthesis if in progress
        - Stops audio playback
        - Cancels any pending inference
        """
        self._interrupt_flag.set()

        with self._lock:
            self.state.mode = VoiceMode.INTERRUPTED
            self.state.is_speaking = False
            self.state.is_listening = False
            self.state.is_dictating = False
            self.state.current_text = ""

        # Kill playback
        self._stop_playback()

        logger.info("Voice pipeline interrupted")

    def start_listening(self):
        """Start listening for voice input (push-to-talk)."""
        self._interrupt_flag.clear()
        with self._lock:
            self.state.mode = VoiceMode.LISTENING
            self.state.is_listening = True
            self.state.active_engine = getattr(getattr(self.stt, "backend", None), "name", "none")
        # Begin mic capture if an STT engine + capture device are present.
        if self.stt is not None:
            import tempfile
            self._capture_wav = os.path.join(
                tempfile.gettempdir(), f"anion_stt_{int(time.time()*1000)}.wav")
            try:
                self.stt.capture.start(self._capture_wav)
            except Exception:
                self._capture_wav = None

    def stop_listening(self) -> str:
        """Stop listening, transcribe the captured audio, return the text."""
        text = ""
        if self.stt is not None and self._capture_wav:
            try:
                self.stt.capture.stop()
                result = self.stt.transcribe_file(self._capture_wav)
                if result.ok:
                    text = result.text
                else:
                    self.state.error = result.error
            except Exception as exc:
                self.state.error = str(exc)
            finally:
                self._capture_wav = None
        with self._lock:
            self.state.mode = VoiceMode.IDLE
            self.state.is_listening = False
            self.state.current_text = text
        return text

    def start_dictation(self):
        """Start dictation mode — continuous voice-to-text."""
        self._interrupt_flag.clear()
        with self._lock:
            self.state.mode = VoiceMode.DICTATING
            self.state.is_dictating = True

    def stop_dictation(self) -> str:
        """Stop dictation and return full dictated text."""
        with self._lock:
            self.state.mode = VoiceMode.IDLE
            self.state.is_dictating = False
            text = self.state.current_text
            self.state.current_text = ""
            return text

    def get_state(self) -> dict[str, Any]:
        """Get current voice pipeline state."""
        return self.state.to_dict()

    def _play_audio(self, audio_path: str):
        """Play audio file in background. Respects interruption."""
        import shutil
        import subprocess

        # Try different audio players
        players = ["paplay", "aplay", "ffplay"]
        player = None
        for p in players:
            if shutil.which(p):
                player = p
                break

        if not player:
            logger.warning("No audio player found")
            return

        def _play():
            try:
                cmd = [player]
                if player == "ffplay":
                    cmd.extend(["-nodisp", "-autoexit", "-loglevel", "quiet"])
                cmd.append(audio_path)

                proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

                # Wait for completion or interruption
                while proc.poll() is None:
                    if self._interrupt_flag.is_set():
                        proc.terminate()
                        proc.wait(timeout=2)
                        break
                    time.sleep(0.1)
            except Exception as e:
                logger.error(f"Audio playback error: {e}")

        self._playback_thread = threading.Thread(target=_play, daemon=True)
        self._playback_thread.start()

    def _stop_playback(self):
        """Stop current audio playback."""
        self._interrupt_flag.set()
        if self._playback_thread and self._playback_thread.is_alive():
            self._playback_thread.join(timeout=3)
