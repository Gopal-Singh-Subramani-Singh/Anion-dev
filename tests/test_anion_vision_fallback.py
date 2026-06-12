"""Tests for anion_vision.py routing (remote primary, local fallback)."""
from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

ROOT = Path(__file__).resolve().parents[1]
SYSTEM = ROOT / "system"
if str(SYSTEM) not in sys.path:
    sys.path.insert(0, str(SYSTEM))


@pytest.fixture(autouse=True)
def _patch_capture(monkeypatch):
    """Avoid real screen capture in every test."""
    from anion_ui_qt import anion_vision
    monkeypatch.setattr(anion_vision, "capture_screen_base64", lambda: "FAKEB64")
    yield


# ── default routing: remote first ──────────────────────────────────────


def test_default_uses_remote_first():
    """By default, ollamafreeapi is the primary route."""
    from anion_ui_qt import anion_vision
    with patch.object(anion_vision, "_ask_remote", return_value="remote answer") as m_remote, \
         patch.object(anion_vision, "_ask_local", side_effect=AssertionError("must not call")), \
         patch.object(anion_vision, "_ALLOW_REMOTE", True), \
         patch.object(anion_vision, "_LOCAL_FIRST", False):
        out = anion_vision.ask_vision_api("hi")
    assert out == "remote answer"
    assert m_remote.called


def test_falls_back_to_local_when_remote_fails():
    from anion_ui_qt import anion_vision
    with patch.object(anion_vision, "_ask_remote", side_effect=RuntimeError("all servers down")), \
         patch.object(anion_vision, "_ask_local", return_value="local answer") as m_local, \
         patch.object(anion_vision, "_ALLOW_REMOTE", True), \
         patch.object(anion_vision, "_LOCAL_FIRST", False):
        out = anion_vision.ask_vision_api("hi")
    assert out == "local answer"
    assert m_local.called


def test_falls_back_to_local_when_remote_returns_empty():
    from anion_ui_qt import anion_vision
    with patch.object(anion_vision, "_ask_remote", return_value=""), \
         patch.object(anion_vision, "_ask_local", return_value="local answer"), \
         patch.object(anion_vision, "_ALLOW_REMOTE", True), \
         patch.object(anion_vision, "_LOCAL_FIRST", False):
        out = anion_vision.ask_vision_api("hi")
    assert out == "local answer"


# ── opt-in privacy-first ───────────────────────────────────────────────


def test_local_first_mode_calls_local_before_remote():
    from anion_ui_qt import anion_vision
    call_order = []
    with patch.object(anion_vision, "_ask_local", side_effect=lambda *a, **k: (call_order.append("local") or "")), \
         patch.object(anion_vision, "_ask_remote", side_effect=lambda *a, **k: (call_order.append("remote") or "remote answer")), \
         patch.object(anion_vision, "_ALLOW_REMOTE", True), \
         patch.object(anion_vision, "_LOCAL_FIRST", True):
        out = anion_vision.ask_vision_api("hi")
    assert call_order[0] == "local"
    assert "remote answer" in out


# ── remote disabled ────────────────────────────────────────────────────


def test_remote_disabled_falls_back_to_local_only():
    from anion_ui_qt import anion_vision
    with patch.object(anion_vision, "_ask_remote", side_effect=AssertionError("must not call")), \
         patch.object(anion_vision, "_ask_local", return_value="local answer") as m_local, \
         patch.object(anion_vision, "_ALLOW_REMOTE", False), \
         patch.object(anion_vision, "_LOCAL_FIRST", False):
        out = anion_vision.ask_vision_api("hi")
    assert out == "local answer"
    assert m_local.called


# ── error handling ─────────────────────────────────────────────────────


