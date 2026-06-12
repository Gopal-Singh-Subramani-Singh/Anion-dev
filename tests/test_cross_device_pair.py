"""tests/test_cross_device_pair.py — discovery + pair state machine.

Uses ``InMemoryDiscoveryTransport`` so no real sockets are touched. Two
linked transports model an Alice/Bob LAN pair. The clock and RNG are
injected so PIN values + TTLs are deterministic.
"""

from __future__ import annotations

import random

from anion_cross_device_pair import (
    HELLO_KIND,
    PAIR_ACK_KIND,
    PAIR_REQ_KIND,
    PAIR_STATE_CANCELLED,
    PAIR_STATE_EXPIRED,
    PAIR_STATE_PENDING,
    PAIR_STATE_REJECTED,
    PAIR_STATE_TRUSTED,
    PROTOCOL_MAGIC,
    CrossDevicePairEngine,
    InMemoryDiscoveryTransport,
    _generate_pin,
    _stable_fingerprint,
)

# ── Helpers ─────────────────────────────────────────────────────────────────


class _ManualClock:
    """Tick-controlled clock for deterministic TTL testing."""

    def __init__(self, start: float = 1_000_000.0):
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def _events_capture() -> tuple[list[tuple[str, dict]], callable]:
    captured: list[tuple[str, dict]] = []

    def _recorder(kind, payload):
        captured.append((kind, dict(payload)))

    return captured, _recorder


def _engine_pair(
    *, pair_ttl: float = 180.0, peer_ttl: float = 90.0
):
    """Build two linked engines (Alice ↔ Bob) sharing in-memory transports."""
    alice_clock = _ManualClock()
    bob_clock = _ManualClock()
    alice_tx = InMemoryDiscoveryTransport(address="10.0.0.2")
    bob_tx = InMemoryDiscoveryTransport(address="10.0.0.3")
    alice_tx.link(bob_tx)
    alice_events, alice_recorder = _events_capture()
    bob_events, bob_recorder = _events_capture()
    alice = CrossDevicePairEngine(
        device_id="alice-id",
        device_name="Alice",
        device_role="laptop",
        transport=alice_tx,
        clock=alice_clock,
        rng=random.Random(0xA11CE),
        timeline_recorder=alice_recorder,
        peer_ttl=peer_ttl,
        pair_ttl=pair_ttl,
    )
    bob = CrossDevicePairEngine(
        device_id="bob-id",
        device_name="Bob",
        device_role="desktop",
        transport=bob_tx,
        clock=bob_clock,
        rng=random.Random(0xB0B),
        timeline_recorder=bob_recorder,
        peer_ttl=peer_ttl,
        pair_ttl=pair_ttl,
    )
    return alice, bob, alice_events, bob_events, alice_clock, bob_clock


# ── Helpers / unit tests ────────────────────────────────────────────────────


def test_generate_pin_six_digits_with_leading_zeros():
    rng = random.Random(0)
    pins = [_generate_pin(rng) for _ in range(20)]
    for pin in pins:
        assert len(pin) == 6
        assert pin.isdigit()


def test_stable_fingerprint_short_and_uppercase():
    fp = _stable_fingerprint("ABCdef-12345-XYZ")
    assert len(fp) == 8
    assert fp.isupper()
    # Stable
    assert _stable_fingerprint("ABCdef-12345-XYZ") == fp
    # Non-empty fallback
    assert _stable_fingerprint("") == "00000000"


# ── Discovery ───────────────────────────────────────────────────────────────


def test_announce_once_emits_well_formed_hello_frame():
    tx = InMemoryDiscoveryTransport()
    eng = CrossDevicePairEngine(
        device_id="dev-1",
        device_name="anion-laptop",
        transport=tx,
        clock=_ManualClock(),
    )
    eng.announce_once()
    assert tx.sent, "announce_once should send a frame"
    frame = tx.sent[-1]
    assert frame["magic"] == PROTOCOL_MAGIC
    assert frame["kind"] == HELLO_KIND
    assert frame["device_id"] == "dev-1"
    assert frame["device_name"] == "anion-laptop"
    assert "fingerprint" in frame and len(frame["fingerprint"]) == 8


