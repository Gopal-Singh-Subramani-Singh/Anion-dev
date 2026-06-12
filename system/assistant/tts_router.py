#!/usr/bin/env python3
"""
assistant/tts_router.py — Phase JΩ: Layered TTS Backend Router

Routes text-to-speech requests through a tiered system:

Tier 1 (Local, preferred):
  - Piper (fast, lightweight neural TTS)
  - Kokoro (expressive local TTS)
  - XTTS / StyleTTS2 (high-quality local)

Tier 2 (Cloud, optional):
  - Gemini Voice
  - OpenAI TTS
  - ElevenLabs
  
Cloud TTS requires:
  - Cloud TTS explicitly enabled in settings
  - Privacy redaction applied first
  - No sensitive content by default
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import time
from dataclasses import dataclass
from enum import Enum
from typing import Any

logger = logging.getLogger("anion.tts_router")

# Module-level guard so the "no engines" message is emitted only once per
# process even when multiple TTSRouter() instances are created (the engine
# detection is identical for all instances on the same host).
_NO_ENGINES_LOGGED = False


class TTSTier(Enum):
    LOCAL = "local"
    CLOUD = "cloud"


class TTSEngine(Enum):
    PIPER = "piper"
    KOKORO = "kokoro"
    XTTS = "xtts"
    STYLE_TTS2 = "style_tts2"
    ESPEAK = "espeak"      # Fallback — robotic but always available
    GEMINI = "gemini"
    OPENAI = "openai"
    ELEVENLABS = "elevenlabs"


@dataclass
class TTSResult:
    """Result from a TTS synthesis."""
    audio_path: str | None = None
    engine_used: str = "none"
    tier: str = "local"
    duration_ms: int = 0
    sample_rate: int = 22050
    success: bool = False
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "audio_path": self.audio_path,
            "engine_used": self.engine_used,
            "tier": self.tier,
            "duration_ms": self.duration_ms,
            "sample_rate": self.sample_rate,
            "success": self.success,
            "error": self.error,
        }


@dataclass
class TTSConfig:
    """Configuration for TTS synthesis."""
    speed: float = 1.0
    pitch: float = 1.0
    energy: float = 0.7
    voice_id: str = "default"
    output_format: str = "wav"

    def to_dict(self) -> dict[str, Any]:
        return {
            "speed": self.speed,
            "pitch": self.pitch,
            "energy": self.energy,
            "voice_id": self.voice_id,
            "output_format": self.output_format,
        }


class TTSRouter:
    """
    Routes TTS requests through the tiered engine system.
    
    Automatically discovers available engines and falls back gracefully.
    Local engines are always preferred over cloud.
    """

    def __init__(self, cloud_tts_enabled: bool = False,
                 cache_dir: str | None = None):
        self.cloud_tts_enabled = cloud_tts_enabled
        self.cache_dir = cache_dir or os.path.expanduser("~/.anion/tts_cache")
        os.makedirs(self.cache_dir, exist_ok=True)

        # Discover available engines
        self._available_engines: list[TTSEngine] = []
        self._discover_engines()

    def _discover_engines(self):
        """Detect which TTS engines are available on this system."""
        self._available_engines = []

        # Check Piper
        if shutil.which("piper") or shutil.which("piper-tts"):
            self._available_engines.append(TTSEngine.PIPER)
            logger.info("TTS: Piper detected")

        # Check Kokoro (Python package)
        try:
            import importlib
            importlib.import_module("kokoro")
            self._available_engines.append(TTSEngine.KOKORO)
            logger.info("TTS: Kokoro detected")
        except ImportError:
            pass

        # Check espeak (fallback)
        if shutil.which("espeak-ng") or shutil.which("espeak"):
            self._available_engines.append(TTSEngine.ESPEAK)
            logger.info("TTS: espeak detected (fallback)")

        if not self._available_engines:
            global _NO_ENGINES_LOGGED
            if not _NO_ENGINES_LOGGED:
                # Optional infrastructure — text-only is a valid mode. Demoted
                # from WARNING to INFO so it doesn't clutter healthy logs, and
                # only emitted once per process.
                logger.info(
                    "TTS: No local engines detected (piper / kokoro / espeak). "
                    "Voice output will be text-only. "
                    "Install with: sudo apt install espeak-ng  (or piper-tts)."
                )
                _NO_ENGINES_LOGGED = True

    def get_available_engines(self) -> list[str]:
        """List available TTS engine names."""
        return [e.value for e in self._available_engines]

    def synthesize(self, text: str, config: TTSConfig | None = None) -> TTSResult:
        """
        Synthesize speech from text using the best available engine.
        
        Tries Tier 1 (local) engines first, then Tier 2 (cloud) if enabled.
        """
        config = config or TTSConfig()

        # Try local engines in priority order
        local_priority = [TTSEngine.PIPER, TTSEngine.KOKORO, TTSEngine.XTTS,
                         TTSEngine.STYLE_TTS2, TTSEngine.ESPEAK]

        for engine in local_priority:
            if engine in self._available_engines:
                result = self._synthesize_local(text, engine, config)
                if result.success:
                    return result

        # Try cloud engines if enabled
        if self.cloud_tts_enabled:
            cloud_priority = [TTSEngine.OPENAI, TTSEngine.ELEVENLABS, TTSEngine.GEMINI]
            for engine in cloud_priority:
                result = self._synthesize_cloud(text, engine, config)
                if result.success:
                    return result

        # Nothing worked
        return TTSResult(
            success=False,
            error="No TTS engines available",
        )

    def _synthesize_local(self, text: str, engine: TTSEngine,
                          config: TTSConfig) -> TTSResult:
        """Synthesize with a local TTS engine."""
        t0 = time.time()
        output_path = os.path.join(
            self.cache_dir,
            f"tts_{int(time.time() * 1000)}.{config.output_format}"
        )

        try:
            if engine == TTSEngine.PIPER:
                return self._synth_piper(text, output_path, config, t0)
            elif engine == TTSEngine.KOKORO:
                return self._synth_kokoro(text, output_path, config, t0)
            elif engine == TTSEngine.ESPEAK:
                return self._synth_espeak(text, output_path, config, t0)
            else:
                return TTSResult(success=False, error=f"Engine {engine.value} not implemented")
        except Exception as e:
            logger.error(f"TTS {engine.value} failed: {e}")
            return TTSResult(success=False, error=str(e), engine_used=engine.value)

    def _synth_piper(self, text: str, output_path: str,
                     config: TTSConfig, t0: float) -> TTSResult:
        """Synthesize with Piper TTS."""
        piper_cmd = shutil.which("piper") or shutil.which("piper-tts")
        if not piper_cmd:
            return TTSResult(success=False, error="piper not found")

        # ── Locate a voice model. Order:
        #   1. ANION_PIPER_VOICE env var (full path to .onnx, or just the
        #      voice name like "en_US-amy-medium" — we'll resolve).
        #   2. ~/.local/share/piper-voices/<name>.onnx
        #   3. /usr/share/piper-voices/<name>.onnx
        # If we still can't find one, return a clear error so the router
        # falls back to the next engine instead of asking piper to guess.
        voice_pref = os.environ.get("ANION_PIPER_VOICE", "en_US-amy-medium").strip()
        candidates = []
        if voice_pref:
            if voice_pref.endswith(".onnx") and os.path.isabs(voice_pref):
                candidates.append(voice_pref)
            else:
                # Treat as a voice name; look in known voice dirs.
                name = voice_pref if voice_pref.endswith(".onnx") else f"{voice_pref}.onnx"
                home = os.path.expanduser("~/.local/share/piper-voices")
                candidates.extend([
                    os.path.join(home, name),
                    os.path.join("/usr/share/piper-voices", name),
                    os.path.join("/usr/local/share/piper-voices", name),
                ])
        # Last resort: any .onnx voice in the user voice dir.
        try:
            home = os.path.expanduser("~/.local/share/piper-voices")
            if os.path.isdir(home):
                for f in sorted(os.listdir(home)):
                    if f.endswith(".onnx"):
                        candidates.append(os.path.join(home, f))
                        break
        except Exception:
            pass

        model_path = next((p for p in candidates if os.path.isfile(p)), None)
        if not model_path:
            return TTSResult(
                success=False,
                error=f"piper voice model not found (tried: {voice_pref})",
                engine_used="piper",
            )

        cmd = [piper_cmd, "--model", model_path, "--output-file", output_path]

        # Speed adjustment — piper's --length-scale is inverse of speed.
        if config.speed and config.speed != 1.0:
            cmd.extend(["--length-scale", str(round(1.0 / config.speed, 3))])

        proc = subprocess.run(
            cmd, input=text, capture_output=True, text=True, timeout=30
        )

        if proc.returncode == 0 and os.path.exists(output_path):
            return TTSResult(
                audio_path=output_path,
                engine_used="piper",
                tier="local",
                duration_ms=int((time.time() - t0) * 1000),
                sample_rate=22050,
                success=True,
            )
        err = (proc.stderr or proc.stdout or "")[:240]
        return TTSResult(success=False, error=err, engine_used="piper")

    def _synth_kokoro(self, text: str, output_path: str,
                      config: TTSConfig, t0: float) -> TTSResult:
        """Synthesize with Kokoro TTS."""
        try:
            import kokoro
            # Kokoro API varies by version; use basic interface
            audio = kokoro.generate(text, speed=config.speed)
            if audio is not None:
                import soundfile as sf
                sf.write(output_path, audio, 24000)
                return TTSResult(
                    audio_path=output_path,
                    engine_used="kokoro",
                    tier="local",
                    duration_ms=int((time.time() - t0) * 1000),
                    sample_rate=24000,
                    success=True,
                )
        except Exception as e:
            return TTSResult(success=False, error=str(e), engine_used="kokoro")
        return TTSResult(success=False, error="kokoro synthesis failed", engine_used="kokoro")

    def _synth_espeak(self, text: str, output_path: str,
                      config: TTSConfig, t0: float) -> TTSResult:
        """Synthesize with espeak-ng (fallback)."""
        espeak = shutil.which("espeak-ng") or shutil.which("espeak")
        if not espeak:
            return TTSResult(success=False, error="espeak not found")

        speed_wpm = int(160 * config.speed)  # default 160 WPM
        cmd = [espeak, "-w", output_path, "-s", str(speed_wpm), text]

        proc = subprocess.run(cmd, capture_output=True, timeout=15)
        if proc.returncode == 0 and os.path.exists(output_path):
            return TTSResult(
                audio_path=output_path,
                engine_used="espeak",
                tier="local",
                duration_ms=int((time.time() - t0) * 1000),
                sample_rate=22050,
                success=True,
            )
        return TTSResult(success=False, error="espeak failed", engine_used="espeak")

    def _synthesize_cloud(self, text: str, engine: TTSEngine,
                          config: TTSConfig) -> TTSResult:
        """Synthesize with a cloud TTS engine. Stub for future implementation."""
        # Cloud TTS requires explicit opt-in and privacy redaction
        return TTSResult(
            success=False,
            error=f"Cloud TTS engine {engine.value} not yet implemented",
            engine_used=engine.value,
            tier="cloud",
        )

    def cleanup_cache(self, max_age_hours: int = 24):
        """Remove old cached TTS audio files."""
        import glob
        cutoff = time.time() - (max_age_hours * 3600)
        for f in glob.glob(os.path.join(self.cache_dir, "tts_*")):
            if os.path.getmtime(f) < cutoff:
                try:
                    os.remove(f)
                except OSError:
                    pass
