"""ARIA configuration.

Loads environment variables and exposes a single typed Settings object.

Rules:
- API keys never go to the frontend. The /api/settings endpoint serves a sanitized
  view via Settings.public_view().
- Validation is strict: missing critical settings raise on startup.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

try:
    from dotenv import load_dotenv  # type: ignore

    # Load .env if present. Search in the package dir, parent, and CWD.
    _here = Path(__file__).resolve().parent
    for candidate in (_here.parent / ".env", _here.parent.parent / ".env", Path.cwd() / ".env"):
        if candidate.is_file():
            load_dotenv(candidate)
            break
except Exception:
    # python-dotenv is optional at runtime — environment may already be exported.
    pass


_TRUE = {"1", "true", "yes", "on", "y", "t"}
_FALSE = {"0", "false", "no", "off", "n", "f", ""}


def _bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    v = raw.strip().lower()
    if v in _TRUE:
        return True
    if v in _FALSE:
        return False
    return default


def _int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return float(raw)
    except ValueError:
        return default


def _str(name: str, default: str = "") -> str:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip()


def _csv(name: str) -> list[str]:
    raw = _str(name, "")
    if not raw:
        return []
    return [piece.strip() for piece in raw.split(",") if piece.strip()]


_DEFAULT_WAKE_WORDS = ("aria", "hey aria", "ok aria", "hi aria")


def _wake_words_from_env() -> list[str]:
    """Parse ``ARIA_WAKE_WORDS`` (comma-separated) into a normalized list.

    - Case-insensitive: each entry is lower-cased.
    - Whitespace inside an entry is collapsed (``"hey   aria"`` -> ``"hey aria"``).
    - Empty entries are dropped.
    - If the env var is unset or empty, the default list is used.
    - Duplicates are removed while preserving order.
    """
    raw = _str("ARIA_WAKE_WORDS", "")
    if not raw:
        return list(_DEFAULT_WAKE_WORDS)
    seen: set[str] = set()
    out: list[str] = []
    for piece in raw.split(","):
        norm = " ".join(piece.lower().split())
        if not norm or norm in seen:
            continue
        seen.add(norm)
        out.append(norm)
    return out or list(_DEFAULT_WAKE_WORDS)


@dataclass
class Settings:
    """Typed runtime settings for ARIA."""

    # Identity
    app_name: str = "ARIA"
    user_name: str = ""

    # Ollama Cloud / model
    llm_provider: str = "ollama_cloud"
    model_name: str = "gemma4:31b-cloud"
    ollama_base_url: str = "https://ollama.com"
    ollama_api_key: str = ""
    use_openai_compat: bool = False
    ollama_openai_base_url: str = ""

    # Vision model — separate from the chat model. When set, ARIA can emit
    # ``[ACTION:VISION_SCREEN]`` to ask the vision model about whatever is
    # on the user's screen. Empty string disables vision.
    vision_model: str = ""

    # Backend
    backend_host: str = "0.0.0.0"
    backend_port: int = 8340
    database_path: str = "./data/aria.sqlite"
    vault_path: str = "./vault"

    # TTS
    tts_provider: str = "browser"  # browser | elevenlabs | say
    elevenlabs_api_key: str = ""
    elevenlabs_voice_id: str = ""

    # macOS automation / safety
    allow_system_automation: bool = False
    allow_shell_commands: bool = False
    require_confirmation: bool = True

    # Calendar
    calendar_accounts: list[str] = field(default_factory=list)

    # Wake listener (HTTP hook — legacy / external trigger).
    wake_key: str = ""
    wake_url: str = "https://localhost:8340/api/wake"
    clap_threshold: float = 0.30

    # Browser-side ambient listener.
    #
    # ``wake_words`` is the list of phrases the browser should treat as a
    # wake-up trigger. Match is case-insensitive on word boundaries. Order is
    # longest-first at runtime so multi-word phrases match before their
    # single-word prefix.
    #
    # ``ambient_listen_default`` controls whether the front-end starts the
    # ambient listener automatically. Default is OFF — the user opts in via
    # the UI toggle so the microphone permission prompt is not surprising.
    wake_words: list[str] = field(
        default_factory=lambda: ["aria", "hey aria", "ok aria", "hi aria"]
    )
    ambient_listen_default: bool = False

    # Ambient audio (separate concept: ambient background sounds).
    ambient_enabled: bool = False
    ambient_dir: str = "./data/ambient"

    # ── factory ────────────────────────────────────────────────────────────────

    @classmethod
    def from_env(cls) -> Settings:
        return cls(
            app_name=_str("APP_NAME", "ARIA") or "ARIA",
            user_name=_str("USER_NAME", ""),
            llm_provider=_str("LLM_PROVIDER", "ollama_cloud") or "ollama_cloud",
            model_name=_str("MODEL_NAME", "gemma4:31b-cloud") or "gemma4:31b-cloud",
            ollama_base_url=(_str("OLLAMA_BASE_URL", "https://ollama.com")
                             or "https://ollama.com").rstrip("/"),
            ollama_api_key=_str("OLLAMA_API_KEY", ""),
            use_openai_compat=_bool("USE_OPENAI_COMPAT", False),
            ollama_openai_base_url=_str("OLLAMA_OPENAI_BASE_URL", "").rstrip("/"),
            vision_model=_str("VISION_MODEL", ""),
            backend_host=_str("BACKEND_HOST", "0.0.0.0") or "0.0.0.0",
            backend_port=_int("BACKEND_PORT", 8340),
            database_path=_str("DATABASE_PATH", "./data/aria.sqlite") or "./data/aria.sqlite",
            vault_path=_str("VAULT_PATH", "./vault") or "./vault",
            tts_provider=(_str("TTS_PROVIDER", "browser") or "browser").lower(),
            elevenlabs_api_key=_str("ELEVENLABS_API_KEY", ""),
            elevenlabs_voice_id=_str("ELEVENLABS_VOICE_ID", ""),
            allow_system_automation=_bool("ALLOW_SYSTEM_AUTOMATION", False),
            allow_shell_commands=_bool("ALLOW_SHELL_COMMANDS", False),
            require_confirmation=_bool("REQUIRE_CONFIRMATION", True),
            calendar_accounts=_csv("CALENDAR_ACCOUNTS"),
            wake_key=_str("ARIA_WAKE_KEY", ""),
            wake_url=_str("ARIA_WAKE_URL", "https://localhost:8340/api/wake")
            or "https://localhost:8340/api/wake",
            clap_threshold=_float("ARIA_CLAP_THRESHOLD", 0.30),
            wake_words=_wake_words_from_env(),
            ambient_listen_default=_bool("ARIA_AMBIENT_LISTEN", False),
            ambient_enabled=_bool("ARIA_AMBIENT_ENABLED", False),
            ambient_dir=_str("ARIA_AMBIENT_DIR", "./data/ambient") or "./data/ambient",
        )

    # ── validation ─────────────────────────────────────────────────────────────

    def validate(self) -> list[str]:
        """Return a list of validation warnings (non-fatal) and raise on fatals."""
        warnings: list[str] = []
        fatals: list[str] = []

        if self.app_name.upper() != "ARIA":
            warnings.append(
                f"APP_NAME is '{self.app_name}', expected 'ARIA'. The assistant must "
                "always identify as ARIA, not JARVIS."
            )

        if self.llm_provider != "ollama_cloud":
            warnings.append(
                f"LLM_PROVIDER='{self.llm_provider}' (only 'ollama_cloud' is wired in v1)."
            )

        if not self.model_name:
            fatals.append("MODEL_NAME must not be empty.")

        if not self.ollama_api_key:
            # Passthrough mode: a local Ollama daemon proxies to cloud using
            # credentials it manages itself (`ollama signin`). No API key
            # needed in ARIA's env. Only warn for the direct-cloud path.
            host = self.ollama_base_url.lower()
            is_local = (
                host.startswith("http://localhost")
                or host.startswith("http://127.0.0.1")
                or host.startswith("http://[::1]")
                or host.startswith("http://0.0.0.0")
            )
            if not is_local:
                warnings.append(
                    "OLLAMA_API_KEY is not set and OLLAMA_BASE_URL is not local. "
                    "ARIA will start, but model calls will fail until you either "
                    "add an API key or point OLLAMA_BASE_URL at a local daemon."
                )

        if self.use_openai_compat and not self.ollama_openai_base_url:
            warnings.append(
                "USE_OPENAI_COMPAT=true but OLLAMA_OPENAI_BASE_URL is empty. Falling back "
                "to OLLAMA_BASE_URL with /v1 suffix."
            )

        if self.tts_provider not in ("browser", "elevenlabs", "say"):
            warnings.append(
                f"TTS_PROVIDER='{self.tts_provider}' is unknown. Use browser|elevenlabs|say."
            )

        if self.tts_provider == "elevenlabs" and not self.elevenlabs_api_key:
            warnings.append(
                "TTS_PROVIDER=elevenlabs but ELEVENLABS_API_KEY is empty. "
                "Falling back to browser TTS."
            )

        if not (1024 <= self.backend_port <= 65535):
            fatals.append(f"BACKEND_PORT={self.backend_port} is out of range (1024-65535).")

        if fatals:
            raise ValueError("ARIA config: " + "; ".join(fatals))

        return warnings

    # ── derived ────────────────────────────────────────────────────────────────

    def database_abs(self) -> Path:
        return Path(self.database_path).resolve()

    def vault_abs(self) -> Path:
        return Path(self.vault_path).resolve()

    def ambient_abs(self) -> Path:
        return Path(self.ambient_dir).resolve()

    def openai_compat_base(self) -> str:
        """Effective base URL for OpenAI-compatible mode."""
        if self.ollama_openai_base_url:
            return self.ollama_openai_base_url
        return self.ollama_base_url + "/v1"

    # ── public view (safe to expose to frontend) ───────────────────────────────

    def public_view(self) -> dict[str, Any]:
        """Sanitized snapshot for /api/settings. Never includes secrets."""
        return {
            "app_name": self.app_name,
            "user_name": self.user_name,
            "model": {
                "provider": self.llm_provider,
                "name": self.model_name,
                "openai_compat": self.use_openai_compat,
            },
            "vision": {
                "enabled": bool(self.vision_model),
                "model": self.vision_model,
            },
            "tts": {
                "provider": self.tts_provider,
                "elevenlabs_configured": bool(self.elevenlabs_api_key),
            },
            "automation": {
                "system_automation": self.allow_system_automation,
                "shell_commands": self.allow_shell_commands,
                "require_confirmation": self.require_confirmation,
            },
            "calendar_accounts": list(self.calendar_accounts),
            "ambient": {
                "enabled": self.ambient_enabled,
            },
            "wake": {
                "words": list(self.wake_words),
                "ambient_listen_default": self.ambient_listen_default,
            },
        }


# Single shared settings instance (lazy).
_settings: Settings | None = None


def get_settings() -> Settings:
    global _settings
    if _settings is None:
        _settings = Settings.from_env()
    return _settings


def reload_settings() -> Settings:
    """Reload from environment. Useful for tests."""
    global _settings
    _settings = Settings.from_env()
    return _settings
