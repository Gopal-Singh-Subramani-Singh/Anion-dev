"""Tests for ARIA wake-word config parsing (Feature 1)."""
from __future__ import annotations

import importlib
import sys
from pathlib import Path

import pytest

ARIA_ROOT = Path(__file__).resolve().parents[1] / "aria"
if str(ARIA_ROOT) not in sys.path:
    sys.path.insert(0, str(ARIA_ROOT))


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    """Strip any wake-word env vars so tests start from a clean slate."""
    for k in ("ARIA_WAKE_WORDS", "ARIA_AMBIENT_LISTEN"):
        monkeypatch.delenv(k, raising=False)
    # Force a fresh Settings instance.
    from backend import config as cfg_mod
    importlib.reload(cfg_mod)
    yield
    importlib.reload(cfg_mod)


def _settings():
    from backend import config as cfg_mod
    return cfg_mod.Settings.from_env()


def test_wake_words_default_when_unset():
    s = _settings()
    assert s.wake_words == ["aria", "hey aria", "ok aria", "hi aria"]
    assert s.ambient_listen_default is False


def test_wake_words_respects_env(monkeypatch):
    monkeypatch.setenv("ARIA_WAKE_WORDS", "Friday, Hey Friday, computer")
    s = _settings()
    assert s.wake_words == ["friday", "hey friday", "computer"]


def test_wake_words_collapses_whitespace_and_dedups(monkeypatch):
    monkeypatch.setenv(
        "ARIA_WAKE_WORDS",
        "  hey   aria , Hey Aria , aria , ARIA , ,  ok aria",
    )
    s = _settings()
    # whitespace collapsed, lowercased, deduped, order preserved
    assert s.wake_words == ["hey aria", "aria", "ok aria"]


def test_wake_words_empty_falls_back_to_default(monkeypatch):
    monkeypatch.setenv("ARIA_WAKE_WORDS", "   ,  ,  ")
    s = _settings()
    assert s.wake_words == ["aria", "hey aria", "ok aria", "hi aria"]


def test_ambient_listen_default_env(monkeypatch):
    monkeypatch.setenv("ARIA_AMBIENT_LISTEN", "true")
    s = _settings()
    assert s.ambient_listen_default is True


def test_public_view_includes_wake_section():
    s = _settings()
    pv = s.public_view()
    assert "wake" in pv
    assert pv["wake"]["words"] == s.wake_words
    assert pv["wake"]["ambient_listen_default"] is False
    # public view must not leak secrets — sanity-check absence of api keys
    flat = repr(pv)
    assert "ollama_api_key" not in flat
    assert "elevenlabs_api_key" not in flat


def test_settings_validate_with_default_wake_words_no_warnings():
    s = _settings()
    # Wake-word changes should not introduce new validate() warnings under
    # default settings (other warnings about API keys may still appear).
    warnings = s.validate()
    for w in warnings:
        assert "wake" not in w.lower()
