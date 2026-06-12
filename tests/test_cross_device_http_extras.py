"""tests/test_cross_device_http_extras.py — HTTP routes for settings,
audit, conflict resolve, and view-mode guard.

Same harness pattern as ``test_cross_device_http_bridge.py``: bypass
sockets via ``CapturedHandler`` overriding ``_json_response``.
"""

from __future__ import annotations

import io
import json
from typing import Any

import anion_http_bridge as bridge
import pytest
from anion_cross_device_settings import CrossDeviceSettings
from anion_cross_device_timeline import CrossDeviceTimeline


class CapturedHandler(bridge.BridgeHandler):
    def __init__(self, path: str, body: bytes = b""):
        self.path = path
        self.headers = {"Content-Length": str(len(body))}
        self.rfile = io.BytesIO(body)
        self.captured: list[tuple[dict[str, Any], int]] = []

    def _json_response(self, data: Any, status: int = 200) -> None:  # type: ignore[override]
        self.captured.append((data, status))

    @property
    def last(self) -> tuple[dict[str, Any], int]:
        return self.captured[-1]


@pytest.fixture
def isolated_settings(tmp_path, monkeypatch):
    """Replace BridgeState's settings + timeline with tmp-path-rooted ones."""
    s = CrossDeviceSettings(path=str(tmp_path / "settings.json"))
    tl = CrossDeviceTimeline(db_path=str(tmp_path / "tl.db"))
    prev_s = bridge._state.cross_device_settings
    prev_tl = bridge._state.cross_device_timeline
    bridge._state.cross_device_settings = s
    bridge._state.cross_device_timeline = tl
    try:
        yield s, tl
    finally:
        bridge._state.cross_device_settings = prev_s
        bridge._state.cross_device_timeline = prev_tl
        tl.close()


# ── Settings GET / POST ─────────────────────────────────────────────────────


def test_get_settings_returns_defaults(isolated_settings):
    h = CapturedHandler("/api/cross_device/settings")
    h.do_GET()
    body, status = h.last
    assert status == 200
    assert body["ok"] is True
    assert body["data"]["local_only"] is False
    assert body["data"]["thread_sync_excluded"] == []


def test_post_local_only_persists(isolated_settings):
    s, _tl = isolated_settings
    h = CapturedHandler(
        "/api/cross_device/settings/local_only",
        body=json.dumps({"local_only": True}).encode(),
    )
    h.do_POST()
    body, _ = h.last
    assert body["ok"] is True
    assert body["data"]["local_only"] is True
    assert s.local_only is True


def test_post_local_only_drops_running_engine(isolated_settings, monkeypatch):
    """Switching local_only=True must stop and clear an existing engine."""

    class _StubEngine:
        def __init__(self):
            self.stopped = False

        def stop(self):
            self.stopped = True

    eng = _StubEngine()
    prev = bridge._state.cross_device_pair_engine
    bridge._state.cross_device_pair_engine = eng
    try:
        h = CapturedHandler(
            "/api/cross_device/settings/local_only",
            body=json.dumps({"local_only": True}).encode(),
        )
        h.do_POST()
        body, _ = h.last
        assert body["ok"] is True
        assert eng.stopped is True
        assert bridge._state.cross_device_pair_engine is None
    finally:
        bridge._state.cross_device_pair_engine = prev


def test_post_thread_sync_round_trip(isolated_settings):
    s, _tl = isolated_settings
    # Exclude
    h = CapturedHandler(
        "/api/cross_device/settings/thread_sync",
        body=json.dumps({"thread_id": "T1", "excluded": True}).encode(),
    )
    h.do_POST()
    body, _ = h.last
    assert body["ok"] is True
    assert "T1" in body["data"]["thread_sync_excluded"]
    assert s.is_thread_excluded("T1")
    # Include again
    h2 = CapturedHandler(
        "/api/cross_device/settings/thread_sync",
        body=json.dumps({"thread_id": "T1", "excluded": False}).encode(),
    )
    h2.do_POST()
    body, _ = h2.last
    assert body["ok"] is True
    assert "T1" not in body["data"]["thread_sync_excluded"]


def test_post_thread_sync_requires_thread_id(isolated_settings):
    h = CapturedHandler(
        "/api/cross_device/settings/thread_sync",
        body=json.dumps({"excluded": True}).encode(),
    )
    h.do_POST()
    body, _ = h.last
    assert body["ok"] is False


