"""tests/test_cross_device_http_bridge.py — route-level integration tests.

These tests exercise the actual ``BridgeHandler.do_GET`` / ``do_POST`` dispatch
for the new ``/api/cross_device/{...}`` endpoints. They bypass real sockets by
overriding ``_json_response`` to capture the response envelope. The pair engine
is replaced with one wired to ``InMemoryDiscoveryTransport`` so no network
traffic is generated and behaviour is fully deterministic.

Why integration tests on top of the engine tests?
------------------------------------------------
``tests/test_cross_device_pair.py`` already covers the engine state machine.
These tests are a different (smaller, focused) layer: they verify

  * The HTTP path → engine method dispatch is correct.
  * Query-string parsing for ``/api/cross_device/timeline`` works.
  * Error envelopes are well-formed when the engine returns ``ok: False``.
  * The lazy-init seam (``ensure_cross_device_pair_engine``) is honoured.

If the engine itself was rewritten, these tests should still pass — they only
care about the *wire* shape.
"""

from __future__ import annotations

import json
import random
from typing import Any
from urllib.parse import quote

import anion_http_bridge as bridge
import pytest
from anion_cross_device_pair import (
    CrossDevicePairEngine,
    InMemoryDiscoveryTransport,
)
from anion_cross_device_timeline import CrossDeviceTimeline

# ── Capture handler ─────────────────────────────────────────────────────────


class CapturedHandler(bridge.BridgeHandler):
    """Handler that records ``_json_response`` calls instead of writing.

    Constructed without invoking the socket-driven base ``__init__`` — we
    set the attributes the dispatch code reads.
    """

    def __init__(self, path: str, body: bytes = b""):
        # Skip BaseHTTPRequestHandler.__init__; we never touch the socket.
        self.path = path
        self.headers = {"Content-Length": str(len(body))}
        # rfile is read by do_POST via .read(content_length)
        import io
        self.rfile = io.BytesIO(body)
        self.captured: list[tuple[dict[str, Any], int]] = []

    # Skip the real socket write — record instead.
    def _json_response(self, data: Any, status: int = 200) -> None:  # type: ignore[override]
        self.captured.append((data, status))

    @property
    def last(self) -> tuple[dict[str, Any], int]:
        if not self.captured:
            raise AssertionError("handler did not call _json_response")
        return self.captured[-1]


# ── Fixture: replace the bridge's pair engine + timeline with controllable ones


@pytest.fixture
def wired_state(monkeypatch):
    """Install a deterministic in-memory engine + timeline into ``_state``.

    Yields ``(engine, timeline, peer_tx)`` where ``peer_tx`` is the linked
    "other-side" transport you can call ``.send(...)`` on to simulate
    incoming HELLO / PAIR_ACK frames.
    """
    timeline = CrossDeviceTimeline(db_path=":memory:")
    self_tx = InMemoryDiscoveryTransport(address="10.0.0.2")
    peer_tx = InMemoryDiscoveryTransport(address="10.0.0.3")
    self_tx.link(peer_tx)
    engine = CrossDevicePairEngine(
        device_id="bridge-test-id",
        device_name="bridge-test",
        device_role="laptop",
        transport=self_tx,
        timeline_recorder=timeline.make_recorder(),
        rng=random.Random(42),
    )

    prev_engine = bridge._state.cross_device_pair_engine
    prev_timeline = bridge._state.cross_device_timeline
    bridge._state.cross_device_pair_engine = engine
    bridge._state.cross_device_timeline = timeline

    # Also bypass the lazy ensure to return our preinstalled engine.
    monkeypatch.setattr(
        bridge._state,
        "ensure_cross_device_pair_engine",
        lambda: bridge._state.cross_device_pair_engine,
    )

    try:
        yield engine, timeline, peer_tx
    finally:
        bridge._state.cross_device_pair_engine = prev_engine
        bridge._state.cross_device_timeline = prev_timeline
        try:
            timeline.close()
        except Exception:
            pass


# ── GET routes ───────────────────────────────────────────────────────────────


def test_get_peers_returns_self_and_empty_peers_initially(wired_state):
    h = CapturedHandler("/api/cross_device/peers")
    h.do_GET()
    body, status = h.last
    assert status == 200
    assert body["ok"] is True
    data = body["data"]
    assert data["peers"] == []
    assert data["running"] is False
    assert data["self"]["device_id"] == "bridge-test-id"
    assert data["self"]["device_name"] == "bridge-test"
    assert data["self"]["fingerprint"]
    assert data["self"]["port"] > 0


def test_get_peers_surfaces_discovered_peers(wired_state):
    engine, _tl, peer_tx = wired_state
    # Simulate a HELLO from another device on the LAN.
    from anion_cross_device_pair import (
        HELLO_KIND,
        PROTOCOL_MAGIC,
    )
    peer_tx.send(
        {
            "magic": PROTOCOL_MAGIC,
            "kind": HELLO_KIND,
            "device_id": "remote-laptop",
            "device_name": "Remote",
            "device_role": "laptop",
            "fingerprint": "REM00000",
            "port": engine.port,
            "ts": 0.0,
        }
    )
    # The GET handler calls poll_once() so the peer becomes visible without
    # the discovery loop being started.
    h = CapturedHandler("/api/cross_device/peers")
    h.do_GET()
    body, _ = h.last
    peers = body["data"]["peers"]
    assert len(peers) == 1
    assert peers[0]["device_id"] == "remote-laptop"
    assert peers[0]["trust_level"] == 0


