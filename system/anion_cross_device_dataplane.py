#!/usr/bin/env python3
"""
anion_cross_device_dataplane.py — Tier 1, Step 6: cross-device data plane.

Phase Cx-B shipped the *channel*: peers discover each other, prove identity,
and exchange NaCl-boxed frames (``anion_cross_device_crypto``). But until now
nothing actually flowed over it — ``assistant/cross_device`` only *detected*
divergence. This module ships real state.

Flow:

    device A                                   device B
    ────────                                   ────────
    export_state_items()  ── build_envelope ──►
                          ── encrypt_frame ───► (LAN / transport)
                                               ── decrypt_frame ──►
                                               ── verify checksum ─►
                                               ── apply_state_items (LWW) ─► local table

Security posture: state ONLY travels encrypted. If the keystore is
unavailable or we don't hold the peer's public key, ``push_frame`` returns
``None`` — we refuse to ship state in the clear (local-first/secure default).

Merge model: last-writer-wins per (thread_id, device_id). CRDT/OT is a
deliberately deferred Tier-3 product decision; LWW is the honest cheap default.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
from typing import Any

from anion_cross_device_crypto import KeyStore, decrypt_frame, encrypt_frame

PROTOCOL_MAGIC = "ANION/1"
STATE_KIND = "STATE"
STATE_VERSION = 1


def _iso_now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _checksum(items: list[dict[str, Any]]) -> str:
    payload = json.dumps(items, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def build_state_envelope(device_id: str, items: list[dict[str, Any]]) -> dict[str, Any]:
    """Wrap state items in a checksummed, addressed envelope (still plaintext)."""
    items = list(items or [])
    return {
        "magic": PROTOCOL_MAGIC,
        "kind": STATE_KIND,
        "device_id": device_id,
        "version": STATE_VERSION,
        "ts": _iso_now(),
        "items": items,
        "checksum": _checksum(items),
    }


def verify_envelope(env: dict[str, Any] | None) -> bool:
    """Validate shape + checksum of a decrypted envelope."""
    if not isinstance(env, dict):
        return False
    if env.get("kind") != STATE_KIND or env.get("magic") != PROTOCOL_MAGIC:
        return False
    items = env.get("items")
    if not isinstance(items, list):
        return False
    return _checksum(items) == env.get("checksum")


def encrypt_state_frame(
    keystore: KeyStore, peer_id: str, envelope: dict[str, Any]
) -> dict[str, Any] | None:
    """NaCl-box the envelope for ``peer_id``. None if the channel isn't ready."""
    return encrypt_frame(keystore, peer_id, envelope)


def decrypt_state_frame(
    keystore: KeyStore, frame: dict[str, Any]
) -> dict[str, Any] | None:
    """Inverse of :func:`encrypt_state_frame`, with checksum verification."""
    env = decrypt_frame(keystore, frame)
    return env if verify_envelope(env) else None


class DataPlane:
    """Ties the divergence engine + keystore into actual encrypted transfer."""

    def __init__(self, engine, keystore: KeyStore, *, device_id: str | None = None,
                 registry=None) -> None:
        self.engine = engine
        self.keystore = keystore
        self.device_id = device_id or getattr(engine, "device_id", "anion")
        self._registry = registry

    def _reg(self):
        if self._registry is not None:
            return self._registry
        try:
            from anion_metrics import get_registry
            return get_registry()
        except Exception:
            return None

    def build_envelope(self) -> dict[str, Any]:
        return build_state_envelope(self.device_id, self.engine.export_state_items())

    def push_frame(self, peer_id: str) -> dict[str, Any] | None:
        """Build + encrypt this device's state for ``peer_id``.

        Returns ``None`` (refuses) if the encrypted channel isn't available —
        state never leaves in plaintext.
        """
        frame = encrypt_state_frame(self.keystore, peer_id, self.build_envelope())
        reg = self._reg()
        if reg is not None and frame is not None:
            reg.inc("anion_cross_device_state_pushed_total", peer=peer_id)
        return frame

    def receive_frame(self, frame: dict[str, Any]) -> dict[str, Any]:
        """Decrypt + verify + apply a peer's state frame. Returns a summary."""
        reg = self._reg()
        env = decrypt_state_frame(self.keystore, frame)
        if env is None:
            if reg is not None:
                reg.inc("anion_cross_device_frames_rejected_total")
            return {"ok": False, "reason": "decrypt/verify failed", "applied": 0, "skipped": 0}
        summary = self.engine.apply_state_items(env.get("items", []))
        if reg is not None:
            reg.inc("anion_cross_device_items_applied_total",
                    float(summary.get("applied", 0)), peer=str(env.get("device_id", "")))
        return {"ok": True, "from": env.get("device_id"), **summary}
