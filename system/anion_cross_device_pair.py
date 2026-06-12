#!/usr/bin/env python3
"""
anion_cross_device_pair.py — Phase Cx-A: Local-network discovery + pair UX

Domain
======
This module is about *device pairing* — finding other Anion installs on the
same LAN, exchanging a short-lived PIN to establish trust, and recording the
resulting peer in the existing ``devices`` table (``trust_level`` 0/1/2).

It is intentionally distinct from ``assistant/cross_device.py``, which handles
thread-continuity activation across already-trusted devices.

Why no zeroconf
===============
``zeroconf`` is not in this venv and pulls async deps. Strict RFC 6762 mDNS is
overkill for Anion: peers are friendly co-operators, not hostile services. We
use a fixed-port UDP broadcast protocol shaped after mDNS announcements:

* HELLO frames every ``announce_interval`` seconds carrying
  ``device_id``, ``device_name``, ``device_role``, ``port``, ``fingerprint``.
* Peers seen within ``ttl_seconds`` are **discovered**.
* Peers older than that are evicted from the registry.

Pair state machine
==================
::

  initiate()      → state=pending, generates 6-digit pin, fingerprint locked
                    → emits PAIR_REQ frame to peer
  confirm(pin)    → state=trusted if pin matches & not expired & matches peer
                    → records device in devices table at trust_level=2
  cancel()        → state=cancelled
  expire()        → state=expired (ttl exceeded)

Transport seam
==============
``DiscoveryTransport`` is a Protocol; ``UDPDiscoveryTransport`` is the real
implementation. ``InMemoryDiscoveryTransport`` is supplied for tests. Production
callers do not need the in-memory transport — but every state-machine path is
exercised through it, so we never have to launch real sockets to reproduce
bugs in CI.

All public surfaces are pure-Python and side-effect-light: the engine never
mutates the database when no logger is provided, never writes to disk when
the transport is in-memory, and never raises out of the public API.
"""

from __future__ import annotations

import json
import logging
import os
import random
import socket
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import asdict, dataclass
from typing import (
    Any,
    Protocol,
    runtime_checkable,
)

logger = logging.getLogger("anion-cross-device-pair")


# ─────────────────────────────────────────────────────────────────────────────
# Constants & defaults
# ─────────────────────────────────────────────────────────────────────────────

DEFAULT_DISCOVERY_PORT = int(os.environ.get("ANION_DISCOVERY_PORT", "5354"))
DEFAULT_ANNOUNCE_INTERVAL_SEC = 10.0
DEFAULT_PEER_TTL_SEC = 90.0
DEFAULT_PAIR_TTL_SEC = 180.0  # 3 minutes; matches typical "type the PIN" UX

PROTOCOL_MAGIC = "ANION/1"  # bumped only on incompatible wire changes
HELLO_KIND = "HELLO"
GOODBYE_KIND = "GOODBYE"
PAIR_REQ_KIND = "PAIR_REQ"
PAIR_ACK_KIND = "PAIR_ACK"

PAIR_STATE_IDLE = "idle"
PAIR_STATE_PENDING = "pending"
PAIR_STATE_TRUSTED = "trusted"
PAIR_STATE_REJECTED = "rejected"
PAIR_STATE_EXPIRED = "expired"
PAIR_STATE_CANCELLED = "cancelled"

# Maximum length we'll honour for any external string before truncation. UDP
# datagrams over IPv4 multicast are best kept ≤ 1500 bytes (typical MTU);
# capping individual fields keeps us comfortably under that.
MAX_FIELD_LEN = 256


# ─────────────────────────────────────────────────────────────────────────────
# Data shapes
# ─────────────────────────────────────────────────────────────────────────────


@dataclass
class Peer:
    """A discovered or paired peer device."""

    device_id: str
    device_name: str
    device_role: str  # "desktop" | "laptop" | "server" | …
    address: str  # source IP we last saw HELLO from (best-effort)
    port: int
    fingerprint: str  # short stable id, used to bind PIN to peer
    last_seen: float
    trust_level: int = 0  # 0 untrusted, 1 limited, 2 full
    paired_at: float | None = None
    pubkey_b64: str | None = None  # learned via HELLO advertisement

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def is_stale(self, now: float, ttl_seconds: float) -> bool:
        return (now - self.last_seen) > ttl_seconds