def test_hello_from_peer_registers_in_registry():
    alice, bob, *_ = _engine_pair()
    bob.announce_once()
    handled = alice.poll_once()
    assert handled == 1
    peers = alice.list_peers()
    assert len(peers) == 1
    assert peers[0]["device_id"] == "bob-id"
    assert peers[0]["device_name"] == "Bob"
    assert peers[0]["address"] == "10.0.0.3"
    assert peers[0]["trust_level"] == 0
    assert peers[0]["stale"] is False


def test_engine_ignores_its_own_hello_frames():
    tx = InMemoryDiscoveryTransport()
    # Self-loop: same transport on both ends
    tx.link(tx)
    eng = CrossDevicePairEngine(
        device_id="self-id", device_name="self", transport=tx,
        clock=_ManualClock(),
    )
    eng.announce_once()
    eng.poll_once()
    assert eng.list_peers() == []


def test_invalid_frames_are_rejected_silently():
    tx = InMemoryDiscoveryTransport()
    eng = CrossDevicePairEngine(
        device_id="alice-id", device_name="Alice", transport=tx,
        clock=_ManualClock(),
    )
    # Inject garbage
    tx._inbox.append(({"magic": "wrong", "kind": HELLO_KIND, "device_id": "x"}, "10.0.0.9"))
    tx._inbox.append(("not-a-dict", "10.0.0.9"))  # type: ignore[arg-type]
    tx._inbox.append(({"magic": PROTOCOL_MAGIC, "kind": HELLO_KIND, "device_id": ""}, "x"))
    eng.poll_once()
    assert eng.list_peers() == []


def test_peer_ttl_eviction_removes_stale_untrusted_only():
    alice, bob, *_, alice_clock, _ = _engine_pair(peer_ttl=10.0, pair_ttl=600.0)
    bob.announce_once()
    alice.poll_once()
    assert len(alice.list_peers()) == 1
    alice_clock.advance(20.0)  # exceed peer_ttl
    # Without include_stale they're filtered out;
    assert alice.list_peers() == []
    # And evict_stale physically deletes them from registry.
    alice.evict_stale()
    assert alice.list_peers(include_stale=True) == []


def test_goodbye_frame_immediately_drops_peer():
    alice, bob, *_ = _engine_pair()
    bob.announce_once()
    alice.poll_once()
    assert len(alice.list_peers()) == 1
    bob.stop()
    alice.poll_once()
    assert alice.list_peers() == []


# ── Pair state machine ──────────────────────────────────────────────────────


def test_initiate_pair_returns_pending_flow_and_emits_pair_req():
    alice, bob, alice_events, bob_events, *_ = _engine_pair()
    bob.announce_once(); alice.poll_once()
    res = alice.initiate_pair("bob-id")
    assert res["ok"] is True
    flow = res["data"]
    assert flow["state"] == PAIR_STATE_PENDING
    assert flow["direction"] == "outgoing"
    assert flow["pin"].isdigit() and len(flow["pin"]) == 6
    # Bob receives the request
    bob.poll_once()
    incoming = [f for f in bob.list_pairs() if f["direction"] == "incoming"]
    assert len(incoming) == 1
    assert incoming[0]["peer_id"] == "alice-id"
    # Both sides recorded a timeline event
    kinds_alice = [k for k, _ in alice_events]
    kinds_bob = [k for k, _ in bob_events]
    assert "pair.initiated" in kinds_alice
    assert "pair.incoming" in kinds_bob


def test_initiate_pair_unknown_peer_returns_error():
    alice, _bob, *_ = _engine_pair()
    res = alice.initiate_pair("ghost-id")
    assert res["ok"] is False
    assert res["error"] == "peer not discovered"


