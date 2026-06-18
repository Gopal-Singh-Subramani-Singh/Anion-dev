#!/usr/bin/env python3
"""
Anion Phase 9: Reliable Structured State Sync Service

Syncs lightweight metadata between trusted devices.
Local-first over trusted mesh network (Tailscale/WireGuard compatible).

Phase 9 enhancements:
  - Idempotent sync (payload hash deduplication)
  - Sync cursor for incremental sync per device
  - Exponential backoff retry logic
  - Real conflict resolution (LWW with timestamp, merge for facts, append dedup)
  - Conflict logging & observability
  - Debug mode

D-Bus: org.anion.v1.Sync
"""

import datetime as dt
import hashlib
import json
import os
import sys

import gi

gi.require_version('GLib', '2.0')
from gi.repository import GLib
from pydbus import SessionBus
from pydbus.generic import signal

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from anion_ct import EventLogger

# Phase Cx-D: Cross-device encrypted data plane
try:
    from anion_cross_device_crypto import KeyStore
    from anion_cross_device_dataplane import DataPlane
    HAS_DATAPLANE = True
except ImportError:
    HAS_DATAPLANE = False
    DataPlane = None
    KeyStore = None


def _iso_now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _parse_iso(ts: str) -> dt.datetime | None:
    """Parse an ISO timestamp string to datetime."""
    try:
        return dt.datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc)
    except (ValueError, TypeError):
        return None


# Sync categories with their conflict resolution strategy
SYNC_CATEGORIES = {
    "workspace_pointer":    {"conflict": "lww",    "description": "Active workspace pointer"},
    "pinned_workspace":     {"conflict": "lww",    "description": "Pinned workspace ID"},
    "workspace_metadata":   {"conflict": "lww",    "description": "Workspace names & metadata"},
    "intent_history":       {"conflict": "append", "description": "Recent intent summaries"},
    "snapshot_metadata":    {"conflict": "append", "description": "Snapshot metadata"},
    "clipboard":            {"conflict": "lww",    "description": "Clipboard state"},
    "preferences":          {"conflict": "lww",    "description": "User preferences"},
    "memory_facts":         {"conflict": "merge",  "description": "Long-term memory facts"},
}

# Default config path
SYNC_CONFIG_PATH = os.path.expanduser("~/.anion/sync_config.json")

# Retry constants
MAX_RETRIES = 5
RETRY_BASE_DELAY_S = 1  # 1 second base

# Dedup window (seconds)
DEDUP_WINDOW_S = 300


def load_sync_config() -> dict:
    """Load sync config from disk (which categories are enabled)."""
    defaults = {cat: False for cat in SYNC_CATEGORIES}
    defaults["_global_enabled"] = False
    if os.path.isfile(SYNC_CONFIG_PATH):
        try:
            with open(SYNC_CONFIG_PATH) as f:
                stored = json.load(f)
                defaults.update(stored)
        except Exception:
            pass
    return defaults


def save_sync_config(config: dict):
    os.makedirs(os.path.dirname(SYNC_CONFIG_PATH), exist_ok=True)
    with open(SYNC_CONFIG_PATH, "w") as f:
        json.dump(config, f, indent=2)