@dataclass
class PairFlow:
    """An in-progress (or recently terminated) pair attempt."""

    pair_id: str
    peer_id: str
    pin: str
    started_at: float
    state: str = PAIR_STATE_PENDING
    direction: str = "outgoing"  # "outgoing" or "incoming"
    error: str | None = None
    completed_at: float | None = None
    peer_fingerprint: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def is_expired(self, now: float, ttl_seconds: float) -> bool:
        if self.state != PAIR_STATE_PENDING:
            return False
        return (now - self.started_at) > ttl_seconds


# ─────────────────────────────────────────────────────────────────────────────
# Transport seam
# ─────────────────────────────────────────────────────────────────────────────


@runtime_checkable
class DiscoveryTransport(Protocol):
    """Pluggable LAN transport.

    Implementations only need to:
      * ``send(payload)`` — broadcast a JSON-serialisable dict.
      * ``recv(timeout)`` — return ``(payload, address)`` or ``None`` on
        timeout. ``address`` is best-effort (may be ``""``).
      * ``close()`` — release any held resources.
    """

    def send(self, payload: dict[str, Any]) -> None: ...

    def recv(self, timeout: float = 0.5) -> tuple[dict[str, Any], str] | None: ...

    def close(self) -> None: ...


class InMemoryDiscoveryTransport:
    """Test transport: a small thread-safe queue of (payload, address) pairs.

    All instances built with the same ``shared_inbox`` see each other's
    sends. This avoids real sockets in tests while exercising the same code
    paths.
    """

    def __init__(
        self,
        *,
        shared_inbox: list[tuple[dict[str, Any], str]] | None = None,
        peers: list[InMemoryDiscoveryTransport] | None = None,
        address: str = "127.0.0.1",
    ):
        self._inbox: list[tuple[dict[str, Any], str]] = (
            shared_inbox if shared_inbox is not None else []
        )
        self._peers: list[InMemoryDiscoveryTransport] = peers or []
        self._lock = threading.Lock()
        self._closed = False
        self.address = address
        # Sent log is useful for assertions in tests.
        self.sent: list[dict[str, Any]] = []

    def link(self, other: InMemoryDiscoveryTransport) -> None:
        """Bidirectionally connect two transports."""
        if other not in self._peers:
            self._peers.append(other)
        if self not in other._peers:
            other._peers.append(self)

    def send(self, payload: dict[str, Any]) -> None:
        if self._closed:
            return
        # Local log for assertion
        self.sent.append(json.loads(json.dumps(payload)))
        # Deliver to peers (deep-copy to avoid aliasing).
        for peer in self._peers:
            with peer._lock:
                if not peer._closed:
                    peer._inbox.append(
                        (json.loads(json.dumps(payload)), self.address)
                    )

    def recv(
        self, timeout: float = 0.5
    ) -> tuple[dict[str, Any], str] | None:
        # The in-memory transport is non-blocking; ``timeout`` is honoured by
        # consumers only insofar as they choose to busy-wait.
        with self._lock:
            if self._inbox:
                return self._inbox.pop(0)
        return None

    def close(self) -> None:
        self._closed = True
        with self._lock:
            self._inbox.clear()


