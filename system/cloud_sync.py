#!/usr/bin/env python3
"""
cloud_sync.py — Phase Cx-Cloud: Firestore-based cross-device sync engine

Uses the Firebase Firestore REST API directly (zero Python SDK dependencies)
to push/pull device state. This module is the cloud counterpart to the
existing LAN-based DataPlane — it reuses the same CrossDeviceEngine for
LWW merge, but transports state through Firestore instead of UDP frames.

Architecture:
    1. Export local state → build sync envelope
    2. PUT to Firestore: /users/{uid}/devices/{device_id}
    3. GET from Firestore: /users/{uid}/devices (all peers)
    4. For each peer: engine.apply_state_items(items) — LWW merge
    5. Update heartbeat for online/offline detection

Firestore Document Structure:
    /users/{uid}/
        profile: { email, displayName, lastSeen, device_count }
        devices/{device_id}: {
            device_name, device_role, last_active,
            threads, goals, aria_state, continuity, preferences,
            heartbeat
        }

Security: All requests use the Firebase ID token for authentication.
Firestore rules enforce request.auth.uid == userId.
"""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import threading
import time
import urllib.error
import urllib.request
from typing import Any

logger = logging.getLogger("anion-cloud-sync")

# Firestore project config — matches the frontend firebase.ts
FIREBASE_PROJECT_ID = "anion-de370"
FIRESTORE_BASE = f"https://firestore.googleapis.com/v1/projects/{FIREBASE_PROJECT_ID}/databases/(default)/documents"

# Sync interval
DEFAULT_SYNC_INTERVAL_SEC = 30.0
HEARTBEAT_INTERVAL_SEC = 60.0


# ─── Firestore REST Helpers ──────────────────────────────────────────


def _firestore_headers(id_token: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {id_token}",
        "Content-Type": "application/json",
    }


def _to_firestore_value(val: Any) -> dict:
    """Convert a Python value to a Firestore Value object."""
    if val is None:
        return {"nullValue": None}
    if isinstance(val, bool):
        return {"booleanValue": val}
    if isinstance(val, int):
        return {"integerValue": str(val)}
    if isinstance(val, float):
        return {"doubleValue": val}
    if isinstance(val, str):
        return {"stringValue": val}
    if isinstance(val, list):
        return {"arrayValue": {"values": [_to_firestore_value(v) for v in val]}}
    if isinstance(val, dict):
        return {"mapValue": {"fields": {k: _to_firestore_value(v) for k, v in val.items()}}}
    return {"stringValue": str(val)}


def _from_firestore_value(val: dict) -> Any:
    """Convert a Firestore Value object back to Python."""
    if "nullValue" in val:
        return None
    if "booleanValue" in val:
        return val["booleanValue"]
    if "integerValue" in val:
        return int(val["integerValue"])
    if "doubleValue" in val:
        return val["doubleValue"]
    if "stringValue" in val:
        return val["stringValue"]
    if "arrayValue" in val:
        return [_from_firestore_value(v) for v in val["arrayValue"].get("values", [])]
    if "mapValue" in val:
        return {k: _from_firestore_value(v) for k, v in val["mapValue"].get("fields", {}).items()}
    return None


def _from_firestore_doc(doc: dict) -> dict[str, Any]:
    """Extract fields from a Firestore document response."""
    fields = doc.get("fields", {})
    return {k: _from_firestore_value(v) for k, v in fields.items()}


def _firestore_request(
    method: str,
    path: str,
    id_token: str,
    body: dict | None = None,
    timeout: float = 15.0,
) -> dict | None:
    """Make an authenticated Firestore REST API request."""
    url = f"{FIRESTORE_BASE}/{path}"
    headers = _firestore_headers(id_token)

    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")

    req = urllib.request.Request(url, data=data, headers=headers, method=method)

    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        body_text = ""
        try:
            body_text = e.read().decode("utf-8", errors="replace")[:500]
        except Exception:
            pass
        logger.warning("Firestore %s %s → %s: %s", method, path, e.code, body_text)
        return None
    except Exception as e:
        logger.debug("Firestore request failed: %s", e)
        return None