class SyncEngine:
    """Core sync logic: idempotent payloads, conflict resolution, retry, cursor tracking."""

    def __init__(self, logger: EventLogger, bus=None, config_path: str = ""):
        self.logger = logger
        self.bus = bus
        self._config_path = config_path or SYNC_CONFIG_PATH
        self.config = self._load_config()
        # Phase Cx-D: Initialize data plane for encrypted cross-device state transfer
        self._dataplane = None
        if HAS_DATAPLANE:
            try:
                keystore = KeyStore()
                self._dataplane = DataPlane(self, keystore, device_id=self._get_local_device_id())
                self.logger.log_event("system", "sync.dataplane_init", {"status": "ok"})
            except Exception as e:
                self.logger.log_event("system", "sync.dataplane_init", {"status": "failed", "error": str(e)})
                self._dataplane = None

    def _load_config(self) -> dict:
        defaults = {cat: False for cat in SYNC_CATEGORIES}
        defaults["_global_enabled"] = False
        if os.path.isfile(self._config_path):
            try:
                with open(self._config_path) as f:
                    stored = json.load(f)
                    defaults.update(stored)
            except Exception:
                pass
        return defaults

    def _save_config(self):
        os.makedirs(os.path.dirname(self._config_path), exist_ok=True)
        with open(self._config_path, "w") as f:
            json.dump(self.config, f, indent=2)

    def is_enabled(self) -> bool:
        return bool(self.config.get("_global_enabled", False))

    def is_category_enabled(self, category: str) -> bool:
        return bool(self.config.get(category, False))

    def set_category_enabled(self, category: str, enabled: bool) -> bool:
        if category not in SYNC_CATEGORIES:
            return False
        self.config[category] = enabled
        self._save_config()
        return True

    def set_global_enabled(self, enabled: bool):
        self.config["_global_enabled"] = enabled
        self._save_config()

    # ── Idempotency ──

    def _compute_payload_hash(self, device_id: str, category: str, data_json: str) -> str:
        """SHA256 hash of canonical (device_id, category, data) for deduplication."""
        canonical = json.dumps(
            {"device_id": device_id, "category": category, "data": data_json},
            sort_keys=True
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def _is_duplicate_payload(self, device_id: str, category: str, data_str: str) -> bool:
        """Check if this exact payload was already processed within the dedup window."""
        cutoff = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(seconds=DEDUP_WINDOW_S)).strftime("%Y-%m-%dT%H:%M:%SZ")
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute(
                """SELECT COUNT(*) FROM sync_state
                   WHERE device_id=? AND category=? AND data_json=? AND ts >= ? AND status='completed'""",
                (device_id, category, data_str, cutoff)
            )
            count = cur.fetchone()[0]
        return count > 0

    # ── Sync Cursor ──

    def get_sync_cursor(self, device_id: str) -> dict:
        """Get the sync cursor for a device."""
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute("SELECT * FROM sync_cursor WHERE device_id=?", (device_id,))
            row = cur.fetchone()
            if row:
                return dict(row)
        return {"device_id": device_id, "last_synced_event_id": 0, "last_sync_ts": "", "sync_success_count": 0, "sync_failure_count": 0}

    def update_sync_cursor(self, device_id: str, event_id: int = 0):
        """Update the sync cursor after a successful sync."""
        now = _iso_now()
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute(
                """INSERT INTO sync_cursor(device_id, last_synced_event_id, last_sync_ts, sync_success_count)
                   VALUES (?, ?, ?, 1)
                   ON CONFLICT(device_id) DO UPDATE SET
                   last_synced_event_id = MAX(last_synced_event_id, ?),
                   last_sync_ts = ?,
                   sync_success_count = sync_success_count + 1""",
                (device_id, event_id, now, event_id, now)
            )
            self.logger._conn.commit()

    def _increment_failure_count(self, device_id: str):
        """Increment the failure count for a device's sync cursor."""
        now = _iso_now()
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute(
                """INSERT INTO sync_cursor(device_id, last_synced_event_id, last_sync_ts, sync_failure_count)
                   VALUES (?, 0, ?, 1)
                   ON CONFLICT(device_id) DO UPDATE SET
                   sync_failure_count = sync_failure_count + 1""",
                (device_id, now)
            )
            self.logger._conn.commit()

    # ── Sync Status ──

    def get_sync_status(self) -> dict:
        """Return full sync status: enabled categories, last sync times, per-device info."""
        categories = {}
        for cat, meta in SYNC_CATEGORIES.items():
            categories[cat] = {
                "enabled": self.is_category_enabled(cat),
                "conflict_strategy": meta["conflict"],
                "description": meta["description"],
                "last_sync": self._get_last_sync_ts(cat),
            }

        # Per-device status
        devices = {}
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute("SELECT * FROM sync_cursor ORDER BY last_sync_ts DESC")
            for row in cur.fetchall():
                devices[row["device_id"]] = {
                    "last_synced_event_id": row["last_synced_event_id"],
                    "last_sync_ts": row["last_sync_ts"],
                    "sync_success_count": row["sync_success_count"],
                    "sync_failure_count": row["sync_failure_count"],
                }

        # Conflict count
        conflict_count = 0
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute("SELECT COUNT(*) FROM sync_conflicts")
            conflict_count = cur.fetchone()[0]

        # Pending retries
        pending_retries = 0
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute("SELECT COUNT(*) FROM sync_retry_queue WHERE status='pending'")
            pending_retries = cur.fetchone()[0]

        return {
            "global_enabled": self.is_enabled(),
            "categories": categories,
            "devices": devices,
            "conflict_count": conflict_count,
            "pending_retries": pending_retries,
        }

    def get_sync_log(self, limit: int = 20) -> list[dict]:
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute(
                "SELECT * FROM sync_state ORDER BY ts DESC LIMIT ?",
                (limit,)
            )
            return [dict(r) for r in cur.fetchall()]

    # ── Conflict Log ──

    def get_conflict_log(self, limit: int = 20) -> list[dict]:
        """Get recent sync conflicts."""
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute(
                "SELECT * FROM sync_conflicts ORDER BY ts DESC LIMIT ?",
                (limit,)
            )
            return [dict(r) for r in cur.fetchall()]

    def _log_conflict(self, device_id: str, category: str, conflict_type: str,
                      local_data: str, remote_data: str, resolution: str):
        """Store a conflict record and emit event."""
        now = _iso_now()
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute(
                """INSERT INTO sync_conflicts(device_id, category, conflict_type, local_data, remote_data, resolution, ts)
                   VALUES (?,?,?,?,?,?,?)""",
                (device_id, category, conflict_type, local_data, remote_data, resolution, now)
            )
            self.logger._conn.commit()

        self.logger.log_event("system", "sync.conflict_detected", {
            "device_id": device_id, "category": category,
            "conflict_type": conflict_type, "resolution": resolution,
        })

    # ── Prepare Payload ──

    def prepare_sync_payload(self, category: str) -> dict:
        """Read local state for a category to prepare an outgoing sync payload."""
        if category not in SYNC_CATEGORIES:
            return {"error": f"Unknown category: {category}"}
        if not self.is_category_enabled(category):
            return {"error": f"Category {category} is not enabled"}

        data = {}
        if category == "workspace_pointer":
            data = self._read_workspace_pointer()
        elif category == "pinned_workspace":
            data = self._read_pinned_workspace()
        elif category == "workspace_metadata":
            data = self._read_workspace_metadata()
        elif category == "intent_history":
            data = self._read_intent_history()
        elif category == "clipboard":
            data = self._read_clipboard_state()
        elif category == "preferences":
            data = self._read_preferences()
        elif category == "snapshot_metadata":
            data = self._read_snapshot_metadata()
        elif category == "memory_facts":
            data = self._read_memory_facts()

        return {"category": category, "ts": _iso_now(), "data": data}

    # ── Receive Payload (Idempotent) ──

    def receive_sync_payload(self, device_id: str, category: str, data_json: str) -> dict:
        """Apply incoming sync data from another device. Idempotent & conflict-aware."""
        if category not in SYNC_CATEGORIES:
            return {"ok": False, "error": f"Unknown category: {category}"}
        if not self.is_category_enabled(category):
            return {"ok": False, "error": f"Category {category} is not enabled"}

        # Verify device is trusted
        trust = self._get_device_trust(device_id)
        if trust["level"] < 1:
            self.logger.log_event("system", "sync.error", {
                "device_id": device_id, "reason": "untrusted_device"
            })
            return {"ok": False, "error": "Device is not trusted"}

        # Check per-device category permissions (limited trust)
        if trust["level"] == 1:
            # Limited trust: only metadata categories
            allowed = {"workspace_metadata", "workspace_pointer", "pinned_workspace", "snapshot_metadata"}
            if category not in allowed:
                self.logger.log_event("system", "sync.error", {
                    "device_id": device_id, "reason": "category_not_allowed_limited_trust",
                    "category": category,
                })
                return {"ok": False, "error": f"Category {category} not allowed for limited trust"}

        # Check per-device sync categories
        device_cats = trust.get("sync_categories", {})
        if device_cats and category in device_cats and not device_cats[category]:
            return {"ok": False, "error": f"Category {category} disabled for this device"}

        # Idempotency check: exactly same payload within 5m is duplicate
        data_str = data_json if isinstance(data_json, str) else json.dumps(data_json)
        if self._is_duplicate_payload(device_id, category, data_str):
            self.logger.log_event("system", "sync.duplicate_skipped", {
                "device_id": device_id, "category": category,
            })
            return {"ok": True, "status": "duplicate_skipped", "category": category}

        now = _iso_now()
        strategy = SYNC_CATEGORIES[category]["conflict"]
        status = "completed"

        try:
            data = json.loads(data_str) if isinstance(data_str, str) else data_str

            if strategy == "lww":
                self._apply_lww(device_id, category, data, now)
            elif strategy == "append":
                self._apply_append(device_id, category, data, now)
            elif strategy == "merge":
                self._apply_merge(device_id, category, data, now)

        except Exception as e:
            status = "error"
            self._increment_failure_count(device_id)
            self.logger.log_event("system", "sync.error", {
                "device_id": device_id, "category": category, "error": str(e)
            })
            # Enqueue for retry
            self.enqueue_retry(device_id, category, data_str, "incoming", str(e))
            return {"ok": False, "error": str(e)}

        # Log the sync
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute(
                """INSERT INTO sync_state(direction, device_id, category, data_json, ts, status)
                   VALUES ('incoming',?,?,?,?,?)""",
                (device_id, category, data_str, now, status)
            )
            sync_event_id = cur.lastrowid
            self.logger._conn.commit()

        # Update cursor
        self.update_sync_cursor(device_id, sync_event_id)

        self.logger.log_event("system", "sync.completed", {
            "direction": "incoming", "device_id": device_id, "category": category,
        })
        return {"ok": True, "category": category, "status": status}

    # ── Conflict Resolution ──

    def _apply_lww(self, device_id: str, category: str, data, incoming_ts: str):
        """Last-writer-wins with real timestamp comparison."""
        local = self._get_last_sync_data(category)
        local_ts = local.get("ts") if local else None

        incoming_dt = _parse_iso(incoming_ts)
        local_dt = _parse_iso(local_ts) if local_ts else None

        if local_dt and incoming_dt and incoming_dt <= local_dt:
            # Local is newer or same — reject incoming, log conflict
            self._log_conflict(
                device_id, category, "lww_overwrite",
                json.dumps(local.get("data", {}))[:200],
                json.dumps(data)[:200],
                "local_wins"
            )
            return

        # Remote is newer — accept
        if local_dt and incoming_dt:
            self._log_conflict(
                device_id, category, "lww_overwrite",
                json.dumps(local.get("data", {}))[:200],
                json.dumps(data)[:200],
                "remote_wins"
            )

        self.logger.log_event("system", "sync.conflict_resolved", {
            "device_id": device_id, "category": category,
            "resolution": "remote_wins", "strategy": "lww",
        })

    def _apply_append(self, device_id: str, category: str, data, incoming_ts: str):
        """Append-only merge with event deduplication."""
        if not isinstance(data, list):
            data = [data]

        # Get existing entries for dedup
        existing_hashes = set()
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute(
                """SELECT data_json FROM sync_state
                   WHERE category=? AND direction='incoming' AND status='completed'
                   ORDER BY ts DESC LIMIT 100""",
                (category,)
            )
            for row in cur.fetchall():
                try:
                    existing = json.loads(row["data_json"])
                    h = existing.get("_hash", "")
                    if h:
                        existing_hashes.add(h)
                except Exception:
                    pass

        new_items = []
        for item in data:
            item_hash = hashlib.sha256(json.dumps(item, sort_keys=True).encode()).hexdigest()
            if item_hash not in existing_hashes:
                new_items.append(item)
            else:
                self._log_conflict(
                    device_id, category, "duplicate_rejected",
                    "", json.dumps(item)[:200],
                    "rejected"
                )

        if new_items:
            self.logger.log_event("system", "sync.conflict_resolved", {
                "device_id": device_id, "category": category,
                "resolution": "appended", "strategy": "append",
                "new_count": len(new_items),
            })

    def _apply_merge(self, device_id: str, category: str, data, incoming_ts: str):
        """Merge strategy for memory facts: increment usage_count, max confidence."""
        if category != "memory_facts":
            return

        if not isinstance(data, list):
            data = [data]

        for fact_data in data:
            if not isinstance(fact_data, dict):
                continue
            key = fact_data.get("key", "")
            if not key:
                continue

            remote_conf = float(fact_data.get("confidence", 0.5))
            remote_usage = int(fact_data.get("usage_count", 0))
            remote_value = fact_data.get("value_json", "{}")

            with self.logger._lock:
                cur = self.logger._conn.cursor()
                cur.execute("SELECT * FROM memory_facts WHERE key=?", (key,))
                local_fact = cur.fetchone()

                if local_fact:
                    local_conf = float(local_fact["confidence"])
                    local_usage = int(local_fact["usage_count"] or 0)
                    merged_conf = max(local_conf, remote_conf)
                    merged_usage = max(local_usage, remote_usage)

                    # Merge value_json keys
                    try:
                        local_val = json.loads(local_fact["value_json"] or "{}")
                        remote_val = json.loads(remote_value) if isinstance(remote_value, str) else remote_value
                        if isinstance(local_val, dict) and isinstance(remote_val, dict):
                            merged_val = {**remote_val, **local_val}  # local takes precedence
                        else:
                            merged_val = local_val
                    except Exception:
                        merged_val = local_fact["value_json"]

                    now = _iso_now()
                    cur.execute(
                        """UPDATE memory_facts SET confidence=?, usage_count=?,
                           value_json=?, updated_at=? WHERE key=?""",
                        (merged_conf, merged_usage, json.dumps(merged_val), now, key)
                    )
                    self.logger._conn.commit()

                    self._log_conflict(
                        device_id, category, "merge",
                        json.dumps({"confidence": local_conf, "usage_count": local_usage})[:200],
                        json.dumps({"confidence": remote_conf, "usage_count": remote_usage})[:200],
                        "merged"
                    )
                else:
                    # New fact — insert
                    now = _iso_now()
                    fact_type = fact_data.get("fact_type", "observation")
                    source = fact_data.get("source", "sync")
                    cur.execute(
                        """INSERT INTO memory_facts(fact_type, key, value_json, confidence, source,
                           created_at, updated_at, usage_count, last_used, decay_factor)
                           VALUES (?,?,?,?,?,?,?,?,?,?)""",
                        (fact_type, key, remote_value, remote_conf, source,
                         now, now, remote_usage, now, 0.95)
                    )
                    self.logger._conn.commit()

            self.logger.log_event("system", "sync.conflict_resolved", {
                "device_id": device_id, "category": category,
                "resolution": "merged" if local_fact else "inserted",
                "strategy": "merge", "key": key,
            })

    # ── Retry Logic ──

    def enqueue_retry(self, device_id: str, category: str, data_json: str,
                      direction: str = "incoming", error_msg: str = ""):
        """Add a failed sync to the retry queue."""
        now = _iso_now()
        next_retry = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(seconds=RETRY_BASE_DELAY_S)).strftime("%Y-%m-%dT%H:%M:%SZ")
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute(
                """INSERT INTO sync_retry_queue(device_id, category, data_json, direction,
                   retry_count, max_retries, next_retry_ts, status, error_message, created_at)
                   VALUES (?,?,?,?,0,?,?,?,?,?)""",
                (device_id, category, data_json, direction, MAX_RETRIES, next_retry, "pending", error_msg, now)
            )
            self.logger._conn.commit()

        self.logger.log_event("system", "sync.retry", {
            "device_id": device_id, "category": category, "retry_count": 0,
        })

    def process_retries(self) -> int:
        """Process pending retries with exponential backoff. Returns count processed."""
        now = _iso_now()
        processed = 0

        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute(
                """SELECT * FROM sync_retry_queue
                   WHERE status='pending' AND next_retry_ts <= ?
                   ORDER BY next_retry_ts ASC LIMIT 10""",
                (now,)
            )
            rows = [dict(r) for r in cur.fetchall()]

        for row in rows:
            retry_id = row["id"]
            device_id = row["device_id"]
            category = row["category"]
            data_json = row["data_json"]
            retry_count = row["retry_count"] + 1
            max_retries = row["max_retries"]

            # Mark as in_progress
            with self.logger._lock:
                cur = self.logger._conn.cursor()
                cur.execute("UPDATE sync_retry_queue SET status='in_progress' WHERE id=?", (retry_id,))
                self.logger._conn.commit()

            try:
                result = self.receive_sync_payload(device_id, category, data_json)
                if result.get("ok"):
                    with self.logger._lock:
                        cur = self.logger._conn.cursor()
                        cur.execute("UPDATE sync_retry_queue SET status='completed' WHERE id=?", (retry_id,))
                        self.logger._conn.commit()
                    processed += 1
                    continue
            except Exception:
                pass

            # Failed — check if max retries reached
            if retry_count >= max_retries:
                with self.logger._lock:
                    cur = self.logger._conn.cursor()
                    cur.execute(
                        "UPDATE sync_retry_queue SET status='failed_permanent', retry_count=? WHERE id=?",
                        (retry_count, retry_id)
                    )
                    self.logger._conn.commit()
                self.logger.log_event("system", "sync.failed_permanent", {
                    "device_id": device_id, "category": category,
                    "retry_count": retry_count,
                })
            else:
                # Exponential backoff: 2^retry_count seconds
                delay = RETRY_BASE_DELAY_S * (2 ** retry_count)
                next_ts = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(seconds=delay)).strftime("%Y-%m-%dT%H:%M:%SZ")
                with self.logger._lock:
                    cur = self.logger._conn.cursor()
                    cur.execute(
                        "UPDATE sync_retry_queue SET status='pending', retry_count=?, next_retry_ts=? WHERE id=?",
                        (retry_count, next_ts, retry_id)
                    )
                    self.logger._conn.commit()
                self.logger.log_event("system", "sync.retry", {
                    "device_id": device_id, "category": category,
                    "retry_count": retry_count, "next_delay_s": delay,
                })

            processed += 1

        return processed

    def get_retry_history(self, limit: int = 20) -> list[dict]:
        """Get retry queue entries for debug."""
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute(
                "SELECT * FROM sync_retry_queue ORDER BY created_at DESC LIMIT ?",
                (limit,)
            )
            return [dict(r) for r in cur.fetchall()]

    # ── Debug Mode ──

    def get_sync_debug(self) -> dict:
        """Full debug dump: last synced objects, conflicts, retry history."""
        return {
            "status": self.get_sync_status(),
            "recent_log": self.get_sync_log(limit=10),
            "conflicts": self.get_conflict_log(limit=10),
            "retries": self.get_retry_history(limit=10),
        }

    # ── Internal: Read local state ──

    def _read_workspace_pointer(self) -> dict:
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute("SELECT * FROM workspaces WHERE is_active=1 LIMIT 1")
            row = cur.fetchone()
            if row:
                return {"workspace_id": row["id"], "name": row["name"]}
        return {}

    def _read_pinned_workspace(self) -> dict:
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute("SELECT id, name FROM workspaces WHERE is_pinned=1 LIMIT 1")
            row = cur.fetchone()
            if row:
                return {"workspace_id": row["id"], "name": row["name"]}
        return {}

    def _read_workspace_metadata(self) -> list[dict]:
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute("SELECT id, name, created_at, updated_at, status FROM workspaces WHERE status='active' ORDER BY updated_at DESC LIMIT 20")
            return [dict(r) for r in cur.fetchall()]

    def _read_intent_history(self) -> list[dict]:
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute(
                "SELECT timestamp, event, metadata FROM events WHERE event LIKE 'intent.plan_%' ORDER BY id DESC LIMIT 10"
            )
            rows = cur.fetchall()
            results = []
            for r in rows:
                meta = r["metadata"]
                if isinstance(meta, str):
                    try:
                        meta = json.loads(meta)
                    except Exception:
                        meta = {}
                results.append({
                    "ts": r["timestamp"],
                    "event": r["event"],
                    "query": meta.get("query", ""),
                })
            return results

    def _read_clipboard_state(self) -> dict:
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute("SELECT * FROM clipboard_state ORDER BY ts DESC LIMIT 1")
            row = cur.fetchone()
            if row:
                return dict(row)
        return {}

    def _read_preferences(self) -> dict:
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute(
                "SELECT key, value_json FROM memory_facts WHERE fact_type='preference' ORDER BY updated_at DESC LIMIT 20"
            )
            return {r["key"]: r["value_json"] for r in cur.fetchall()}

    def _read_snapshot_metadata(self) -> list[dict]:
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute(
                "SELECT id, path, created_at, size_bytes FROM time_travel_snapshots ORDER BY created_at DESC LIMIT 10"
            )
            return [dict(r) for r in cur.fetchall()]

    def _read_memory_facts(self) -> list[dict]:
        """Read memory facts for sync."""
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute(
                "SELECT * FROM memory_facts ORDER BY updated_at DESC LIMIT 50"
            )
            return [dict(r) for r in cur.fetchall()]

    # ── Internal: Helpers ──

    def _get_device_trust(self, device_id: str) -> dict:
        """Get device trust level and sync category permissions."""
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute("SELECT trust_level, sync_categories FROM devices WHERE device_id=?", (device_id,))
            row = cur.fetchone()
            if row:
                cats = {}
                try:
                    cats = json.loads(row["sync_categories"] or "{}")
                except Exception:
                    pass
                return {"level": row["trust_level"], "sync_categories": cats}
        return {"level": 0, "sync_categories": {}}

    def _is_device_trusted(self, device_id: str) -> bool:
        return self._get_device_trust(device_id)["level"] >= 1

    def _get_last_sync_ts(self, category: str) -> str | None:
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute(
                "SELECT ts FROM sync_state WHERE category=? AND status='completed' ORDER BY ts DESC LIMIT 1",
                (category,)
            )
            row = cur.fetchone()
            return row["ts"] if row else None

    def _get_last_sync_data(self, category: str) -> dict | None:
        """Get the most recent sync data for a category."""
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute(
                "SELECT data_json, ts FROM sync_state WHERE category=? AND status='completed' ORDER BY ts DESC LIMIT 1",
                (category,)
            )
            row = cur.fetchone()
            if row:
                try:
                    data = json.loads(row["data_json"])
                    return {"data": data, "ts": row["ts"]}
                except Exception:
                    pass
        return None

    def force_resync(self, device_id: str, category: str) -> dict:
        """Reset sync cursor for a device+category to force full re-sync."""
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute(
                "UPDATE sync_cursor SET last_synced_event_id=0 WHERE device_id=?",
                (device_id,)
            )
            self.logger._conn.commit()

        self.logger.log_event("system", "sync.force_resync", {
            "device_id": device_id, "category": category,
        })
        return {"ok": True, "device_id": device_id, "category": category}

    # ── DataPlane helpers ──

    def _get_local_device_id(self) -> str:
        """Get local device ID for dataplane envelope addressing."""
        try:
            with self.logger._lock:
                cur = self.logger._conn.cursor()
                cur.execute("SELECT device_id FROM devices WHERE is_local=1 LIMIT 1")
                row = cur.fetchone()
                if row:
                    return row["device_id"]
        except Exception:
            pass
        import socket
        return socket.gethostname()

    def export_state_items(self) -> list:
        """Export all enabled sync category state for dataplane transfer."""
        items = []
        for cat in SYNC_CATEGORIES:
            if self.is_category_enabled(cat):
                payload = self.prepare_sync_payload(cat)
                if "error" not in payload:
                    items.append(payload)
        return items

    def apply_state_items(self, items: list) -> dict:
        """Apply incoming state items from dataplane. Returns summary."""
        applied = 0
        skipped = 0
        for item in items:
            cat = item.get("category", "")
            data = item.get("data", {})
            if not cat or cat not in SYNC_CATEGORIES:
                skipped += 1
                continue
            try:
                data_str = json.dumps(data) if not isinstance(data, str) else data
                result = self.receive_sync_payload("dataplane", cat, data_str)
                if result.get("ok"):
                    applied += 1
                else:
                    skipped += 1
            except Exception:
                skipped += 1
        return {"applied": applied, "skipped": skipped}

    def push_encrypted_state(self, peer_id: str) -> dict:
        """Push encrypted state to a peer via the dataplane."""
        if not self._dataplane:
            return {"ok": False, "error": "Dataplane not available"}
        frame = self._dataplane.push_frame(peer_id)
        if frame is None:
            return {"ok": False, "error": "Encryption channel not ready for peer"}
        self.logger.log_event("system", "sync.dataplane_pushed", {"peer_id": peer_id})
        return {"ok": True, "peer_id": peer_id, "frame": frame}

    def receive_encrypted_state(self, frame: dict) -> dict:
        """Receive and apply an encrypted state frame from a peer."""
        if not self._dataplane:
            return {"ok": False, "error": "Dataplane not available"}
        result = self._dataplane.receive_frame(frame)
        self.logger.log_event("system", "sync.dataplane_received", {
            "ok": result.get("ok", False),
            "from": result.get("from", "unknown"),
            "applied": result.get("applied", 0),
        })
        return result