def test_get_pairs_initially_empty(wired_state):
    h = CapturedHandler("/api/cross_device/pairs")
    h.do_GET()
    body, _ = h.last
    assert body["ok"] is True
    assert body["data"] == {"pairs": []}


def test_get_timeline_returns_stats_envelope_when_empty(wired_state):
    h = CapturedHandler("/api/cross_device/timeline")
    h.do_GET()
    body, _ = h.last
    assert body["ok"] is True
    assert body["data"]["events"] == []
    assert body["data"]["stats"]["count"] == 0
    assert body["data"]["stats"]["healthy"] is True


def test_get_timeline_query_string_filters_pass_through(wired_state):
    _eng, tl, _peer = wired_state
    tl.record("peer.discovered", {"device_id": "alpha"})
    tl.record("peer.discovered", {"device_id": "beta"})
    tl.record("pair.trusted", {"device_id": "alpha"})
    # Filter by peer
    h = CapturedHandler(f"/api/cross_device/timeline?peer={quote('alpha')}&limit=10")
    h.do_GET()
    body, _ = h.last
    events = body["data"]["events"]
    assert len(events) == 2
    assert all(e["peer_id"] == "alpha" for e in events)
    # Filter by kind
    h = CapturedHandler("/api/cross_device/timeline?kind=pair.trusted")
    h.do_GET()
    body, _ = h.last
    kinds = [e["kind"] for e in body["data"]["events"]]
    assert kinds == ["pair.trusted"]


# ── POST routes ──────────────────────────────────────────────────────────────


def test_post_discover_announce_sends_a_frame(wired_state):
    engine, _tl, _peer = wired_state
    pre = len(engine.transport.sent)
    h = CapturedHandler("/api/cross_device/discover/announce", body=b"{}")
    h.do_POST()
    body, _ = h.last
    assert body["ok"] is True
    assert body["data"]["announced"] is True
    assert len(engine.transport.sent) == pre + 1


def test_post_pair_initiate_requires_peer_id(wired_state):
    h = CapturedHandler(
        "/api/cross_device/pair/initiate",
        body=json.dumps({"peer_id": ""}).encode(),
    )
    h.do_POST()
    body, _ = h.last
    assert body["ok"] is False
    assert body["error"] == "peer_id required"


def test_post_pair_initiate_unknown_peer_returns_engine_error(wired_state):
    h = CapturedHandler(
        "/api/cross_device/pair/initiate",
        body=json.dumps({"peer_id": "ghost"}).encode(),
    )
    h.do_POST()
    body, _ = h.last
    assert body["ok"] is False
    assert body["error"] == "peer not discovered"


def test_post_pair_initiate_then_confirm_full_round_trip(wired_state):
    engine, _tl, peer_tx = wired_state
    # Inject a peer first
    from anion_cross_device_pair import HELLO_KIND, PROTOCOL_MAGIC
    peer_tx.send(
        {
            "magic": PROTOCOL_MAGIC,
            "kind": HELLO_KIND,
            "device_id": "remote-laptop",
            "device_name": "Remote",
            "device_role": "laptop",
            "fingerprint": "REM00000",
            "port": engine.port,
            "ts": 0.0,
        }
    )
    engine.poll_once()

    # Initiate pair
    h = CapturedHandler(
        "/api/cross_device/pair/initiate",
        body=json.dumps({"peer_id": "remote-laptop"}).encode(),
    )
    h.do_POST()
    body, _ = h.last
    assert body["ok"] is True
    flow = body["data"]
    pair_id, pin = flow["pair_id"], flow["pin"]

    # Confirm with correct pin
    h2 = CapturedHandler(
        "/api/cross_device/pair/confirm",
        body=json.dumps({"pair_id": pair_id, "pin": pin}).encode(),
    )
    h2.do_POST()
    body, _ = h2.last
    assert body["ok"] is True
    assert body["data"]["state"] == "trusted"

    # Pairs route now lists the trusted flow
    h3 = CapturedHandler("/api/cross_device/pairs")
    h3.do_GET()
    body, _ = h3.last
    pairs = body["data"]["pairs"]
    assert any(p["state"] == "trusted" for p in pairs)


