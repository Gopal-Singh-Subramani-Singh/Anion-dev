"""tests/test_anion_cross_device_dataplane.py — Tier 1, Step 6: data plane."""

from __future__ import annotations

import sqlite3
import time

import pytest
from anion_cross_device_crypto import NACL_AVAILABLE, KeyStore
from anion_cross_device_dataplane import (
    STATE_KIND,
    DataPlane,
    build_state_envelope,
    verify_envelope,
)
from assistant.cross_device import CrossDeviceEngine

pytestmark = pytest.mark.skipif(not NACL_AVAILABLE, reason="nacl (PyNaCl) not installed")


def _engine(tmp_path, name, device_id):
    conn = sqlite3.connect(str(tmp_path / f"{name}.db"))
    eng = CrossDeviceEngine(conn)
    eng.device_id = device_id  # pin identity for the test
    return eng


def _paired(tmp_path):
    """Two keystores that know each other's pubkeys (post-pairing)."""
    a = KeyStore(key_dir=str(tmp_path / "a_keys"))
    b = KeyStore(key_dir=str(tmp_path / "b_keys"))
    a.remember_peer_pubkey("dev-b", b.public_key_b64)
    b.remember_peer_pubkey("dev-a", a.public_key_b64)
    return a, b


# ── Envelope basics (no crypto) ─────────────────────────────────────


def test_envelope_checksum_roundtrips():
    env = build_state_envelope("dev-a", [{"thread_id": "t1", "device_id": "dev-a",
                                           "last_active": 1.0, "files": ["x.py"]}])
    assert env["kind"] == STATE_KIND
    assert verify_envelope(env) is True


def test_envelope_tamper_detected():
    env = build_state_envelope("dev-a", [{"thread_id": "t1", "device_id": "dev-a",
                                          "last_active": 1.0}])
    env["items"][0]["thread_id"] = "tampered"
    assert verify_envelope(env) is False


# ── Real encrypted A -> B transfer ──────────────────────────────────


def test_state_actually_transfers_over_encrypted_channel(tmp_path):
    a_ks, b_ks = _paired(tmp_path)
    a = _engine(tmp_path, "a", "dev-a")
    b = _engine(tmp_path, "b", "dev-b")

    # A has thread activity; B has none for that thread/device.
    a.record_thread_activity("thread-1", {"files": ["auth.py"], "confidence": 0.9,
                                          "workspace": "proj"})
    assert b.get_thread_activity("thread-1") == []

    dp_a = DataPlane(a, a_ks, device_id="dev-a")
    dp_b = DataPlane(b, b_ks, device_id="dev-b")

    frame = dp_a.push_frame("dev-b")
    assert frame is not None and frame["kind"] == "ENC"
    # The frame is opaque: plaintext thread id must not be visible.
    assert "thread-1" not in str(frame)

    summary = dp_b.receive_frame(frame)
    assert summary["ok"] is True and summary["applied"] == 1

    # B now actually holds A's state — not just divergence detection.
    acts = b.get_thread_activity("thread-1")
    assert len(acts) == 1
    assert acts[0]["device_id"] == "dev-a"
    assert acts[0]["files"] == ["auth.py"]


def test_last_writer_wins_does_not_clobber_newer_local(tmp_path):
    a_ks, b_ks = _paired(tmp_path)
    a = _engine(tmp_path, "a", "dev-a")
    b = _engine(tmp_path, "b", "dev-b")

    # B already holds a NEWER record for dev-a/thread-1 than what A will send.
    with b._conn:
        b._conn.execute(
            "INSERT INTO cross_device_activity "
            "(thread_id, device_id, last_active, files, actions, confidence, workspace) "
            "VALUES (?,?,?,?,?,?,?)",
            ("thread-1", "dev-a", time.time() + 10_000, '["new.py"]', "[]", 0.9, ""),
        )
    a.record_thread_activity("thread-1", {"files": ["old.py"]})  # older timestamp

    dp_a, dp_b = DataPlane(a, a_ks, device_id="dev-a"), DataPlane(b, b_ks, device_id="dev-b")
    summary = dp_b.receive_frame(dp_a.push_frame("dev-b"))
    assert summary["skipped"] == 1 and summary["applied"] == 0
    # Newer local copy preserved.
    assert b.get_thread_activity("thread-1")[0]["files"] == ["new.py"]


def test_push_refuses_without_peer_pubkey(tmp_path):
    a_ks = KeyStore(key_dir=str(tmp_path / "a_keys"))  # never learned dev-b's key
    a = _engine(tmp_path, "a", "dev-a")
    a.record_thread_activity("t", {"files": ["x"]})
    dp = DataPlane(a, a_ks, device_id="dev-a")
    assert dp.push_frame("dev-b") is None  # refuses plaintext egress


def test_receive_rejects_corrupt_frame(tmp_path):
    a_ks, b_ks = _paired(tmp_path)
    b = _engine(tmp_path, "b", "dev-b")
    dp_b = DataPlane(b, b_ks, device_id="dev-b")
    res = dp_b.receive_frame({"kind": "ENC", "sender_id": "dev-a",
                              "nonce": "AAAA", "ct": "AAAA"})
    assert res["ok"] is False