def firestore_set_doc(
    path: str, fields: dict[str, Any], id_token: str
) -> bool:
    """Create or overwrite a Firestore document."""
    body = {
        "fields": {k: _to_firestore_value(v) for k, v in fields.items()}
    }
    # PATCH with updateMask covers create + update
    # Use all field names as the mask
    mask_params = "&".join(f"updateMask.fieldPaths={k}" for k in fields)
    full_path = f"{path}?{mask_params}" if mask_params else path
    result = _firestore_request("PATCH", full_path, id_token, body)
    return result is not None


def firestore_get_doc(path: str, id_token: str) -> dict[str, Any] | None:
    """Read a single Firestore document."""
    result = _firestore_request("GET", path, id_token)
    if result and "fields" in result:
        return _from_firestore_doc(result)
    return None


def firestore_list_docs(
    collection_path: str, id_token: str
) -> list[dict[str, Any]]:
    """List all documents in a Firestore collection."""
    result = _firestore_request("GET", collection_path, id_token)
    if not result:
        return []
    docs = result.get("documents", [])
    output = []
    for doc in docs:
        data = _from_firestore_doc(doc)
        # Extract document ID from the name
        name = doc.get("name", "")
        doc_id = name.rsplit("/", 1)[-1] if name else ""
        data["_doc_id"] = doc_id
        output.append(data)
    return output


def firestore_delete_doc(path: str, id_token: str) -> bool:
    """Delete a Firestore document."""
    result = _firestore_request("DELETE", path, id_token)
    return True  # DELETE returns empty on success


# ─── State Collector ─────────────────────────────────────────────────


def collect_local_state(conn: sqlite3.Connection | None = None) -> dict[str, Any]:
    """Gather the current device's sync-worthy state from local SQLite.

    This is the "what gets synced" envelope — threads, goals, ARIA items,
    continuity entries, and preferences. Raw files and embeddings stay local.
    """
    state: dict[str, Any] = {
        "collected_at": time.time(),
        "threads": [],
        "goals": [],
        "aria": {},
        "continuity": [],
        "preferences": {},
        "model_roles": {},
        "model_roles_mtime": 0,
        "cross_device_items": [],
    }

    if not conn:
        return state

    try:
        # Semantic threads
        cur = conn.cursor()
        try:
            rows = cur.execute(
                "SELECT id, slug, thread_name, status, key_files, workspace, "
                "last_active, progress, importance "
                "FROM semantic_threads ORDER BY last_active DESC LIMIT 50"
            ).fetchall()
            for r in rows:
                state["threads"].append({
                    "id": r[0],
                    "slug": r[1],
                    "name": r[2],
                    "status": r[3],
                    "key_files": json.loads(r[4]) if r[4] else [],
                    "workspace": r[5] or "",
                    "last_active": r[6],
                    "progress": r[7] or 0,
                    "importance": r[8] or 0,
                })
        except Exception as e:
            logger.debug("collect threads failed: %s", e)

        # Goals
        try:
            rows = cur.execute(
                "SELECT id, title, status, progress, linked_threads, blockers "
                "FROM goals ORDER BY rowid DESC LIMIT 20"
            ).fetchall()
            for r in rows:
                state["goals"].append({
                    "id": r[0],
                    "title": r[1],
                    "status": r[2],
                    "progress": r[3] or 0,
                    "linked_threads": json.loads(r[4]) if r[4] else [],
                    "blockers": json.loads(r[5]) if r[5] else [],
                })
        except Exception as e:
            logger.debug("collect goals failed: %s", e)

        # Cross-device activity items (for DataPlane merge)
        try:
            from assistant.cross_device import CrossDeviceEngine
            engine = CrossDeviceEngine(conn)
            state["cross_device_items"] = engine.export_state_items()
        except Exception as e:
            logger.debug("collect cross_device_items failed: %s", e)

    except Exception as e:
        logger.debug("collect_local_state failed: %s", e)

    # Media Player State
    try:
        from assistant.media_player import MEDIA_FILE
        if os.path.exists(MEDIA_FILE):
            with open(MEDIA_FILE, "r") as f:
                state["media"] = json.load(f)
            state["media_mtime"] = os.path.getmtime(MEDIA_FILE)
    except Exception as e:
        logger.debug("collect media failed: %s", e)

    # Pomodoro State
    try:
        from assistant.pomodoro import STATE_FILE as POM_FILE
        if os.path.exists(POM_FILE):
            with open(POM_FILE, "r") as f:
                state["pomodoro"] = json.load(f)
            state["pomodoro_mtime"] = os.path.getmtime(POM_FILE)
    except Exception as e:
        logger.debug("collect pomodoro failed: %s", e)

    # Model Roles
    try:
        from model_hub import ROLES_PATH
        if os.path.exists(ROLES_PATH):
            with open(ROLES_PATH, "r") as f:
                state["model_roles"] = json.load(f)
            state["model_roles_mtime"] = os.path.getmtime(ROLES_PATH)
    except Exception as e:
        logger.debug("collect model_roles failed: %s", e)

    # ARIA state from aria.db
    try:
        from assistant.aria_db import get_conn as get_aria_conn
        aria_conn = get_aria_conn()

        # Reminders
        try:
            rows = aria_conn.execute(
                "SELECT id, text, due_at, status FROM reminders "
                "WHERE status = 'pending' ORDER BY due_at LIMIT 20"
            ).fetchall()
            state["aria"]["reminders"] = [dict(r) for r in rows]
        except Exception:
            state["aria"]["reminders"] = []

        # Todos
        try:
            rows = aria_conn.execute(
                "SELECT id, text, status, linked_thread FROM todos "
                "WHERE status = 'open' ORDER BY rowid DESC LIMIT 30"
            ).fetchall()
            state["aria"]["todos"] = [dict(r) for r in rows]
        except Exception:
            state["aria"]["todos"] = []

        # Memories
        try:
            rows = aria_conn.execute(
                "SELECT id, content, created_at, source FROM memories "
                "ORDER BY id DESC LIMIT 50"
            ).fetchall()
            state["aria"]["memories"] = [dict(r) for r in rows]
        except Exception:
            state["aria"]["memories"] = []

    except Exception as e:
        logger.debug("collect ARIA state failed: %s", e)

    return state


