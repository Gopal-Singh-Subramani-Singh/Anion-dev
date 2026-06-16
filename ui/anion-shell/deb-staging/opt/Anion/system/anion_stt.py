#!/usr/bin/env python3
"""
anion_stt.py — voice input (speech-to-text) architecture.

The TTS / voice-output side already exists (``assistant/voice_pipeline``,
``tts_router``). This is the missing INPUT half: capture mic audio, transcribe
it, hand text to the pipeline.

ENVIRONMENT NOTE (honest): real transcription needs a model + binary + a
microphone, none of which exist in a headless dev box. So this module is built
around a pluggable backend:

  * ``WhisperCppBackend`` — shells out to a whisper.cpp binary + GGUF model.
  * ``VoskBackend``       — uses the ``vosk`` Python package + model dir.
  * ``FakeSTTBackend``    — returns a canned transcript (tests + offline dev).
  * ``NullSTTBackend``    — nothing installed; reports unavailable cleanly.

``select_stt_backend()`` auto-picks the best AVAILABLE backend (or honours
``ANION_STT_BACKEND``). Everything degrades gracefully: if no real engine is
present, the pipeline still runs with the fake/null backend instead of
crashing. The whisper.cpp / vosk code paths are correct and will run on a
machine with the deps; they simply can't be exercised here.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import time
import wave
from dataclasses import dataclass

DEFAULT_SAMPLE_RATE = 16000


@dataclass
class STTResult:
    text: str = ""
    confidence: float = 0.0
    engine: str = "none"
    error: str | None = None
    duration_ms: int = 0

    @property
    def ok(self) -> bool:
        return self.error is None and bool(self.text)


# ── Backends ────────────────────────────────────────────────────────


class STTBackend:
    """Interface: ``available()`` + ``transcribe(wav_path) -> STTResult``."""
    name = "base"

    def available(self) -> bool:
        raise NotImplementedError

    def transcribe(self, wav_path: str) -> STTResult:
        raise NotImplementedError


class FakeSTTBackend(STTBackend):
    """Deterministic backend for tests / offline dev."""
    name = "fake"

    def __init__(self, transcript: str = "hello anion"):
        self.transcript = transcript

    def available(self) -> bool:
        return True

    def transcribe(self, wav_path: str) -> STTResult:
        return STTResult(text=self.transcript, confidence=1.0, engine=self.name)


class NullSTTBackend(STTBackend):
    """Used when nothing is installed — fails honestly, never crashes."""
    name = "null"

    def available(self) -> bool:
        return False

    def transcribe(self, wav_path: str) -> STTResult:
        return STTResult(engine=self.name, error="no STT backend available")


class WhisperCppBackend(STTBackend):
    """whisper.cpp CLI backend. Runs ``<bin> -m <model> -f <wav> -nt``."""
    name = "whisper.cpp"
    _CANDIDATE_BINS = ("whisper-cli", "whisper", "main")

    def __init__(self, model_path: str | None = None, binary: str | None = None):
        self.model_path = model_path or os.environ.get("ANION_WHISPER_MODEL", "")
        self.binary = binary or os.environ.get("ANION_WHISPER_BIN", "") or self._find_bin()

    def _find_bin(self) -> str:
        for cand in self._CANDIDATE_BINS:
            found = shutil.which(cand)
            if found:
                return found
        return ""

    def available(self) -> bool:
        return bool(self.binary) and bool(self.model_path) and os.path.exists(self.model_path)

    def transcribe(self, wav_path: str) -> STTResult:
        if not self.available():
            return STTResult(engine=self.name, error="whisper.cpp binary or model missing")
        t0 = time.monotonic()
        try:
            proc = subprocess.run(
                [self.binary, "-m", self.model_path, "-f", wav_path, "-nt"],
                capture_output=True, text=True, timeout=120,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            return STTResult(engine=self.name, error=f"whisper.cpp failed: {exc}")
        dur = int((time.monotonic() - t0) * 1000)
        if proc.returncode != 0:
            return STTResult(engine=self.name, error=proc.stderr.strip()[:200], duration_ms=dur)
        return STTResult(text=proc.stdout.strip(), confidence=0.9,
                         engine=self.name, duration_ms=dur)


class VoskBackend(STTBackend):
    """Offline vosk backend. Requires the ``vosk`` package + a model dir."""
    name = "vosk"

    def __init__(self, model_path: str | None = None):
        self.model_path = model_path or os.environ.get("ANION_VOSK_MODEL", "")

    def available(self) -> bool:
        if not self.model_path or not os.path.isdir(self.model_path):
            return False
        try:
            import vosk  # noqa: F401
            return True
        except ImportError:
            return False

    def transcribe(self, wav_path: str) -> STTResult:
        if not self.available():
            return STTResult(engine=self.name, error="vosk package or model missing")
        t0 = time.monotonic()
        try:
            import json

            from vosk import KaldiRecognizer, Model
            wf = wave.open(wav_path, "rb")
            rec = KaldiRecognizer(Model(self.model_path), wf.getframerate())
            rec.SetWords(True)
            while True:
                data = wf.readframes(4000)
                if not data:
                    break
                rec.AcceptWaveform(data)
            text = json.loads(rec.FinalResult()).get("text", "")
        except Exception as exc:  # pragma: no cover — needs real vosk
            return STTResult(engine=self.name, error=f"vosk failed: {exc}")
        return STTResult(text=text, confidence=0.8, engine=self.name,
                         duration_ms=int((time.monotonic() - t0) * 1000))


def select_stt_backend(env: dict | None = None) -> STTBackend:
    """Pick the configured/best AVAILABLE backend; never raise.

    ``ANION_STT_BACKEND`` may force ``whisper.cpp`` / ``vosk`` / ``fake`` /
    ``null``. Otherwise auto-detect, falling back to Null when nothing real is
    installed.
    """
    env = env if env is not None else os.environ
    forced = (env.get("ANION_STT_BACKEND") or "").strip().lower()
    by_name = {b.name: b for b in (WhisperCppBackend(), VoskBackend(),
                                   FakeSTTBackend(), NullSTTBackend())}
    if forced in by_name:
        return by_name[forced]
    for backend in (WhisperCppBackend(), VoskBackend()):
        if backend.available():
            return backend
    return NullSTTBackend()


# ── Audio capture ───────────────────────────────────────────────────


class AudioCapture:
    """Push-to-talk mic capture via ``arecord`` (ALSA). Best-effort."""

    def __init__(self, sample_rate: int = DEFAULT_SAMPLE_RATE):
        self.sample_rate = sample_rate
        self._proc: subprocess.Popen | None = None
        self._wav_path: str | None = None

    @staticmethod
    def available() -> bool:
        return shutil.which("arecord") is not None

    def start(self, wav_path: str) -> bool:
        if not self.available() or self._proc is not None:
            return False
        self._wav_path = wav_path
        try:
            self._proc = subprocess.Popen(
                ["arecord", "-q", "-f", "S16_LE", "-r", str(self.sample_rate),
                 "-c", "1", wav_path],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            return True
        except OSError:
            self._proc = None
            return False

    def stop(self) -> str | None:
        if self._proc is None:
            return None
        try:
            self._proc.terminate()
            self._proc.wait(timeout=3)
        except Exception:
            pass
        self._proc = None
        return self._wav_path


# ── Hotkeys ─────────────────────────────────────────────────────────


@dataclass
class HotkeyConfig:
    """Push-to-talk / dictation hotkeys. Resolved by the host UI/daemon.

    Global key grabbing needs a desktop session (pynput / evdev), so the
    config is decoupled from the grabber; ``listener_available()`` reports
    whether one can actually be installed in this environment.
    """
    push_to_talk: str = "ctrl+space"
    toggle_dictation: str = "ctrl+alt+d"
    interrupt: str = "esc"

    @staticmethod
    def listener_available() -> bool:
        try:
            import pynput  # noqa: F401
            return True
        except ImportError:
            return False


# ── Orchestrator ────────────────────────────────────────────────────


class STTEngine:
    """Capture + transcribe. The single thing the voice pipeline talks to."""

    def __init__(self, backend: STTBackend | None = None,
                 capture: AudioCapture | None = None,
                 hotkeys: HotkeyConfig | None = None):
        self.backend = backend or select_stt_backend()
        self.capture = capture or AudioCapture()
        self.hotkeys = hotkeys or HotkeyConfig()

    @property
    def available(self) -> bool:
        return self.backend.available()

    def transcribe_file(self, wav_path: str) -> STTResult:
        return self.backend.transcribe(wav_path)

    def listen_once(self, wav_path: str, seconds: float = 5.0) -> STTResult:
        """Record ~``seconds`` of audio then transcribe (blocking helper)."""
        if not self.capture.start(wav_path):
            return STTResult(engine=self.backend.name, error="audio capture unavailable")
        time.sleep(max(0.0, seconds))
        path = self.capture.stop()
        if not path:
            return STTResult(engine=self.backend.name, error="capture produced no audio")
        return self.transcribe_file(path)
