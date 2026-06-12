#!/usr/bin/env python3
"""
anion_cross_device_crypto.py — Phase Cx-B: NaCl boxes for E2E pair frames

What this gives you
-------------------
* Per-device long-term ``Curve25519`` keypair persisted in
  ``~/.config/anion/cross_device_keys/{public,private}.key`` (32 bytes each).
* ``KeyStore`` — tiny wrapper around the keypair plus a peer-pubkey map.
* ``encrypt_for(peer_id, plaintext)`` / ``decrypt_from(peer_id, ciphertext)``
  using ``nacl.public.Box`` (X25519 + XSalsa20-Poly1305).
* Helpers ``encrypt_frame`` / ``decrypt_frame`` that take/produce dicts so the
  pair engine can plug them in directly: ``{"magic","kind",...}`` becomes
  ``{"magic":"ANION/1","kind":"ENC","sender_id":...,"nonce":<b64>,"ct":<b64>}``
  and the reverse.

Backwards compatibility
-----------------------
A peer whose public key we don't know yet is treated as "untrusted plaintext":
the engine sends HELLO unencrypted (so discovery still works between an
upgraded node and one running the older protocol), and only sensitive frames
(PAIR_REQ / PAIR_ACK once a pubkey is known) are encrypted. HELLO frames
*include* the device's public key as a base64 ``pubkey`` field so peers learn
each other's keys naturally. Once both sides know each other's pubkey, every
subsequent PAIR frame must be encrypted; plaintext PAIR_REQ from a known peer
is rejected.

Threat model — what this does and doesn't cover
-----------------------------------------------
✓ Confidentiality of pair payloads against passive LAN sniffers.
✓ Integrity of pair payloads (Box authenticates).
✓ Tied identity → pubkey (an attacker who can't sign with the peer's private
  key cannot impersonate them in pair frames once trust is established).
✗ Replay protection beyond the 5-minute pair TTL — a recorded PAIR_REQ
  could be replayed within the window. Mitigated only by the PIN being
  one-shot and consumed on first ``confirm_pair``.
✗ Post-compromise security — keys are long-term. If the private key leaks,
  past frames decrypt. (Forward-secrecy via ephemeral keys is a future B+.)
✗ DOS via flooding HELLO frames — orthogonal to this module.

This is enough crypto to be honest about ``trust_level=2`` meaning more than
"some host on the LAN said it has this device_id".
"""

from __future__ import annotations

import base64
import json
import logging
import os
import threading
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger("anion-cross-device-crypto")


DEFAULT_KEY_DIR = os.path.expanduser(
    os.environ.get(
        "ANION_CROSS_DEVICE_KEYS",
        "~/.config/anion/cross_device_keys",
    )
)


# ─────────────────────────────────────────────────────────────────────────────
# NaCl import wrapper
# ─────────────────────────────────────────────────────────────────────────────


try:
    from nacl.public import Box, PrivateKey, PublicKey  # type: ignore
    from nacl.utils import random as nacl_random  # type: ignore

    NACL_AVAILABLE = True
except ImportError:  # pragma: no cover
    NACL_AVAILABLE = False
    PrivateKey = None  # type: ignore
    PublicKey = None  # type: ignore
    Box = None  # type: ignore
    nacl_random = None  # type: ignore


# ─────────────────────────────────────────────────────────────────────────────
# KeyStore
# ─────────────────────────────────────────────────────────────────────────────


@dataclass
class _Keys:
    private_b64: str
    public_b64: str