class UDPDiscoveryTransport:
    """UDP broadcast transport — the production discovery substrate.

    Uses ``SO_BROADCAST`` on the limited broadcast address (255.255.255.255)
    and binds to ``0.0.0.0:port`` for receive. Robust against missing
    interfaces — falls back to a non-functional transport (``send`` is a
    no-op) instead of raising at construction time.
    """

    def __init__(
        self,
        *,
        port: int = DEFAULT_DISCOVERY_PORT,
        broadcast_addr: str = "255.255.255.255",
        sock_factory: Callable[[], socket.socket] | None = None,
    ):
        self.port = port
        self.broadcast_addr = broadcast_addr
        self._sock: socket.socket | None = None
        try:
            sock = (sock_factory or self._make_sock)()
            self._sock = sock
        except OSError as exc:  # pragma: no cover - environment-specific
            logger.warning(
                "UDPDiscoveryTransport: socket setup failed (%s); "
                "transport is no-op.",
                exc,
            )

    def _make_sock(self) -> socket.socket:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        try:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        except OSError:  # pragma: no cover
            pass
        s.bind(("0.0.0.0", self.port))
        s.settimeout(0.5)
        return s

    def send(self, payload: dict[str, Any]) -> None:
        if self._sock is None:
            return
        try:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        except (TypeError, ValueError):
            logger.debug("UDPDiscoveryTransport: drop non-serialisable payload")
            return
        try:
            self._sock.sendto(data, (self.broadcast_addr, self.port))
        except OSError as exc:
            logger.debug("UDPDiscoveryTransport: send failed: %s", exc)

    def recv(
        self, timeout: float = 0.5
    ) -> tuple[dict[str, Any], str] | None:
        if self._sock is None:
            return None
        try:
            self._sock.settimeout(timeout)
            data, addr = self._sock.recvfrom(4096)
        except (TimeoutError, OSError):
            return None
        try:
            payload = json.loads(data.decode("utf-8", errors="replace"))
            if not isinstance(payload, dict):
                return None
            return payload, addr[0] if addr else ""
        except (json.JSONDecodeError, UnicodeDecodeError):
            return None

    def close(self) -> None:
        if self._sock is None:
            return
        try:
            self._sock.close()
        finally:
            self._sock = None


# ─────────────────────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────────────────────


def _truncate(value: Any, length: int = MAX_FIELD_LEN) -> str:
    """Coerce to string, strip control chars, cap length."""
    if value is None:
        return ""
    s = str(value)
    s = "".join(ch for ch in s if ch.isprintable() or ch in (" ", "\t"))
    return s[:length]


def _stable_fingerprint(device_id: str) -> str:
    """Short deterministic identifier derived from the device id.

    Public-facing — never exposes the raw UUID. Always exactly eight chars,
    upper-cased; short ids are padded with ``0`` so the wire format keeps a
    fixed length. Eight base-32-ish chars are plenty to disambiguate at LAN
    scale.
    """
    if not device_id:
        return "00000000"
    cleaned = "".join(ch for ch in device_id if ch.isalnum())
    if not cleaned:
        return "00000000"
    return (cleaned[:8].ljust(8, "0")).upper()


def _generate_pin(rng: random.Random | None = None) -> str:
    """6-digit PIN, leading-zero preserved."""
    rng = rng or random.SystemRandom()
    return f"{rng.randrange(0, 1_000_000):06d}"


# ─────────────────────────────────────────────────────────────────────────────
# Engine
# ─────────────────────────────────────────────────────────────────────────────


