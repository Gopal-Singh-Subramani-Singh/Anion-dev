"""tests/test_cross_device_crypto.py — KeyStore + encrypt_frame round-trip."""

from __future__ import annotations

import base64
import random

import pytest
from anion_cross_device_crypto import (
    ENC_KIND,
    NACL_AVAILABLE,
    KeyStore,
    decrypt_frame,
    encrypt_frame,
)
from anion_cross_device_pair import (
    HELLO_KIND,
    PAIR_REQ_KIND,
    PAIR_STATE_TRUSTED,
    PROTOCOL_MAGIC,
    CrossDevicePairEngine,
    InMemoryDiscoveryTransport,
)

# Skip the entire file if NaCl isn't available — the crypto tests are
# meaningless without it.
pytestmark = pytest.mark.skipif(
    not NACL_AVAILABLE, reason="nacl (PyNaCl) not installed"
)


def _ks(tmp_path, name: str = "kp") -> KeyStore:
    """Build a KeyStore rooted in the given test tmp_path."""
    return KeyStore(key_dir=str(tmp_path / name))


def test_keystore_persists_across_instances(tmp_path):
    ks1 = _ks(tmp_path)
    pk = ks1.public_key_b64
    assert pk is not None
    ks2 = _ks(tmp_path)
    assert ks2.public_key_b64 == pk  # same bytes loaded back


def test_public_key_is_44_b64_chars(tmp_path):
    ks = _ks(tmp_path)
    pk = ks.public_key_b64
    assert pk and len(pk) == 44
    assert len(base64.b64decode(pk)) == 32


def test_remember_peer_pubkey_idempotent(tmp_path):
    alice = _ks(tmp_path, "alice")
    bob = _ks(tmp_path, "bob")
    assert alice.remember_peer_pubkey("bob-id", bob.public_key_b64) is True
    # Same key again — fine.
    assert alice.remember_peer_pubkey("bob-id", bob.public_key_b64) is True


def test_remember_peer_pubkey_rejects_conflict(tmp_path):
    alice = _ks(tmp_path, "alice")
    bob = _ks(tmp_path, "bob")
    eve = _ks(tmp_path, "eve")
    alice.remember_peer_pubkey("bob-id", bob.public_key_b64)
    # Different key for the same peer is rejected as MITM signal.
    assert alice.remember_peer_pubkey("bob-id", eve.public_key_b64) is False


def test_remember_peer_pubkey_rejects_garbage(tmp_path):
    ks = _ks(tmp_path)
    assert ks.remember_peer_pubkey("p", "not-base64!!!!") is False
    assert ks.remember_peer_pubkey("p", "") is False
    assert ks.remember_peer_pubkey("", ks.public_key_b64) is False


def test_encrypt_decrypt_round_trip(tmp_path):
    alice = _ks(tmp_path, "alice")
    bob = _ks(tmp_path, "bob")
    alice.remember_peer_pubkey("bob-id", bob.public_key_b64)
    bob.remember_peer_pubkey("alice-id", alice.public_key_b64)
    payload = b"the quick brown fox"
    nonce, ct = alice.encrypt_for("bob-id", payload)
    plain = bob.decrypt_from("alice-id", nonce, ct)
    assert plain == payload


def test_decrypt_rejects_tampered_ciphertext(tmp_path):
    alice = _ks(tmp_path, "alice")
    bob = _ks(tmp_path, "bob")
    alice.remember_peer_pubkey("bob-id", bob.public_key_b64)
    bob.remember_peer_pubkey("alice-id", alice.public_key_b64)
    nonce, ct = alice.encrypt_for("bob-id", b"hello")
    flipped = bytes([ct[0] ^ 0x01]) + ct[1:]
    plain = bob.decrypt_from("alice-id", nonce, flipped)
    assert plain is None


def test_encrypt_for_unknown_peer_returns_none(tmp_path):
    alice = _ks(tmp_path, "alice")
    assert alice.encrypt_for("ghost", b"hi") is None


def test_forget_peer_drops_pubkey(tmp_path):
    alice = _ks(tmp_path, "alice")
    bob = _ks(tmp_path, "bob")
    alice.remember_peer_pubkey("bob-id", bob.public_key_b64)
    alice.forget_peer("bob-id")
    assert alice.has_peer_pubkey("bob-id") is False


# ── Frame helpers ────────────────────────────────────────────────────────────


def test_encrypt_frame_returns_envelope_and_round_trips(tmp_path):
    alice = _ks(tmp_path, "alice")
    bob = _ks(tmp_path, "bob")
    alice.remember_peer_pubkey("bob-id", bob.public_key_b64)
    bob.remember_peer_pubkey("alice-id", alice.public_key_b64)
    inner = {
        "magic": PROTOCOL_MAGIC,
        "kind": PAIR_REQ_KIND,
        "device_id": "alice-id",
        "pair_id": "abc",
        "target_id": "bob-id",
    }
    envelope = encrypt_frame(alice, "bob-id", inner)
    assert envelope is not None
    assert envelope["kind"] == ENC_KIND
    assert envelope["sender_id"] == "alice-id"
    # Bob decrypts.
    decrypted = decrypt_frame(bob, envelope)
    assert decrypted == inner


def test_encrypt_frame_returns_none_when_pubkey_unknown(tmp_path):
    alice = _ks(tmp_path)
    inner = {"magic": PROTOCOL_MAGIC, "kind": HELLO_KIND, "device_id": "x"}
    assert encrypt_frame(alice, "ghost", inner) is None


