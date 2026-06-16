#!/usr/bin/env python3
"""
assistant/language_engine.py — Phase AVATAR: Multilingual Assistant Engine

Manages language detection, switching, and TTS voice selection
for multilingual conversation support.

Supported languages:
  English, Hindi, Telugu, Tamil, Kannada, Malayalam,
  Spanish, French, German

Features:
- Auto-detection of user language from text
- Session language persistence
- TTS voice mapping per language
- Multilingual prompt context building
- Fallback handling when TTS voice unavailable
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger("anion.language_engine")


@dataclass
class LanguageInfo:
    """Information about a supported language."""
    code: str                    # ISO 639-1 code
    name: str                    # English name
    native_name: str             # Name in the language itself
    tts_voice_id: str = ""       # Preferred TTS voice
    tts_fallback_voice: str = "" # Fallback TTS voice
    greeting: str = ""           # Greeting in that language
    direction: str = "ltr"       # Text direction

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "name": self.name,
            "native_name": self.native_name,
            "tts_voice_id": self.tts_voice_id,
            "tts_fallback_voice": self.tts_fallback_voice,
            "greeting": self.greeting,
            "direction": self.direction,
        }


# Supported languages with metadata
SUPPORTED_LANGUAGES: dict[str, LanguageInfo] = {
    "en": LanguageInfo("en", "English", "English",
                       tts_voice_id="en_US-amy-medium",
                       tts_fallback_voice="en",
                       greeting="Hello! How can I help you?"),
    "hi": LanguageInfo("hi", "Hindi", "हिन्दी",
                       tts_voice_id="hi_IN-swara-medium",
                       tts_fallback_voice="hi",
                       greeting="नमस्ते! मैं आपकी कैसे मदद कर सकता हूँ?"),
    "te": LanguageInfo("te", "Telugu", "తెలుగు",
                       tts_voice_id="te_IN-basic",
                       tts_fallback_voice="te",
                       greeting="నమస్కారం! నేను మీకు ఎలా సహాయం చేయగలను?"),
    "ta": LanguageInfo("ta", "Tamil", "தமிழ்",
                       tts_voice_id="ta_IN-basic",
                       tts_fallback_voice="ta",
                       greeting="வணக்கம்! நான் உங்களுக்கு எப்படி உதவ முடியும்?"),
    "kn": LanguageInfo("kn", "Kannada", "ಕನ್ನಡ",
                       tts_voice_id="kn_IN-basic",
                       tts_fallback_voice="kn",
                       greeting="ನಮಸ್ಕಾರ! ನಾನು ನಿಮಗೆ ಹೇಗೆ ಸಹಾಯ ಮಾಡಬಹುದು?"),
    "ml": LanguageInfo("ml", "Malayalam", "മലയാളം",
                       tts_voice_id="ml_IN-basic",
                       tts_fallback_voice="ml",
                       greeting="നമസ്കാരം! ഞാൻ നിങ്ങളെ എങ്ങനെ സഹായിക്കാം?"),
    "es": LanguageInfo("es", "Spanish", "Español",
                       tts_voice_id="es_ES-mls_9972-low",
                       tts_fallback_voice="es",
                       greeting="¡Hola! ¿Cómo puedo ayudarte?"),
    "fr": LanguageInfo("fr", "French", "Français",
                       tts_voice_id="fr_FR-siwis-medium",
                       tts_fallback_voice="fr",
                       greeting="Bonjour ! Comment puis-je vous aider ?"),
    "de": LanguageInfo("de", "German", "Deutsch",
                       tts_voice_id="de_DE-thorsten-medium",
                       tts_fallback_voice="de",
                       greeting="Hallo! Wie kann ich Ihnen helfen?"),
}

# Script detection patterns for Indian languages
_DEVANAGARI = re.compile(r"[\u0900-\u097F]")         # Hindi
_TELUGU = re.compile(r"[\u0C00-\u0C7F]")             # Telugu
_TAMIL = re.compile(r"[\u0B80-\u0BFF]")              # Tamil
_KANNADA = re.compile(r"[\u0C80-\u0CFF]")            # Kannada
_MALAYALAM = re.compile(r"[\u0D00-\u0D7F]")          # Malayalam

# Common language switch phrases
_SWITCH_PATTERNS = [
    (re.compile(r"(?:talk|speak|respond|reply|switch)\s+(?:to me\s+)?in\s+(\w+)", re.I), None),
    (re.compile(r"(\w+)\s+(?:mein|me|में)\s+(?:baat|bol|bat)\s+(?:kar|karo)", re.I), None),
    (re.compile(r"(?:use|change to|switch to)\s+(\w+)\s+(?:language)?", re.I), None),
]

# Language name → code mapping
_LANGUAGE_NAMES = {
    "english": "en", "hindi": "hi", "telugu": "te", "tamil": "ta",
    "kannada": "kn", "malayalam": "ml", "spanish": "es",
    "french": "fr", "german": "de",
    # Common alternate names
    "español": "es", "français": "fr", "deutsch": "de",
    "हिन्दी": "hi", "తెలుగు": "te", "தமிழ்": "ta",
    "ಕನ್ನಡ": "kn", "മലയാളം": "ml",
}


class LanguageEngine:
    """
    Manages multilingual conversation for Anion's companion.

    Features:
    - Detects language from user text (script-based + model-based)
    - Persists session language preference
    - Selects appropriate TTS voice for language
    - Builds multilingual prompt context for LLM
    """

    def __init__(self, config_path: str | None = None):
        self._config_path = config_path or os.path.expanduser("~/.anion/language_config.json")
        self._session_language: str = "en"
        self._preferred_language: str = "auto"
        self._language_history: list[dict[str, Any]] = []
        self._load_config()

    def _load_config(self):
        """Load language preferences from disk."""
        if os.path.exists(self._config_path):
            try:
                with open(self._config_path) as f:
                    data = json.load(f)
                self._preferred_language = data.get("preferred_language", "auto")
                self._session_language = data.get("session_language", "en")
            except Exception:
                pass

    def _save_config(self):
        """Persist language preferences."""
        os.makedirs(os.path.dirname(self._config_path), exist_ok=True)
        try:
            with open(self._config_path, "w") as f:
                json.dump({
                    "preferred_language": self._preferred_language,
                    "session_language": self._session_language,
                    "updated_at": time.time(),
                }, f, indent=2)
        except Exception as e:
            logger.error(f"Failed to save language config: {e}")

    def detect_language(self, text: str) -> dict[str, Any]:
        """
        Detect the language of input text.

        Uses script detection for high-confidence non-Latin scripts,
        and simple heuristics for Latin-script languages.

        Returns:
            dict with: detected_code, detected_name, confidence, method
        """
        if not text or not text.strip():
            return {
                "detected_code": self._session_language,
                "detected_name": SUPPORTED_LANGUAGES.get(self._session_language, SUPPORTED_LANGUAGES["en"]).name,
                "confidence": 0.0,
                "method": "fallback",
            }

        # Script-based detection (high confidence)
        script_checks = [
            (_DEVANAGARI, "hi", "devanagari_script"),
            (_TELUGU, "te", "telugu_script"),
            (_TAMIL, "ta", "tamil_script"),
            (_KANNADA, "kn", "kannada_script"),
            (_MALAYALAM, "ml", "malayalam_script"),
        ]

        for pattern, lang_code, method in script_checks:
            matches = pattern.findall(text)
            if len(matches) > 2:  # At least 3 script characters
                lang_info = SUPPORTED_LANGUAGES.get(lang_code, SUPPORTED_LANGUAGES["en"])
                return {
                    "detected_code": lang_code,
                    "detected_name": lang_info.name,
                    "confidence": 0.95,
                    "method": method,
                }

        # Check for language switch commands
        switch_lang = self._detect_language_switch(text)
        if switch_lang:
            lang_info = SUPPORTED_LANGUAGES.get(switch_lang, SUPPORTED_LANGUAGES["en"])
            return {
                "detected_code": switch_lang,
                "detected_name": lang_info.name,
                "confidence": 0.99,
                "method": "explicit_switch",
            }

        # Simple Latin-script heuristics
        text_lower = text.lower()

        # Spanish indicators
        spanish_words = {"hola", "cómo", "qué", "está", "estoy", "tengo", "puedes", "ayuda"}
        if any(w in text_lower.split() for w in spanish_words):
            return {"detected_code": "es", "detected_name": "Spanish", "confidence": 0.7, "method": "keyword"}

        # French indicators
        french_words = {"bonjour", "comment", "merci", "oui", "est-ce", "peux", "aidez"}
        if any(w in text_lower.split() for w in french_words):
            return {"detected_code": "fr", "detected_name": "French", "confidence": 0.7, "method": "keyword"}

        # German indicators
        german_words = {"hallo", "wie", "können", "hilfe", "danke", "bitte"}
        if any(w in text_lower.split() for w in german_words):
            return {"detected_code": "de", "detected_name": "German", "confidence": 0.7, "method": "keyword"}

        # Default to session language (likely English)
        lang_info = SUPPORTED_LANGUAGES.get(self._session_language, SUPPORTED_LANGUAGES["en"])
        return {
            "detected_code": self._session_language,
            "detected_name": lang_info.name,
            "confidence": 0.5,
            "method": "session_default",
        }

    def _detect_language_switch(self, text: str) -> str | None:
        """Detect explicit language switch commands."""
        for pattern, _ in _SWITCH_PATTERNS:
            m = pattern.search(text)
            if m:
                lang_name = m.group(1).lower().strip()
                if lang_name in _LANGUAGE_NAMES:
                    return _LANGUAGE_NAMES[lang_name]
        return None

    def set_user_language(self, language: str) -> None:
        """
        Set the user's preferred language for this session.

        Args:
            language: Language code (e.g., "hi") or name (e.g., "Hindi")
        """
        lang_code = language.lower()

        # Resolve name to code
        if lang_code in _LANGUAGE_NAMES:
            lang_code = _LANGUAGE_NAMES[lang_code]

        if lang_code in SUPPORTED_LANGUAGES:
            self._session_language = lang_code
            self._language_history.append({
                "language": lang_code,
                "timestamp": time.time(),
            })
            self._save_config()
            logger.info(f"Language set to: {lang_code}")
        else:
            logger.warning(f"Unsupported language: {language}")

    def translate_if_needed(self, text: str, target_language: str) -> str:
        """
        Translate text to target language if needed.

        This is a stub — real translation would use an LLM or translation API.
        For now, it wraps the text with translation instructions for the LLM.
        """
        current_detection = self.detect_language(text)
        if current_detection["detected_code"] == target_language:
            return text  # Already in target language

        target_info = SUPPORTED_LANGUAGES.get(target_language, SUPPORTED_LANGUAGES["en"])
        return f"[TRANSLATE to {target_info.name}]: {text}"

    def choose_tts_voice(self, language: str) -> dict[str, Any]:
        """
        Select the appropriate TTS voice for a language.

        Returns voice configuration with fallback handling.
        """
        lang_code = language.lower()
        if lang_code in _LANGUAGE_NAMES:
            lang_code = _LANGUAGE_NAMES[lang_code]

        lang_info = SUPPORTED_LANGUAGES.get(lang_code, SUPPORTED_LANGUAGES["en"])

        return {
            "language_code": lang_info.code,
            "language_name": lang_info.name,
            "voice_id": lang_info.tts_voice_id,
            "fallback_voice": lang_info.tts_fallback_voice,
            "direction": lang_info.direction,
        }

    def build_multilingual_prompt_context(self, language: str) -> dict[str, Any]:
        """
        Build prompt context for multilingual LLM interaction.

        This context is injected into the system prompt to ensure
        the LLM responds in the correct language.
        """
        lang_code = language.lower()
        if lang_code in _LANGUAGE_NAMES:
            lang_code = _LANGUAGE_NAMES[lang_code]

        lang_info = SUPPORTED_LANGUAGES.get(lang_code, SUPPORTED_LANGUAGES["en"])

        return {
            "response_language": lang_info.name,
            "response_language_code": lang_info.code,
            "native_name": lang_info.native_name,
            "greeting": lang_info.greeting,
            "instruction": (
                f"The user prefers to communicate in {lang_info.name} ({lang_info.native_name}). "
                f"Please respond in {lang_info.name}. "
                f"If the user switches language, follow their preference. "
                f"Technical terms may remain in English if no natural translation exists."
            ),
        }

    def get_session_language(self) -> str:
        """Get the current session language code."""
        return self._session_language

    def get_supported_languages(self) -> list[dict[str, Any]]:
        """List all supported languages."""
        return [info.to_dict() for info in SUPPORTED_LANGUAGES.values()]

    def get_state(self) -> dict[str, Any]:
        """Get full language engine state."""
        return {
            "session_language": self._session_language,
            "preferred_language": self._preferred_language,
            "supported_languages": [info.code for info in SUPPORTED_LANGUAGES.values()],
            "language_history": self._language_history[-5:],
        }