class CrossDevicePairEngine:
    """Discovery + pairing engine.

    Responsibilities
    ----------------
    * Maintain in-memory peer registry.
    * Drive HELLO/GOODBYE announcement cadence.
    * Drive the pair state machine (initiate / confirm / cancel / expire).
    * Optionally persist trusted peers via a ``DeviceEngine`` (dependency
      injected — `None` is fine, the engine still works for tests/UI demos).
    """

    def __init__(
        self,
        *,
        device_id: str,
        device_name: str,
        device_role: str = "desktop",
        port: int = DEFAULT_DISCOVERY_PORT,
        transport: DiscoveryTransport | None = None,
        device_engine: Any = None,
        timeline_recorder: Callable[[str, dict[str, Any]], None] | None = None,
        clock: Callable[[], float] = time.time,
        rng: random.Random | None = None,
        announce_interval: float = DEFAULT_ANNOUNCE_INTERVAL_SEC,
        peer_ttl: float = DEFAULT_PEER_TTL_SEC,
        pair_ttl: float = DEFAULT_PAIR_TTL_SEC,
        keystore: Any = None,
    ):
        self.device_id = _truncate(device_id) or str(uuid.uuid4())
        self.device_name = _truncate(device_name) or "anion"
        self.device_role = _truncate(device_role) or "desktop"
        self.port = port
        self.transport = transport
        self.device_engine = device_engine
        self.timeline_recorder = timeline_recorder
        self.clock = clock
        self.rng = rng or random.SystemRandom()
        self.announce_interval = announce_interval
        self.peer_ttl = peer_ttl
        self.pair_ttl = pair_ttl
        # Optional crypto keystore — engine works without one (plaintext mode).
        self.keystore = keystore

        self._lock = threading.RLock()
        self._peers: dict[str, Peer] = {}
        self._pairs: dict[str, PairFlow] = {}
        self._announce_thread: threading.Thread | None = None
        self._receive_thread: threading.Thread | None = None
        self._stop_event = threading.Event()
        self._last_announce_at: float = 0.0

        self.fingerprint = _stable_fingerprint(self.device_id)

    # ── Lifecycle ───────────────────────────────────────────────────────────

    def start(self) -> bool:
        """Spawn announce + receive loops. Idempotent."""
        with self._lock:
            if self._announce_thread and self._announce_thread.is_alive():
                return True
            if self.transport is None:
                logger.debug("CrossDevicePairEngine.start: no transport, no-op")
                return False
            self._stop_event.clear()
            self._announce_thread = threading.Thread(
                target=self._announce_loop,
                name="anion-cd-announce",
                daemon=True,
            )
            self._receive_thread = threading.Thread(
                target=self._receive_loop,
                name="anion-cd-receive",
                daemon=True,
            )
            self._announce_thread.start()
            self._receive_thread.start()
            self._record_event("discovery.started", {"port": self.port})
            return True

    def stop(self) -> None:
        with self._lock:
            self._stop_event.set()
            # Best-effort GOODBYE so peers can evict us promptly
            try:
                if self.transport is not None:
                    self.transport.send(self._frame(GOODBYE_KIND))
            except Exception:
                pass
            ann, recv = self._announce_thread, self._receive_thread
            self._announce_thread = self._receive_thread = None
        for t in (ann, recv):
            if t and t.is_alive():
                t.join(timeout=1.0)
        try:
            if self.transport is not None:
                self.transport.close()
        except Exception:
            pass
        self._record_event("discovery.stopped", {})

    @property
    def running(self) -> bool:
        return bool(self._announce_thread and self._announce_thread.is_alive())

    # ── Public API ──────────────────────────────────────────────────────────

    def announce_once(self) -> None:
        """Send a single HELLO frame. Useful for tests + manual UI buttons."""
        if self.transport is None:
            return
        try:
            self.transport.send(self._frame(HELLO_KIND))
            self._last_announce_at = self.clock()
        except Exception as exc:
            logger.debug("announce_once failed: %s", exc)

    def poll_once(self, timeout: float = 0.0) -> int:
        """Drain pending received frames; returns count handled."""
        handled = 0
        if self.transport is None:
            return 0
        # Bound work per call so a noisy peer can't starve us.
        for _ in range(64):
            payload = self.transport.recv(timeout)
            if not payload:
                break
            self._handle_frame(payload[0], payload[1])
            handled += 1
        # Background hygiene
        self.evict_stale()
        self._expire_pairs()
        return handled

    def list_peers(self, *, include_stale: bool = False) -> list[dict[str, Any]]:
        now = self.clock()
        with self._lock:
            peers = list(self._peers.values())
        result: list[dict[str, Any]] = []
        for p in peers:
            if not include_stale and p.is_stale(now, self.peer_ttl):
                continue
            d = p.to_dict()
            d["age_seconds"] = max(0, int(now - p.last_seen))
            d["stale"] = p.is_stale(now, self.peer_ttl)
            result.append(d)
        # Newest first.
        result.sort(key=lambda d: d.get("last_seen", 0), reverse=True)
        return result

    def get_peer(self, peer_id: str) -> dict[str, Any] | None:
        with self._lock:
            peer = self._peers.get(peer_id)
        if peer is None:
            return None
        return peer.to_dict()

    def evict_stale(self) -> int:
        """Remove peers older than ``peer_ttl``. Returns number evicted."""
        now = self.clock()
        evicted = 0
        with self._lock:
            for pid, peer in list(self._peers.items()):
                if peer.trust_level == 0 and peer.is_stale(now, self.peer_ttl):
                    del self._peers[pid]
                    evicted += 1
        return evicted

    def forget_peer(self, peer_id: str) -> bool:
        with self._lock:
            peer = self._peers.pop(peer_id, None)
        if peer is None:
            return False
        # Mark untrusted in the device DB if present
        if self.device_engine is not None:
            try:
                self.device_engine.untrust_device(peer_id)
            except Exception as exc:
                logger.debug("forget_peer: untrust_device failed: %s", exc)
        self._record_event(
            "peer.forgotten",
            {"device_id": peer_id, "device_name": peer.device_name},
        )
        return True

    # ── Pair state machine ──────────────────────────────────────────────────

    def initiate_pair(self, peer_id: str) -> dict[str, Any]:
        """Begin pairing with ``peer_id``. Returns a result envelope."""
        with self._lock:
            peer = self._peers.get(peer_id)
            if peer is None:
                return {"ok": False, "error": "peer not discovered"}
            # Disallow simultaneous outgoing pairs to the same peer.
            for flow in self._pairs.values():
                if flow.peer_id == peer_id and flow.state == PAIR_STATE_PENDING:
                    return {
                        "ok": False,
                        "error": "pair already in progress",
                        "data": flow.to_dict(),
                    }
            pin = _generate_pin(self.rng)
            pair_id = uuid.uuid4().hex
            flow = PairFlow(
                pair_id=pair_id,
                peer_id=peer_id,
                pin=pin,
                started_at=self.clock(),
                state=PAIR_STATE_PENDING,
                direction="outgoing",
                peer_fingerprint=peer.fingerprint,
            )
            self._pairs[pair_id] = flow
            payload = self._frame(
                PAIR_REQ_KIND,
                extra={
                    "pair_id": pair_id,
                    "target_id": peer_id,
                    "target_fingerprint": peer.fingerprint,
                    "pin_hint": pin[-2:],  # last two digits printed on
                                            # initiator's screen too — UX cue
                },
            )
            outbound = self._maybe_encrypt(peer_id, payload)
        try:
            if self.transport is not None:
                self.transport.send(outbound)
        except Exception as exc:
            logger.debug("initiate_pair: send failed: %s", exc)
        self._record_event(
            "pair.initiated",
            {
                "pair_id": pair_id,
                "peer_id": peer_id,
                "peer_name": peer.device_name,
                "encrypted": outbound is not payload,
            },
        )
        return {"ok": True, "data": flow.to_dict()}

    def confirm_pair(self, pair_id: str, pin: str) -> dict[str, Any]:
        """Finalise pairing using the PIN displayed by the peer."""
        with self._lock:
            flow = self._pairs.get(pair_id)
            if flow is None:
                return {"ok": False, "error": "unknown pair"}
            if flow.state != PAIR_STATE_PENDING:
                return {
                    "ok": False,
                    "error": f"pair is {flow.state}",
                    "data": flow.to_dict(),
                }
            if flow.is_expired(self.clock(), self.pair_ttl):
                flow.state = PAIR_STATE_EXPIRED
                flow.error = "pin expired"
                return {"ok": False, "error": "pin expired", "data": flow.to_dict()}
            if not pin or pin.strip() != flow.pin:
                flow.state = PAIR_STATE_REJECTED
                flow.error = "pin mismatch"
                flow.completed_at = self.clock()
                self._record_event(
                    "pair.rejected",
                    {"pair_id": pair_id, "reason": "pin mismatch"},
                )
                return {"ok": False, "error": "pin mismatch", "data": flow.to_dict()}
            peer = self._peers.get(flow.peer_id)
            if peer is None:
                flow.state = PAIR_STATE_REJECTED
                flow.error = "peer disappeared"
                flow.completed_at = self.clock()
                return {"ok": False, "error": "peer disappeared", "data": flow.to_dict()}
            if (
                flow.peer_fingerprint
                and peer.fingerprint
                and peer.fingerprint != flow.peer_fingerprint
            ):
                flow.state = PAIR_STATE_REJECTED
                flow.error = "fingerprint changed"
                flow.completed_at = self.clock()
                self._record_event(
                    "pair.rejected",
                    {"pair_id": pair_id, "reason": "fingerprint changed"},
                )
                return {
                    "ok": False,
                    "error": "fingerprint changed",
                    "data": flow.to_dict(),
                }
            now = self.clock()
            peer.trust_level = 2
            peer.paired_at = now
            flow.state = PAIR_STATE_TRUSTED
            flow.completed_at = now
            payload = self._frame(
                PAIR_ACK_KIND,
                extra={
                    "pair_id": pair_id,
                    "target_id": peer.device_id,
                    "accepted": True,
                },
            )
            outbound = self._maybe_encrypt(peer.device_id, payload)
        # Persist via device engine if available.
        if self.device_engine is not None:
            try:
                # Some versions of DeviceEngine require the device to exist
                # already; tolerate any failure mode quietly.
                self.device_engine.set_trust_level(peer.device_id, 2)
            except Exception as exc:
                logger.debug("confirm_pair: persist failed: %s", exc)
        try:
            if self.transport is not None:
                self.transport.send(outbound)
        except Exception as exc:
            logger.debug("confirm_pair: send failed: %s", exc)
        self._record_event(
            "pair.trusted",
            {
                "pair_id": pair_id,
                "peer_id": peer.device_id,
                "peer_name": peer.device_name,
            },
        )
        with self._lock:
            return {"ok": True, "data": flow.to_dict()}

    def cancel_pair(self, pair_id: str) -> dict[str, Any]:
        with self._lock:
            flow = self._pairs.get(pair_id)
            if flow is None:
                return {"ok": False, "error": "unknown pair"}
            if flow.state != PAIR_STATE_PENDING:
                return {"ok": False, "error": f"pair is {flow.state}", "data": flow.to_dict()}
            flow.state = PAIR_STATE_CANCELLED
            flow.completed_at = self.clock()
        self._record_event("pair.cancelled", {"pair_id": pair_id})
        with self._lock:
            return {"ok": True, "data": flow.to_dict()}

    def list_pairs(self) -> list[dict[str, Any]]:
        with self._lock:
            flows = [f.to_dict() for f in self._pairs.values()]
        flows.sort(key=lambda d: d.get("started_at", 0), reverse=True)
        return flows

    def get_pair(self, pair_id: str) -> dict[str, Any] | None:
        with self._lock:
            flow = self._pairs.get(pair_id)
        return flow.to_dict() if flow else None

    # ── Inbound frame handling ──────────────────────────────────────────────

    def _handle_frame(self, payload: dict[str, Any], address: str) -> None:
        if not isinstance(payload, dict):
            return
        if payload.get("magic") != PROTOCOL_MAGIC:
            return
        # Unwrap encrypted envelopes first; if the keystore can't decrypt,
        # the frame is dropped (rather than silently treated as plaintext —
        # that would defeat encryption).
        if payload.get("kind") == "ENC":
            inner = self._try_decrypt_envelope(payload)
            if inner is None:
                self._record_event(
                    "frame.decrypt_failed",
                    {"sender_id": payload.get("sender_id")},
                )
                return
            payload = inner
        kind = payload.get("kind")
        sender_id = _truncate(payload.get("device_id"))
        if not sender_id or sender_id == self.device_id:
            return  # ignore our own broadcasts
        if kind == HELLO_KIND:
            self._on_hello(payload, address)
        elif kind == GOODBYE_KIND:
            self._on_goodbye(payload)
        elif kind == PAIR_REQ_KIND:
            self._on_pair_req(payload, address)
        elif kind == PAIR_ACK_KIND:
            self._on_pair_ack(payload)
        # Unknown kinds are ignored — forward-compat.

    def _try_decrypt_envelope(
        self, envelope: dict[str, Any]
    ) -> dict[str, Any] | None:
        if self.keystore is None:
            return None
        try:
            from anion_cross_device_crypto import decrypt_frame
        except ImportError:
            return None
        return decrypt_frame(self.keystore, envelope)

    def _maybe_encrypt(
        self, peer_id: str, inner: dict[str, Any]
    ) -> dict[str, Any]:
        """If we have a public key for ``peer_id``, wrap ``inner`` in an
        ENC envelope. Otherwise return ``inner`` unchanged so backward-
        compat with un-keyed peers still works."""
        if self.keystore is None or not peer_id:
            return inner
        try:
            from anion_cross_device_crypto import encrypt_frame
        except ImportError:
            return inner
        envelope = encrypt_frame(self.keystore, peer_id, inner)
        return envelope if envelope is not None else inner

    def _on_hello(self, payload: dict[str, Any], address: str) -> None:
        sender_id = _truncate(payload.get("device_id"))
        now = self.clock()
        # Remember peer pubkey if advertised. Conflict (key rotation
        # without re-pair) is treated as a plain warning recorded to the
        # timeline; the peer is not auto-distrusted because legitimate
        # key rotations exist (re-install, lost private key).
        pubkey_b64 = _truncate(payload.get("pubkey")) or None
        if pubkey_b64 and self.keystore is not None:
            try:
                ok = self.keystore.remember_peer_pubkey(sender_id, pubkey_b64)
                if not ok:
                    self._record_event(
                        "peer.pubkey_conflict",
                        {"device_id": sender_id},
                    )
            except Exception as exc:
                logger.debug("remember_peer_pubkey failed: %s", exc)
        with self._lock:
            existing = self._peers.get(sender_id)
            peer = Peer(
                device_id=sender_id,
                device_name=_truncate(payload.get("device_name")) or sender_id[:8],
                device_role=_truncate(payload.get("device_role")) or "desktop",
                address=address or (existing.address if existing else ""),
                port=int(payload.get("port") or self.port),
                fingerprint=_truncate(payload.get("fingerprint"))
                or _stable_fingerprint(sender_id),
                last_seen=now,
                trust_level=existing.trust_level if existing else 0,
                paired_at=existing.paired_at if existing else None,
                pubkey_b64=pubkey_b64 or (existing.pubkey_b64 if existing else None),
            )
            self._peers[sender_id] = peer
            new_peer = existing is None
        if new_peer:
            self._record_event(
                "peer.discovered",
                {
                    "device_id": peer.device_id,
                    "device_name": peer.device_name,
                    "address": peer.address,
                    "encrypted": bool(pubkey_b64),
                },
            )

    def _on_goodbye(self, payload: dict[str, Any]) -> None:
        sender_id = _truncate(payload.get("device_id"))
        with self._lock:
            peer = self._peers.pop(sender_id, None)
        if peer is not None:
            self._record_event(
                "peer.left",
                {"device_id": peer.device_id, "device_name": peer.device_name},
            )

    def _on_pair_req(self, payload: dict[str, Any], address: str) -> None:
        target_id = _truncate(payload.get("target_id"))
        if target_id != self.device_id:
            return
        sender_id = _truncate(payload.get("device_id"))
        pair_id = _truncate(payload.get("pair_id")) or uuid.uuid4().hex
        # We don't auto-accept; we just record an "incoming" flow whose pin is
        # generated on this side as well — UX shows the pin to the peer for
        # them to type into the initiator. We use sender_id as peer.
        with self._lock:
            # Don't double-record an existing incoming flow.
            for f in self._pairs.values():
                if (
                    f.pair_id == pair_id
                    and f.direction == "incoming"
                    and f.peer_id == sender_id
                ):
                    return
            pin = _generate_pin(self.rng)
            flow = PairFlow(
                pair_id=pair_id,
                peer_id=sender_id,
                pin=pin,
                started_at=self.clock(),
                state=PAIR_STATE_PENDING,
                direction="incoming",
                peer_fingerprint=_truncate(payload.get("fingerprint")) or None,
            )
            self._pairs[pair_id] = flow
        self._record_event(
            "pair.incoming",
            {
                "pair_id": pair_id,
                "peer_id": sender_id,
                "address": address,
            },
        )

    def _on_pair_ack(self, payload: dict[str, Any]) -> None:
        pair_id = _truncate(payload.get("pair_id"))
        accepted = bool(payload.get("accepted"))
        with self._lock:
            flow = self._pairs.get(pair_id)
            if flow is None:
                return
            if flow.state != PAIR_STATE_PENDING:
                return
            if accepted:
                flow.state = PAIR_STATE_TRUSTED
                flow.completed_at = self.clock()
                peer = self._peers.get(flow.peer_id)
                if peer is not None:
                    peer.trust_level = 2
                    peer.paired_at = flow.completed_at
            else:
                flow.state = PAIR_STATE_REJECTED
                flow.completed_at = self.clock()
                flow.error = "peer rejected"
        self._record_event(
            "pair.trusted" if accepted else "pair.rejected",
            {"pair_id": pair_id, "peer_id": flow.peer_id},
        )

    # ── Background loops ────────────────────────────────────────────────────

    def _announce_loop(self) -> None:
        # Fire one immediately so peers see us fast.
        self.announce_once()
        while not self._stop_event.is_set():
            now = self.clock()
            if (now - self._last_announce_at) >= self.announce_interval:
                self.announce_once()
            self._stop_event.wait(timeout=min(0.5, self.announce_interval))

    def _receive_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                self.poll_once(timeout=0.5)
            except Exception as exc:  # pragma: no cover - defensive
                logger.debug("receive loop: %s", exc)
                self._stop_event.wait(timeout=0.5)

    # ── Internals ───────────────────────────────────────────────────────────

    def _frame(
        self, kind: str, *, extra: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        out = {
            "magic": PROTOCOL_MAGIC,
            "kind": kind,
            "device_id": self.device_id,
            "device_name": self.device_name,
            "device_role": self.device_role,
            "fingerprint": self.fingerprint,
            "port": self.port,
            "ts": self.clock(),
        }
        # Advertise our public key on HELLO so peers can encrypt subsequent
        # pair frames to us. Other frame kinds do not carry the pubkey to
        # keep them small and avoid bandwidth waste.
        if kind == HELLO_KIND and self.keystore is not None:
            try:
                pk = getattr(self.keystore, "public_key_b64", None)
                if pk:
                    out["pubkey"] = pk
            except Exception:
                pass
        if extra:
            for k, v in extra.items():
                if k in out:
                    continue
                out[k] = v
        return out

    def _expire_pairs(self) -> int:
        now = self.clock()
        expired = 0
        with self._lock:
            for pid, flow in list(self._pairs.items()):
                if flow.is_expired(now, self.pair_ttl):
                    flow.state = PAIR_STATE_EXPIRED
                    flow.completed_at = now
                    flow.error = "ttl exceeded"
                    expired += 1
                    self._record_event_unlocked(
                        "pair.expired", {"pair_id": pid}
                    )
        return expired

    def _record_event(self, kind: str, payload: dict[str, Any]) -> None:
        if self.timeline_recorder is None:
            return
        try:
            self.timeline_recorder(kind, payload)
        except Exception as exc:
            logger.debug("timeline_recorder failed: %s", exc)

    def _record_event_unlocked(self, kind: str, payload: dict[str, Any]) -> None:
        # Same as _record_event; named to clarify it's safe to call inside the
        # already-held lock.
        self._record_event(kind, payload)


# ─────────────────────────────────────────────────────────────────────────────
# Convenience module-level surface
# ─────────────────────────────────────────────────────────────────────────────


def build_default_engine(
    *,
    device_id: str | None = None,
    device_name: str | None = None,
    device_role: str = "desktop",
    timeline_recorder: Callable[[str, dict[str, Any]], None] | None = None,
    device_engine: Any = None,
    transport: DiscoveryTransport | None = None,
) -> CrossDevicePairEngine:
    """Build a sensible default engine for production wiring.

    Parameters left as ``None`` are filled in:
      * ``device_id``: from ``~/.config/anion/device_id`` (created if missing).
      * ``device_name``: from ``socket.gethostname()`` (fallback ``"anion"``).
      * ``transport``: ``UDPDiscoveryTransport`` on the default port.
    """
    if not device_id:
        try:
            from assistant.cross_device import get_device_id  # type: ignore

            device_id = get_device_id()
        except Exception:
            device_id = str(uuid.uuid4())
    if not device_name:
        try:
            device_name = socket.gethostname() or "anion"
        except Exception:
            device_name = "anion"
    if transport is None:
        transport = UDPDiscoveryTransport(port=DEFAULT_DISCOVERY_PORT)
    return CrossDevicePairEngine(
        device_id=device_id,
        device_name=device_name,
        device_role=device_role,
        transport=transport,
        device_engine=device_engine,
        timeline_recorder=timeline_recorder,
    )