class KeyStore:
    """Long-term Curve25519 keypair + peer-pubkey map.

    Construct once per process. ``ensure_keypair()`` is called eagerly so
    the on-disk files exist by the time we need them. The peer-pubkey map
    is in-memory only — it's rebuilt from HELLO frames on every boot, which
    is fine because the protocol's HELLO interval is 10 s.
    """

    def __init__(self, *, key_dir: str = DEFAULT_KEY_DIR):
        self.key_dir = key_dir
        self._lock = threading.RLock()
        self._private: PrivateKey | None = None
        self._public: PublicKey | None = None
        self._peer_pubkeys: dict[str, PublicKey] = {}
        if NACL_AVAILABLE:
            self.ensure_keypair()

    # ── Keypair persistence ─────────────────────────────────────────────────

    def ensure_keypair(self) -> bool:
        """Load existing keys or generate a fresh pair. Returns True on success."""
        if not NACL_AVAILABLE:
            return False
        with self._lock:
            if self._private is not None and self._public is not None:
                return True
            try:
                os.makedirs(self.key_dir, exist_ok=True)
                priv_path = os.path.join(self.key_dir, "private.key")
                pub_path = os.path.join(self.key_dir, "public.key")
                if os.path.exists(priv_path) and os.path.exists(pub_path):
                    with open(priv_path, "rb") as f:
                        self._private = PrivateKey(f.read())
                    with open(pub_path, "rb") as f:
                        self._public = PublicKey(f.read())
                    return True
                # Generate fresh pair.
                self._private = PrivateKey.generate()
                self._public = self._private.public_key
                with open(priv_path, "wb") as f:
                    f.write(bytes(self._private))
                # Tighten the private-key file to 0600 — best-effort.
                try:
                    os.chmod(priv_path, 0o600)
                except OSError:  # pragma: no cover
                    pass
                with open(pub_path, "wb") as f:
                    f.write(bytes(self._public))
                return True
            except (OSError, ValueError) as exc:
                logger.warning("KeyStore.ensure_keypair failed: %s", exc)
                self._private = None
                self._public = None
                return False

    # ── Public-key advertisement ────────────────────────────────────────────

    @property
    def public_key_b64(self) -> str | None:
        with self._lock:
            if self._public is None:
                return None
            return base64.b64encode(bytes(self._public)).decode("ascii")

    @property
    def available(self) -> bool:
        with self._lock:
            return NACL_AVAILABLE and self._private is not None and self._public is not None

    def remember_peer_pubkey(self, peer_id: str, pubkey_b64: str) -> bool:
        """Store a peer's public key. Idempotent.

        Returns ``True`` when the key was added or matched, ``False`` if
        the supplied key contradicts a previously-stored one for the same
        peer (a strong "do not trust" signal).
        """
        if not NACL_AVAILABLE or not peer_id or not pubkey_b64:
            return False
        try:
            raw = base64.b64decode(pubkey_b64.encode("ascii"))
            if len(raw) != 32:
                return False
            new_key = PublicKey(raw)
        except (ValueError, TypeError):
            return False
        with self._lock:
            existing = self._peer_pubkeys.get(peer_id)
            if existing is not None and bytes(existing) != bytes(new_key):
                logger.warning(
                    "KeyStore.remember_peer_pubkey: rejected — pubkey for %s "
                    "changed; possible MITM",
                    peer_id,
                )
                return False
            self._peer_pubkeys[peer_id] = new_key
            return True

    def peer_pubkey_b64(self, peer_id: str) -> str | None:
        with self._lock:
            pk = self._peer_pubkeys.get(peer_id)
            if pk is None:
                return None
            return base64.b64encode(bytes(pk)).decode("ascii")

    def has_peer_pubkey(self, peer_id: str) -> bool:
        with self._lock:
            return peer_id in self._peer_pubkeys

    def forget_peer(self, peer_id: str) -> None:
        with self._lock:
            self._peer_pubkeys.pop(peer_id, None)

    # ── Encrypt / decrypt ───────────────────────────────────────────────────

    def encrypt_for(self, peer_id: str, plaintext: bytes) -> tuple[bytes, bytes] | None:
        """Box ``plaintext`` for ``peer_id``. Returns (nonce, ciphertext) or None."""
        if not self.available:
            return None
        with self._lock:
            peer = self._peer_pubkeys.get(peer_id)
            if peer is None or self._private is None:
                return None
            try:
                box = Box(self._private, peer)
                nonce = nacl_random(Box.NONCE_SIZE)
                ct = box.encrypt(plaintext, nonce).ciphertext
                return nonce, ct
            except Exception as exc:
                logger.debug("encrypt_for(%s) failed: %s", peer_id, exc)
                return None

    def decrypt_from(
        self, peer_id: str, nonce: bytes, ciphertext: bytes
    ) -> bytes | None:
        if not self.available:
            return None
        with self._lock:
            peer = self._peer_pubkeys.get(peer_id)
            if peer is None or self._private is None:
                return None
            try:
                box = Box(self._private, peer)
                return box.decrypt(ciphertext, nonce)
            except Exception as exc:  # nacl raises CryptoError; defensive catch
                logger.debug("decrypt_from(%s) failed: %s", peer_id, exc)
                return None


# ─────────────────────────────────────────────────────────────────────────────
# Frame helpers
# ─────────────────────────────────────────────────────────────────────────────


ENC_KIND = "ENC"


def encrypt_frame(
    keystore: KeyStore,
    peer_id: str,
    inner: dict[str, Any],
) -> dict[str, Any] | None:
    """Wrap an inner frame dict in an outer ENC envelope addressed to peer_id.

    Returns the envelope on success, or None if encryption can't be performed
    (no pubkey for peer / nacl unavailable). Callers should fall back to
    sending ``inner`` plaintext only if their threat model permits.
    """
    if not keystore.available:
        return None
    if not keystore.has_peer_pubkey(peer_id):
        return None
    try:
        plaintext = json.dumps(inner, ensure_ascii=False).encode("utf-8")
    except (TypeError, ValueError):
        return None
    result = keystore.encrypt_for(peer_id, plaintext)
    if result is None:
        return None
    nonce, ct = result
    return {
        "magic": inner.get("magic", "ANION/1"),
        "kind": ENC_KIND,
        "sender_id": inner.get("device_id"),
        "target_id": peer_id,
        "nonce": base64.b64encode(nonce).decode("ascii"),
        "ct": base64.b64encode(ct).decode("ascii"),
    }


def decrypt_frame(
    keystore: KeyStore,
    envelope: dict[str, Any],
) -> dict[str, Any] | None:
    """Inverse of ``encrypt_frame``. Returns the inner frame, or None on any
    failure (corrupt envelope, missing pubkey, MAC mismatch, etc.)."""
    if not keystore.available:
        return None
    if not isinstance(envelope, dict):
        return None
    if envelope.get("kind") != ENC_KIND:
        return None
    sender_id = envelope.get("sender_id")
    nonce_b64 = envelope.get("nonce")
    ct_b64 = envelope.get("ct")
    if not sender_id or not nonce_b64 or not ct_b64:
        return None
    try:
        nonce = base64.b64decode(nonce_b64.encode("ascii"))
        ct = base64.b64decode(ct_b64.encode("ascii"))
    except (TypeError, ValueError):
        return None
    plaintext = keystore.decrypt_from(sender_id, nonce, ct)
    if plaintext is None:
        return None
    try:
        inner = json.loads(plaintext.decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError):
        return None
    if not isinstance(inner, dict):
        return None
    return inner