# ─── Cloud Sync Engine ───────────────────────────────────────────────


class CloudSyncEngine:
    """Periodically syncs local state to/from Firestore.

    Uses the existing CrossDeviceEngine's LWW merge for conflict resolution.
    Firestore is a dumb relay — all intelligence stays local.
    """

    def __init__(
        self,
        conn: sqlite3.Connection | None = None,
        *,
        sync_interval: float = DEFAULT_SYNC_INTERVAL_SEC,
    ):
        self._conn = conn
        self._sync_interval = sync_interval
        self._thread: threading.Thread | None = None
        self._stop_event = threading.Event()
        self._last_push: float = 0
        self._last_pull: float = 0
        self._last_error: str | None = None
        self._sync_count = 0
        self._cached_peers = []
        self._lock = threading.RLock()

    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> bool:
        """Start the background sync loop."""
        if self.is_running:
            return True

        from user_profile import is_signed_in
        if not is_signed_in():
            logger.info("CloudSync: not signed in, skipping start")
            return False

        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._sync_loop,
            name="anion-cloud-sync",
            daemon=True,
        )
        self._thread.start()
        logger.info("CloudSync: started (interval=%ds)", self._sync_interval)
        return True

    def stop(self) -> None:
        """Stop the background sync loop."""
        self._stop_event.set()
        t = self._thread
        self._thread = None
        if t and t.is_alive():
            t.join(timeout=3.0)
        logger.info("CloudSync: stopped")

    def get_status(self) -> dict[str, Any]:
        """Return current sync status for the API."""
        return {
            "running": self.is_running,
            "last_push": self._last_push,
            "last_pull": self._last_pull,
            "last_error": self._last_error,
            "sync_count": self._sync_count,
        }

    def force_push(self) -> dict[str, Any]:
        """Manually trigger an immediate push."""
        return self._do_push()

    def force_pull(self) -> dict[str, Any]:
        """Manually trigger an immediate pull."""
        return self._do_pull()

    def list_cloud_peers(self) -> list[dict[str, Any]]:
        """Return the list of peers discovered via Firestore."""
        with self._lock:
            return list(self._cached_peers)

    # ─── Internal Loop ───

    def _sync_loop(self) -> None:
        """Background loop: push then pull every sync_interval seconds."""
        while not self._stop_event.is_set():
            try:
                self._do_push()
                self._do_pull()
                self._sync_count += 1
                self._last_error = None
            except Exception as e:
                self._last_error = str(e)
                logger.warning("CloudSync cycle failed: %s", e)

            self._stop_event.wait(self._sync_interval)

    def _do_push(self) -> dict[str, Any]:
        """Push local state to Firestore."""
        from user_profile import get_uid, get_id_token
        from assistant.cross_device import get_device_id

        uid = get_uid()
        id_token = get_id_token()
        if not uid or not id_token:
            return {"ok": False, "reason": "not signed in"}

        device_id = get_device_id()
        state = collect_local_state(self._conn)

        # Build the Firestore document
        doc_fields = {
            "device_id": device_id,
            "device_name": _get_device_name(),
            "device_role": _get_device_role(),
            "last_active": time.time(),
            "heartbeat": time.time(),
            "state_json": json.dumps(state, default=str),
            "thread_count": len(state.get("threads", [])),
            "goal_count": len(state.get("goals", [])),
        }

        path = f"users/{uid}/devices/{device_id}"
        ok = firestore_set_doc(path, doc_fields, id_token)

        if ok:
            self._last_push = time.time()
            # Also update user profile doc
            firestore_set_doc(f"users/{uid}/profile/info", {
                "email": _get_user_email(),
                "display_name": _get_user_display_name(),
                "last_seen": time.time(),
                "device_count": 1,  # Will be updated on pull
            }, id_token)

        return {"ok": ok, "device_id": device_id, "ts": time.time()}

    def _do_pull(self) -> dict[str, Any]:
        """Pull peer device states from Firestore and apply LWW merge."""
        from user_profile import get_uid, get_id_token
        from assistant.cross_device import get_device_id, CrossDeviceEngine

        uid = get_uid()
        id_token = get_id_token()
        if not uid or not id_token:
            return {"ok": False, "reason": "not signed in"}

        device_id = get_device_id()

        # List all devices for this user
        docs = firestore_list_docs(f"users/{uid}/devices", id_token)
        if not docs:
            return {"ok": True, "peers": 0, "applied": 0}

        total_applied = 0
        total_skipped = 0
        peer_count = 0
        cloud_peers = []

        for doc in docs:
            peer_device_id = doc.get("_doc_id", "")
            if peer_device_id == device_id:
                continue  # Skip our own document

            peer_count += 1

            # Parse the state JSON
            state_json = doc.get("state_json", "")
            if not state_json:
                continue

            try:
                peer_state = json.loads(state_json) if isinstance(state_json, str) else state_json
            except Exception:
                continue

            cloud_peers.append({
                "device_id": peer_device_id,
                "device_name": doc.get("device_name", peer_device_id[:8]),
                "device_role": doc.get("device_role", "unknown"),
                "address": "cloud-sync",
                "port": 0,
                "fingerprint": "cloud",
                "last_seen": doc.get("heartbeat", 0),
                "trust_level": 2, # Fully trusted since it's via Firebase Auth
                "paired_at": doc.get("heartbeat", 0),
                "age_seconds": time.time() - doc.get("heartbeat", 0),
                "stale": False,
                "is_cloud": True,
            })

            # Apply cross-device items via LWW merge
            cross_items = peer_state.get("cross_device_items", [])
            if cross_items and self._conn:
                try:
                    engine = CrossDeviceEngine(self._conn)
                    result = engine.apply_state_items(cross_items)
                    total_applied += result.get("applied", 0)
                    total_skipped += result.get("skipped", 0)
                except Exception as e:
                    logger.debug("apply peer items failed: %s", e)

            # Record the peer's thread activity for resume detection
            if self._conn:
                try:
                    engine = CrossDeviceEngine(self._conn)
                    for thread in peer_state.get("threads", []):
                        engine.record_thread_activity(
                            thread.get("id", ""),
                            {
                                "files": thread.get("key_files", []),
                                "confidence": 1.0,
                                "workspace": thread.get("workspace", ""),
                            },
                        )
                except Exception as e:
                    logger.debug("record peer threads failed: %s", e)

            # Apply model roles if they are newer
            peer_roles = peer_state.get("model_roles")
            peer_roles_mtime = peer_state.get("model_roles_mtime", 0)
            if peer_roles and isinstance(peer_roles, dict):
                try:
                    from model_hub import ROLES_PATH, ModelHub
                    local_mtime = os.path.getmtime(ROLES_PATH) if os.path.exists(ROLES_PATH) else 0
                    if peer_roles_mtime > local_mtime:
                        hub = ModelHub()
                        for role, model in peer_roles.items():
                            hub.assign_role(role, model)
                        
                        # Match the mtime so we don't get stuck in a sync loop
                        if os.path.exists(ROLES_PATH):
                            os.utime(ROLES_PATH, (peer_roles_mtime, peer_roles_mtime))
                        logger.info(f"Updated local model roles from cloud sync (peer: {peer_device_id}).")
                except Exception as e:
                    logger.debug("apply peer model_roles failed: %s", e)

            # Apply media state if newer
            peer_media = peer_state.get("media")
            peer_media_mtime = peer_state.get("media_mtime", 0)
            if peer_media and isinstance(peer_media, dict):
                try:
                    from assistant.media_player import MEDIA_FILE
                    local_mtime = os.path.getmtime(MEDIA_FILE) if os.path.exists(MEDIA_FILE) else 0
                    if peer_media_mtime > local_mtime:
                        os.makedirs(os.path.dirname(MEDIA_FILE), exist_ok=True)
                        with open(MEDIA_FILE, "w") as f:
                            json.dump(peer_media, f, indent=2)
                        os.utime(MEDIA_FILE, (peer_media_mtime, peer_media_mtime))
                        logger.info(f"Updated local media state from cloud sync (peer: {peer_device_id}).")
                except Exception as e:
                    logger.debug("apply peer media failed: %s", e)

            # Apply pomodoro state if newer
            peer_pomodoro = peer_state.get("pomodoro")
            peer_pomodoro_mtime = peer_state.get("pomodoro_mtime", 0)
            if peer_pomodoro and isinstance(peer_pomodoro, dict):
                try:
                    from assistant.pomodoro import STATE_FILE as POM_FILE
                    local_mtime = os.path.getmtime(POM_FILE) if os.path.exists(POM_FILE) else 0
                    if peer_pomodoro_mtime > local_mtime:
                        os.makedirs(os.path.dirname(POM_FILE), exist_ok=True)
                        with open(POM_FILE, "w") as f:
                            json.dump(peer_pomodoro, f, indent=2)
                        os.utime(POM_FILE, (peer_pomodoro_mtime, peer_pomodoro_mtime))
                        logger.info(f"Updated local pomodoro state from cloud sync (peer: {peer_device_id}).")
                except Exception as e:
                    logger.debug("apply peer pomodoro failed: %s", e)

        with self._lock:
            self._cached_peers = cloud_peers

        self._last_pull = time.time()
        return {
            "ok": True,
            "peers": peer_count,
            "applied": total_applied,
            "skipped": total_skipped,
        }