def test_post_pair_confirm_rejects_wrong_pin(wired_state):
    engine, _tl, peer_tx = wired_state
    from anion_cross_device_pair import HELLO_KIND, PROTOCOL_MAGIC
    peer_tx.send(
        {
            "magic": PROTOCOL_MAGIC, "kind": HELLO_KIND,
            "device_id": "p1", "device_name": "P1",
            "device_role": "desktop", "fingerprint": "P1000000",
            "port": engine.port, "ts": 0.0,
        }
    )
    engine.poll_once()
    h = CapturedHandler(
        "/api/cross_device/pair/initiate",
        body=json.dumps({"peer_id": "p1"}).encode(),
    )
    h.do_POST()
    flow = h.last[0]["data"]
    h2 = CapturedHandler(
        "/api/cross_device/pair/confirm",
        body=json.dumps({"pair_id": flow["pair_id"], "pin": "000000"}).encode(),
    )
    h2.do_POST()
    body, _ = h2.last
    assert body["ok"] is False
    assert body["error"] == "pin mismatch"


def test_post_pair_confirm_requires_both_pair_id_and_pin(wired_state):
    h = CapturedHandler(
        "/api/cross_device/pair/confirm",
        body=json.dumps({"pair_id": "x"}).encode(),
    )
    h.do_POST()
    body, _ = h.last
    assert body["ok"] is False
    assert "pair_id and pin required" in body["error"]


def test_post_pair_cancel_terminates_pending_flow(wired_state):
    engine, _tl, peer_tx = wired_state
    from anion_cross_device_pair import HELLO_KIND, PROTOCOL_MAGIC
    peer_tx.send(
        {
            "magic": PROTOCOL_MAGIC, "kind": HELLO_KIND,
            "device_id": "x", "device_name": "X",
            "device_role": "desktop", "fingerprint": "X0000000",
            "port": engine.port, "ts": 0.0,
        }
    )
    engine.poll_once()
    h = CapturedHandler(
        "/api/cross_device/pair/initiate",
        body=json.dumps({"peer_id": "x"}).encode(),
    )
    h.do_POST()
    flow = h.last[0]["data"]
    h2 = CapturedHandler(
        "/api/cross_device/pair/cancel",
        body=json.dumps({"pair_id": flow["pair_id"]}).encode(),
    )
    h2.do_POST()
    body, _ = h2.last
    assert body["ok"] is True
    assert body["data"]["state"] == "cancelled"


def test_post_peer_forget_removes_known_peer(wired_state):
    engine, _tl, peer_tx = wired_state
    from anion_cross_device_pair import HELLO_KIND, PROTOCOL_MAGIC
    peer_tx.send(
        {
            "magic": PROTOCOL_MAGIC, "kind": HELLO_KIND,
            "device_id": "y", "device_name": "Y",
            "device_role": "desktop", "fingerprint": "Y0000000",
            "port": engine.port, "ts": 0.0,
        }
    )
    engine.poll_once()
    assert engine.list_peers()  # sanity
    h = CapturedHandler(
        "/api/cross_device/peer/forget",
        body=json.dumps({"peer_id": "y"}).encode(),
    )
    h.do_POST()
    body, _ = h.last
    assert body["ok"] is True
    assert engine.list_peers() == []


def test_post_peer_forget_unknown_returns_ok_false(wired_state):
    h = CapturedHandler(
        "/api/cross_device/peer/forget",
        body=json.dumps({"peer_id": "ghost"}).encode(),
    )
    h.do_POST()
    body, _ = h.last
    assert body["ok"] is False  # forget_peer returns False for unknown
    assert body["data"]["peer_id"] == "ghost"


def test_post_discover_stop_is_safe_when_engine_idle(wired_state):
    # Engine is set but never .start()'d in this fixture.
    h = CapturedHandler("/api/cross_device/discover/stop", body=b"{}")
    h.do_POST()
    body, _ = h.last
    assert body["ok"] is True
    assert body["data"]["running"] is False


# ── Lazy-init / unavailability path ──────────────────────────────────────────


def test_unavailable_pair_engine_surfaces_clean_envelopes(monkeypatch):
    """When ensure_cross_device_pair_engine returns None, every route must
    still respond without raising and emit a clear error."""
    monkeypatch.setattr(
        bridge._state, "ensure_cross_device_pair_engine", lambda: None
    )
    # Stash the existing engine; we want None to propagate into POST handlers
    # too.
    prev_engine = bridge._state.cross_device_pair_engine
    bridge._state.cross_device_pair_engine = None
    try:
        for path, body in [
            ("/api/cross_device/discover/start", b"{}"),
            ("/api/cross_device/discover/announce", b"{}"),
            ("/api/cross_device/pair/initiate", b'{"peer_id":"a"}'),
            ("/api/cross_device/pair/confirm", b'{"pair_id":"a","pin":"123456"}'),
            ("/api/cross_device/pair/cancel", b'{"pair_id":"a"}'),
            ("/api/cross_device/peer/forget", b'{"peer_id":"a"}'),
        ]:
            h = CapturedHandler(path, body=body)
            h.do_POST()
            body_resp, _ = h.last
            assert body_resp["ok"] is False
            assert "unavailable" in body_resp["error"]

        # GETs should degrade to safe empty data, not 500.
        h = CapturedHandler("/api/cross_device/peers")
        h.do_GET()
        body_resp, _ = h.last
        assert body_resp["ok"] is True
        assert body_resp["data"]["peers"] == []
        assert body_resp["data"]["running"] is False
    finally:
        bridge._state.cross_device_pair_engine = prev_engine