def test_decrypt_frame_rejects_non_envelope(tmp_path):
    ks = _ks(tmp_path)
    assert decrypt_frame(ks, {"kind": "HELLO"}) is None
    assert decrypt_frame(ks, "not a dict") is None  # type: ignore[arg-type]
    assert decrypt_frame(ks, {"kind": "ENC"}) is None  # missing fields


# ── Engine integration ──────────────────────────────────────────────────────


def _engine_pair_with_keys(tmp_path):
    """Build alice/bob engines, each with their own KeyStore wired in."""
    alice_tx = InMemoryDiscoveryTransport(address="10.0.0.2")
    bob_tx = InMemoryDiscoveryTransport(address="10.0.0.3")
    alice_tx.link(bob_tx)

    alice_ks = _ks(tmp_path, "alice")
    bob_ks = _ks(tmp_path, "bob")

    alice = CrossDevicePairEngine(
        device_id="alice-id", device_name="Alice",
        device_role="laptop", transport=alice_tx,
        rng=random.Random(11), keystore=alice_ks,
    )
    bob = CrossDevicePairEngine(
        device_id="bob-id", device_name="Bob",
        device_role="desktop", transport=bob_tx,
        rng=random.Random(13), keystore=bob_ks,
    )
    return alice, bob, alice_ks, bob_ks


def test_hello_advertises_pubkey_when_keystore_present(tmp_path):
    alice, bob, _ak, _bk = _engine_pair_with_keys(tmp_path)
    alice.announce_once()
    sent = alice.transport.sent[-1]
    assert "pubkey" in sent
    assert len(sent["pubkey"]) == 44


def test_hello_does_not_carry_pubkey_when_no_keystore():
    tx = InMemoryDiscoveryTransport()
    eng = CrossDevicePairEngine(
        device_id="x", device_name="X", transport=tx,
    )
    eng.announce_once()
    assert "pubkey" not in tx.sent[-1]


def test_pair_req_is_encrypted_when_pubkeys_exchanged(tmp_path):
    alice, bob, _, _ = _engine_pair_with_keys(tmp_path)
    # Exchange HELLOs so each side has the other's pubkey.
    alice.announce_once(); bob.announce_once()
    alice.poll_once(); bob.poll_once()
    # Initiate; the next outgoing frame from alice should be ENC envelope.
    pre = len(alice.transport.sent)
    alice.initiate_pair("bob-id")
    new_frames = alice.transport.sent[pre:]
    assert any(f.get("kind") == ENC_KIND for f in new_frames)
    # Bob still receives and processes the inner PAIR_REQ.
    bob.poll_once()
    incoming = [f for f in bob.list_pairs() if f["direction"] == "incoming"]
    assert incoming and incoming[0]["peer_id"] == "alice-id"


def test_pair_round_trip_works_with_encryption(tmp_path):
    alice, bob, _, _ = _engine_pair_with_keys(tmp_path)
    alice.announce_once(); bob.announce_once()
    alice.poll_once(); bob.poll_once()
    flow = alice.initiate_pair("bob-id")["data"]
    res = alice.confirm_pair(flow["pair_id"], flow["pin"])
    assert res["ok"] is True
    assert res["data"]["state"] == PAIR_STATE_TRUSTED


def test_pair_works_in_plaintext_when_one_side_has_no_keystore(tmp_path):
    """An old peer (no keystore) and a new peer (keystore) must still pair —
    the new peer falls back to plaintext for the unkeyed peer."""
    alice_tx = InMemoryDiscoveryTransport(address="10.0.0.2")
    bob_tx = InMemoryDiscoveryTransport(address="10.0.0.3")
    alice_tx.link(bob_tx)
    alice_ks = _ks(tmp_path, "alice")
    alice = CrossDevicePairEngine(
        device_id="alice", device_name="A", transport=alice_tx,
        rng=random.Random(1), keystore=alice_ks,
    )
    bob = CrossDevicePairEngine(  # no keystore — old peer
        device_id="bob", device_name="B", transport=bob_tx,
        rng=random.Random(2),
    )
    alice.announce_once(); bob.announce_once()
    alice.poll_once(); bob.poll_once()
    flow = alice.initiate_pair("bob")["data"]
    # alice has no pubkey for bob → frame must be plaintext PAIR_REQ
    last = alice.transport.sent[-1]
    assert last.get("kind") == PAIR_REQ_KIND
    bob.poll_once()
    res = alice.confirm_pair(flow["pair_id"], flow["pin"])
    assert res["ok"] is True


def test_decrypt_failed_event_recorded_on_garbage_envelope(tmp_path):
    alice, bob, _, _ = _engine_pair_with_keys(tmp_path)
    captured = []
    alice.timeline_recorder = lambda k, p: captured.append((k, p))
    # Send a malformed ENC envelope claiming to be from bob.
    alice.transport._inbox.append((
        {
            "magic": PROTOCOL_MAGIC, "kind": ENC_KIND,
            "sender_id": "bob-id",
            "nonce": base64.b64encode(b"\x00" * 24).decode("ascii"),
            "ct": base64.b64encode(b"\x00" * 32).decode("ascii"),
        },
        "10.0.0.3",
    ))
    alice.poll_once()
    kinds = [k for k, _ in captured]
    assert "frame.decrypt_failed" in kinds