# ─── Device identity helpers ─────────────────────────────────────────


def _get_device_name() -> str:
    """Best-effort human-readable device name."""
    import platform
    return platform.node() or "anion-device"


def _get_device_role() -> str:
    """Best-effort device role detection."""
    import platform
    system = platform.system().lower()
    if system == "linux":
        # Check for laptop indicators
        bat_path = "/sys/class/power_supply"
        if os.path.exists(bat_path):
            entries = os.listdir(bat_path)
            if any("BAT" in e for e in entries):
                return "laptop"
        return "desktop"
    elif system == "darwin":
        return "laptop"  # Most Macs are laptops
    return "desktop"


def _get_user_email() -> str:
    from user_profile import get_current_user
    user = get_current_user()
    return user.get("email", "") if user else ""


def _get_user_display_name() -> str:
    from user_profile import get_current_user
    user = get_current_user()
    return user.get("display_name", "") if user else ""


# ─── Module-level singleton ──────────────────────────────────────────

_engine: CloudSyncEngine | None = None
_engine_lock = threading.Lock()


def get_sync_engine(conn: sqlite3.Connection | None = None) -> CloudSyncEngine:
    """Get or create the global CloudSyncEngine singleton."""
    global _engine
    with _engine_lock:
        if _engine is None:
            _engine = CloudSyncEngine(conn)
        return _engine


def start_sync(conn: sqlite3.Connection | None = None) -> bool:
    """Convenience: start the global sync engine."""
    engine = get_sync_engine(conn)
    return engine.start()


def stop_sync() -> None:
    """Convenience: stop the global sync engine."""
    global _engine
    with _engine_lock:
        if _engine:
            _engine.stop()