def test_initiate_pair_collapses_duplicate_pending_flows():
    alice, bob, *_ = _engine_pair()
    bob.announce_once(); alice.poll_once()
    first = alice.initiate_pair("bob-id")
    second = alice.initiate_pair("bob-id")
    assert first["ok"] is True
    assert second["ok"] is False
    assert "in progress" in second["error"]


def test_confirm_pair_with_correct_pin_marks_trusted_and_persists():
    class FakeDeviceEngine:
        def __init__(self):
            self.calls = []

            def set_trust_level(device_id, level):
                self.calls.append(("set_trust_level", device_id, level))
                return True

            self.set_trust_level = set_trust_level

            def untrust_device(device_id):
                self.calls.append(("untrust_device", device_id))
                return True

            self.untrust_device = untrust_device

    alice, bob, *_ = _engine_pair()
    bob.announce_once(); alice.poll_once()
    # Replace device engine post-construction for this test
    fake = FakeDeviceEngine()
    alice.device_engine = fake
    flow = alice.initiate_pair("bob-id")["data"]
    res = alice.confirm_pair(flow["pair_id"], flow["pin"])
    assert res["ok"] is True
    assert res["data"]["state"] == PAIR_STATE_TRUSTED
    # Peer record marked trusted
    peer = alice.get_peer("bob-id")
    assert peer["trust_level"] == 2
    # Persisted to device engine
    assert ("set_trust_level", "bob-id", 2) in fake.calls


def test_confirm_pair_with_wrong_pin_returns_rejected():
    alice, bob, *_ = _engine_pair()
    bob.announce_once(); alice.poll_once()
    flow = alice.initiate_pair("bob-id")["data"]
    res = alice.confirm_pair(flow["pair_id"], "999999")
    assert res["ok"] is False
    assert res["error"] == "pin mismatch"
    assert res["data"]["state"] == PAIR_STATE_REJECTED


def test_confirm_pair_after_ttl_returns_expired():
    alice, bob, *_, alice_clock, _ = _engine_pair(pair_ttl=30.0)
    bob.announce_once(); alice.poll_once()
    flow = alice.initiate_pair("bob-id")["data"]
    alice_clock.advance(120.0)
    res = alice.confirm_pair(flow["pair_id"], flow["pin"])
    assert res["ok"] is False
    assert res["error"] == "pin expired"
    assert res["data"]["state"] == PAIR_STATE_EXPIRED


def test_confirm_pair_unknown_id_returns_error():
    alice, *_ = _engine_pair()
    res = alice.confirm_pair("bogus", "000000")
    assert res["ok"] is False
    assert res["error"] == "unknown pair"


def test_confirm_pair_rejects_when_peer_fingerprint_changes():
    alice, bob, *_ = _engine_pair()
    bob.announce_once(); alice.poll_once()
    flow = alice.initiate_pair("bob-id")["data"]
    # Mutate Bob's fingerprint in alice's registry — simulates an attacker
    # taking over Bob's device id mid-handshake.
    peer = alice._peers["bob-id"]
    peer.fingerprint = "EVILEVIL"
    res = alice.confirm_pair(flow["pair_id"], flow["pin"])
    assert res["ok"] is False
    assert res["error"] == "fingerprint changed"
    assert res["data"]["state"] == PAIR_STATE_REJECTED


def test_cancel_pair_marks_cancelled_and_blocks_confirm():
    alice, bob, *_ = _engine_pair()
    bob.announce_once(); alice.poll_once()
    flow = alice.initiate_pair("bob-id")["data"]
    cancel = alice.cancel_pair(flow["pair_id"])
    assert cancel["ok"] is True
    assert cancel["data"]["state"] == PAIR_STATE_CANCELLED
    res = alice.confirm_pair(flow["pair_id"], flow["pin"])
    assert res["ok"] is False
    assert PAIR_STATE_CANCELLED in res["error"]