class AnionSyncService:
    """
    <node>
      <interface name='org.anion.v1.Sync'>
        <method name='GetSyncStatus'>
          <arg type='s' name='result' direction='out'/>
        </method>
        <method name='GetSyncLog'>
          <arg type='i' name='limit' direction='in'/>
          <arg type='s' name='result' direction='out'/>
        </method>
        <method name='SyncCategory'>
          <arg type='s' name='category' direction='in'/>
          <arg type='s' name='result' direction='out'/>
        </method>
        <method name='ReceiveSync'>
          <arg type='s' name='device_id' direction='in'/>
          <arg type='s' name='category' direction='in'/>
          <arg type='s' name='data_json' direction='in'/>
          <arg type='s' name='result' direction='out'/>
        </method>
        <method name='SetCategoryEnabled'>
          <arg type='s' name='category' direction='in'/>
          <arg type='b' name='enabled' direction='in'/>
          <arg type='b' name='result' direction='out'/>
        </method>
        <method name='SetGlobalEnabled'>
          <arg type='b' name='enabled' direction='in'/>
          <arg type='b' name='result' direction='out'/>
        </method>
        <method name='GetSyncDebug'>
          <arg type='s' name='result' direction='out'/>
        </method>
        <method name='GetConflictLog'>
          <arg type='i' name='limit' direction='in'/>
          <arg type='s' name='result' direction='out'/>
        </method>
        <method name='GetSyncCursor'>
          <arg type='s' name='device_id' direction='in'/>
          <arg type='s' name='result' direction='out'/>
        </method>
        <method name='ForceResync'>
          <arg type='s' name='device_id' direction='in'/>
          <arg type='s' name='category' direction='in'/>
          <arg type='s' name='result' direction='out'/>
        </method>
        <signal name='SyncCompleted'>
          <arg type='s' name='category'/>
        </signal>
        <signal name='SyncError'>
          <arg type='s' name='error_json'/>
        </signal>
        <signal name='SyncConflict'>
          <arg type='s' name='conflict_json'/>
        </signal>
      </interface>
    </node>
    """
    SyncCompleted = signal()
    SyncError = signal()
    SyncConflict = signal()

    def __init__(self, engine: SyncEngine):
        self.engine = engine

    def GetSyncStatus(self) -> str:
        return json.dumps(self.engine.get_sync_status())

    def GetSyncLog(self, limit: int) -> str:
        return json.dumps(self.engine.get_sync_log(limit))

    def SyncCategory(self, category: str) -> str:
        payload = self.engine.prepare_sync_payload(category)
        if "error" not in payload:
            GLib.idle_add(self.SyncCompleted, category)
        return json.dumps(payload)

    def ReceiveSync(self, device_id: str, category: str, data_json: str) -> str:
        result = self.engine.receive_sync_payload(device_id, category, data_json)
        if result.get("ok"):
            GLib.idle_add(self.SyncCompleted, category)
        else:
            GLib.idle_add(self.SyncError, json.dumps(result))
        return json.dumps(result)

    def SetCategoryEnabled(self, category: str, enabled: bool) -> bool:
        return self.engine.set_category_enabled(category, enabled)

    def SetGlobalEnabled(self, enabled: bool) -> bool:
        self.engine.set_global_enabled(enabled)
        return True

    def GetSyncDebug(self) -> str:
        return json.dumps(self.engine.get_sync_debug())

    def GetConflictLog(self, limit: int) -> str:
        return json.dumps(self.engine.get_conflict_log(limit))

    def GetSyncCursor(self, device_id: str) -> str:
        return json.dumps(self.engine.get_sync_cursor(device_id))

    def ForceResync(self, device_id: str, category: str) -> str:
        return json.dumps(self.engine.force_resync(device_id, category))


def _retry_tick(engine: SyncEngine) -> bool:
    """GLib timer callback for processing retries."""
    try:
        engine.process_retries()
    except Exception as e:
        print(f"[anion-sync] Retry tick error: {e}")
    return True


def main():
    print("[anion-sync] Starting (Phase 9)...")
    sys_path = os.path.dirname(os.path.abspath(__file__))
    if sys_path not in sys.path:
        sys.path.insert(0, sys_path)

    bus = SessionBus()
    logger = EventLogger()
    engine = SyncEngine(logger, bus)
    service = AnionSyncService(engine)
    bus.publish("org.anion.v1.Sync", service)

    logger.log_event("system", "sync.started", {"version": "9"})
    print("[anion-sync] D-Bus service org.anion.v1.Sync started.")

    # Process retries every 30 seconds
    GLib.timeout_add(30_000, _retry_tick, engine)

    loop = GLib.MainLoop()
    try:
        loop.run()
    except KeyboardInterrupt:
        print("[anion-sync] Stopping...")


if __name__ == "__main__":
    main()