def test_both_routes_fail_returns_combined_error():
    import urllib.error

    from anion_ui_qt import anion_vision
    err_remote = RuntimeError("all servers down")
    err_local = urllib.error.URLError("connection refused")
    with patch.object(anion_vision, "_ask_remote", side_effect=err_remote), \
         patch.object(anion_vision, "_ask_local", side_effect=err_local), \
         patch.object(anion_vision, "_ALLOW_REMOTE", True), \
         patch.object(anion_vision, "_LOCAL_FIRST", False):
        out = anion_vision.ask_vision_api("hi")
    assert out.startswith("[Vision API Error]")
    assert "remote" in out
    assert "local" in out


def test_capture_failure_is_reported_clearly(monkeypatch):
    from anion_ui_qt import anion_vision

    def boom():
        raise RuntimeError("XGetImage failed")

    monkeypatch.setattr(anion_vision, "capture_screen_base64", boom)
    out = anion_vision.ask_vision_api("hi")
    assert out.startswith("[Vision API Error]")
    assert "Screen capture failed" in out


# ── _ask_remote internals ──────────────────────────────────────────────


def test_remote_helper_uses_image_payload():
    """_ask_remote should pass images=[b64] to the underlying ollama Client."""
    from anion_ui_qt import anion_vision

    fake_servers = [{"url": "http://server-a:11434"}]

    fake_client = MagicMock()
    fake_client.generate.return_value = {"response": "remote vision answer"}

    fake_api = MagicMock()
    fake_api.get_model_servers.return_value = fake_servers

    fake_ollamafreeapi_mod = MagicMock()
    fake_ollamafreeapi_mod.OllamaFreeAPI.return_value = fake_api

    fake_ollama_mod = MagicMock()
    fake_ollama_mod.Client.return_value = fake_client

    with patch.dict(sys.modules, {
        "ollamafreeapi": fake_ollamafreeapi_mod,
        "ollama": fake_ollama_mod,
    }):
        out = anion_vision._ask_remote("describe this", "FAKEB64")

    assert out == "remote vision answer"
    fake_client.generate.assert_called_once()
    call_kwargs = fake_client.generate.call_args.kwargs
    assert call_kwargs.get("images") == ["FAKEB64"]
    assert call_kwargs.get("model") == anion_vision._REMOTE_MODEL


def test_remote_helper_tries_next_server_on_failure():
    from anion_ui_qt import anion_vision

    fake_servers = [
        {"url": "http://broken-a:11434"},
        {"url": "http://working-b:11434"},
    ]

    def fake_client_factory(host=None):
        cli = MagicMock()
        if host == "http://broken-a:11434":
            cli.generate.side_effect = RuntimeError("boom")
        else:
            cli.generate.return_value = {"response": "got it"}
        return cli

    fake_api = MagicMock()
    fake_api.get_model_servers.return_value = fake_servers

    fake_ollamafreeapi_mod = MagicMock()
    fake_ollamafreeapi_mod.OllamaFreeAPI.return_value = fake_api

    fake_ollama_mod = MagicMock()
    fake_ollama_mod.Client.side_effect = fake_client_factory

    with patch.dict(sys.modules, {
        "ollamafreeapi": fake_ollamafreeapi_mod,
        "ollama": fake_ollama_mod,
    }):
        out = anion_vision._ask_remote("q", "B")

    assert out == "got it"


def test_remote_helper_raises_when_all_servers_fail():
    from anion_ui_qt import anion_vision

    fake_servers = [{"url": "http://broken-a:11434"}, {"url": "http://broken-b:11434"}]

    def fake_client_factory(host=None):
        cli = MagicMock()
        cli.generate.side_effect = RuntimeError("dead")
        return cli

    fake_api = MagicMock()
    fake_api.get_model_servers.return_value = fake_servers

    fake_ollamafreeapi_mod = MagicMock()
    fake_ollamafreeapi_mod.OllamaFreeAPI.return_value = fake_api

    fake_ollama_mod = MagicMock()
    fake_ollama_mod.Client.side_effect = fake_client_factory

    with patch.dict(sys.modules, {
        "ollamafreeapi": fake_ollamafreeapi_mod,
        "ollama": fake_ollama_mod,
    }):
        with pytest.raises(RuntimeError, match="All ollamafreeapi servers failed"):
            anion_vision._ask_remote("q", "B")