def test_pair_ack_from_peer_promotes_outgoing_flow_to_trusted():
    alice, bob, *_ = _engine_pair()
    bob.announce_once(); alice.poll_once()
    flow = alice.initiate_pair("bob-id")["data"]
    # Bob receives PAIR_REQ + responds with PAIR_ACK accepted
    bob.poll_once()
    incoming = [f for f in bob.list_pairs() if f["direction"] == "incoming"][0]
    # Send back ACK manually (simulating Bob's UI confirming).
    bob.transport.send(
        {
            "magic": PROTOCOL_MAGIC,
            "kind": PAIR_ACK_KIND,
            "device_id": "bob-id",
            "pair_id": flow["pair_id"],
            "target_id": "alice-id",
            "accepted": True,
            "ts": 0,
        }
    )
    alice.poll_once()
    after = alice.get_pair(flow["pair_id"])
    assert after["state"] == PAIR_STATE_TRUSTED
    assert alice.get_peer("bob-id")["trust_level"] == 2


def test_forget_peer_removes_from_registry_and_calls_untrust():
    class FakeDeviceEngine:
        def __init__(self):
            self.untrusted = []
            self.untrust_device = lambda did: self.untrusted.append(did) or True
            self.set_trust_level = lambda did, lvl: True

    fake = FakeDeviceEngine()
    alice, bob, *_ = _engine_pair()
    alice.device_engine = fake
    bob.announce_once(); alice.poll_once()
    assert alice.forget_peer("bob-id") is True
    assert alice.list_peers() == []
    assert fake.untrusted == ["bob-id"]
    # Forgetting an unknown peer is a no-op
    assert alice.forget_peer("nope") is False


def test_pair_expired_event_fired_during_poll():
    alice, bob, alice_events, *_, alice_clock, _ = _engine_pair(pair_ttl=10.0)
    bob.announce_once(); alice.poll_once()
    alice.initiate_pair("bob-id")
    alice_clock.advance(60.0)
    alice.poll_once()  # triggers _expire_pairs
    pairs = alice.list_pairs()
    assert pairs and pairs[0]["state"] == PAIR_STATE_EXPIRED
    kinds = [k for k, _ in alice_events]
    assert "pair.expired" in kinds


def test_list_peers_sorted_newest_first_and_marks_paired():
    alice, bob, *_ = _engine_pair()
    bob.announce_once()
    alice.poll_once()
    # Mark trusted manually to inspect serialisation
    alice._peers["bob-id"].trust_level = 2
    alice._peers["bob-id"].paired_at = 1234.0
    rows = alice.list_peers()
    assert rows[0]["trust_level"] == 2
    assert rows[0]["paired_at"] == 1234.0


def test_engine_without_transport_is_inert_but_safe():
    eng = CrossDevicePairEngine(
        device_id="dev", device_name="anion", transport=None,
        clock=_ManualClock(),
    )
    # All public APIs must be safe to call.
    assert eng.start() is False
    eng.announce_once()
    assert eng.poll_once() == 0
    assert eng.list_peers() == []
    assert eng.initiate_pair("ghost")["ok"] is False
    eng.stop()


def test_protocol_magic_change_is_compat_break_signal():
    # Peers using a different magic are silently dropped — this guards the
    # forward-compat story.
    alice, bob, *_ = _engine_pair()
    bob.transport.send({"magic": "ANION/2", "kind": HELLO_KIND, "device_id": "bob-id"})
    alice.poll_once()
    assert alice.list_peers() == []


def test_pair_req_for_other_device_is_ignored():
    alice, bob, *_ = _engine_pair()
    bob.transport.send(
        {
            "magic": PROTOCOL_MAGIC,
            "kind": PAIR_REQ_KIND,
            "device_id": "bob-id",
            "target_id": "someone-else",
            "pair_id": "pid",
        }
    )
    alice.poll_once()
    assert alice.list_pairs() == []