# ── Conflict resolve ────────────────────────────────────────────────────────


def test_post_conflict_resolve_merge(isolated_settings):
    body_in = {
        "thread_id": "thread-X",
        "pick": "merge",
        "local": {"files": ["a.py"], "actions": [], "workspace": "alpha"},
        "other": {"files": ["b.py"], "actions": [], "workspace": "beta"},
    }
    h = CapturedHandler(
        "/api/cross_device/conflict/resolve",
        body=json.dumps(body_in).encode(),
    )
    h.do_POST()
    body, _ = h.last
    assert body["ok"] is True
    files = body["data"]["descriptor"]["files"]
    assert sorted(files) == ["a.py", "b.py"]
    # Workspace conflict surfaced.
    assert any(c["field"] == "workspace" for c in body["data"]["conflicts"])


def test_post_conflict_resolve_pick_local_keeps_local(isolated_settings):
    body_in = {
        "pick": "local",
        "local": {"files": ["a.py"]},
        "other": {"files": ["b.py"]},
    }
    h = CapturedHandler(
        "/api/cross_device/conflict/resolve",
        body=json.dumps(body_in).encode(),
    )
    h.do_POST()
    body, _ = h.last
    assert body["data"]["descriptor"]["files"] == ["a.py"]


def test_post_conflict_resolve_invalid_pick_returns_error(isolated_settings):
    h = CapturedHandler(
        "/api/cross_device/conflict/resolve",
        body=json.dumps({"pick": "moonshot", "local": {}, "other": {}}).encode(),
    )
    h.do_POST()
    body, _ = h.last
    assert body["ok"] is False
    assert "pick" in body["error"]


# ── Audit ────────────────────────────────────────────────────────────────────


def test_get_audit_returns_timeline_events(isolated_settings):
    _s, tl = isolated_settings
    tl.record("peer.discovered", {"device_id": "p1", "device_name": "P1"})
    h = CapturedHandler("/api/cross_device/audit?limit=10")
    h.do_GET()
    body, _ = h.last
    assert body["ok"] is True
    kinds = [e["kind"] for e in body["data"]["events"]]
    assert "peer.discovered" in kinds


# ── Keys advertisement ──────────────────────────────────────────────────────


def test_get_keys_returns_public_key_when_keystore_present():
    h = CapturedHandler("/api/cross_device/keys")
    h.do_GET()
    body, _ = h.last
    assert body["ok"] is True
    # On this venv NaCl is installed, so we expect a real key.
    if bridge._state.cross_device_keystore and bridge._state.cross_device_keystore.available:
        assert body["data"]["available"] is True
        assert body["data"]["public_key"] is not None
        assert len(body["data"]["public_key"]) == 44


# ── View-mode guard ─────────────────────────────────────────────────────────


def test_view_mode_blocks_post_routes(monkeypatch):
    monkeypatch.setenv("ANION_VIEW_MODE", "readonly")
    h = CapturedHandler(
        "/api/cross_device/settings/local_only",
        body=json.dumps({"local_only": True}).encode(),
    )
    h.do_POST()
    body, status = h.last
    assert status == 403
    assert body["ok"] is False
    assert "read-only" in body["error"].lower()


def test_view_mode_does_not_affect_get(monkeypatch, isolated_settings):
    monkeypatch.setenv("ANION_VIEW_MODE", "readonly")
    h = CapturedHandler("/api/cross_device/settings")
    h.do_GET()
    body, _ = h.last
    assert body["ok"] is True


def test_view_html_endpoint_returns_html_body():
    """Make sure the static /view page is served when env unset."""
    # Bypass _serve_view_html's real socket write by capturing via a
    # subclass. We don't go through CapturedHandler since it doesn't
    # mock send_response.
    captured: list[bytes] = []

    class _H(bridge.BridgeHandler):
        def __init__(self, path: str):
            self.path = path
            self.headers = {"Content-Length": "0"}
            self.rfile = io.BytesIO(b"")
            self.wfile = io.BytesIO()
            self._headers_sent: list[tuple[str, str]] = []
            self._status_sent: int = 0

        def send_response(self, code, message=None):
            self._status_sent = code

        def send_header(self, k, v):
            self._headers_sent.append((k, v))

        def end_headers(self):
            pass

    h = _H("/view")
    h.do_GET()
    blob = h.wfile.getvalue()
    assert h._status_sent == 200
    assert b"<title>Anion" in blob
    assert b"/api/cross_device/peers" in blob
