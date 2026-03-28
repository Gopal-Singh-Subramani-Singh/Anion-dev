#!/usr/bin/env python3
"""
Anion Phase 7: Structured State Sync Service

Syncs lightweight metadata between trusted devices.
Local-first over trusted mesh network (Tailscale/WireGuard compatible).

D-Bus: org.anion.v1.Sync
"""

import datetime as dt
import json
import os
import sys
from typing import Dict, List, Optional

import gi
gi.require_version('GLib', '2.0')
from gi.repository import GLib

from pydbus import SessionBus
from pydbus.generic import signal

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from anion_ct import EventLogger


def _iso_now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# Sync categories with their conflict resolution strategy
SYNC_CATEGORIES = {
    "workspace_pointer":    {"conflict": "lww",    "description": "Active workspace pointer"},
    "pinned_workspace":     {"conflict": "lww",    "description": "Pinned workspace ID"},
    "workspace_metadata":   {"conflict": "lww",    "description": "Workspace names & metadata"},
    "intent_history":       {"conflict": "append", "description": "Recent intent summaries"},
    "snapshot_metadata":    {"conflict": "append", "description": "Snapshot metadata"},
    "clipboard":            {"conflict": "lww",    "description": "Clipboard state"},
    "preferences":          {"conflict": "lww",    "description": "User preferences"},
}

# Default config path
SYNC_CONFIG_PATH = os.path.expanduser("~/.anion/sync_config.json")


def load_sync_config() -> Dict:
    """Load sync config from disk (which categories are enabled)."""
    defaults = {cat: False for cat in SYNC_CATEGORIES}
    defaults["_global_enabled"] = False
    if os.path.isfile(SYNC_CONFIG_PATH):
        try:
            with open(SYNC_CONFIG_PATH, "r") as f:
                stored = json.load(f)
                defaults.update(stored)
        except Exception:
            pass
    return defaults


def save_sync_config(config: Dict):
    os.makedirs(os.path.dirname(SYNC_CONFIG_PATH), exist_ok=True)
    with open(SYNC_CONFIG_PATH, "w") as f:
        json.dump(config, f, indent=2)


class SyncEngine:
    """Core sync logic: prepare payloads, receive payloads, conflict resolution."""

    def __init__(self, logger: EventLogger, bus=None):
        self.logger = logger
        self.bus = bus
        self.config = load_sync_config()

    def is_enabled(self) -> bool:
        return bool(self.config.get("_global_enabled", False))

    def is_category_enabled(self, category: str) -> bool:
        return bool(self.config.get(category, False))

    def set_category_enabled(self, category: str, enabled: bool) -> bool:
        if category not in SYNC_CATEGORIES:
            return False
        self.config[category] = enabled
        save_sync_config(self.config)
        return True

    def set_global_enabled(self, enabled: bool):
        self.config["_global_enabled"] = enabled
        save_sync_config(self.config)

    def get_sync_status(self) -> Dict:
        """Return full sync status: enabled categories, last sync times."""
        categories = {}
        for cat, meta in SYNC_CATEGORIES.items():
            categories[cat] = {
                "enabled": self.is_category_enabled(cat),
                "conflict_strategy": meta["conflict"],
                "description": meta["description"],
                "last_sync": self._get_last_sync_ts(cat),
            }
        return {
            "global_enabled": self.is_enabled(),
            "categories": categories,
        }

    def get_sync_log(self, limit: int = 20) -> List[Dict]:
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute(
                "SELECT * FROM sync_state ORDER BY ts DESC LIMIT ?",
                (limit,)
            )
            return [dict(r) for r in cur.fetchall()]

    def prepare_sync_payload(self, category: str) -> Dict:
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

        return {"category": category, "ts": _iso_now(), "data": data}

    def receive_sync_payload(self, device_id: str, category: str, data_json: str) -> Dict:
        """Apply incoming sync data from another device."""
        if category not in SYNC_CATEGORIES:
            return {"ok": False, "error": f"Unknown category: {category}"}
        if not self.is_category_enabled(category):
            return {"ok": False, "error": f"Category {category} is not enabled"}

        # Verify device is trusted
        if not self._is_device_trusted(device_id):
            self.logger.log_event("system", "sync.error", {
                "device_id": device_id, "reason": "untrusted_device"
            })
            return {"ok": False, "error": "Device is not trusted"}

        now = _iso_now()
        strategy = SYNC_CATEGORIES[category]["conflict"]
        status = "completed"

        try:
            data = json.loads(data_json) if isinstance(data_json, str) else data_json

            if strategy == "lww":
                # Last-writer-wins: incoming overwrites local
                self._apply_lww(category, data)
            elif strategy == "append":
                # Append-only: merge into local history
                self._apply_append(category, data)

        except Exception as e:
            status = "error"
            self.logger.log_event("system", "sync.error", {
                "device_id": device_id, "category": category, "error": str(e)
            })
            return {"ok": False, "error": str(e)}

        # Log the sync
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute(
                """INSERT INTO sync_state(direction, device_id, category, data_json, ts, status)
                   VALUES ('incoming',?,?,?,?,?)""",
                (device_id, category, json.dumps(data), now, status)
            )
            self.logger._conn.commit()

        self.logger.log_event("system", "sync.completed", {
            "direction": "incoming", "device_id": device_id, "category": category,
        })
        return {"ok": True, "category": category, "status": status}

    # ── Internal: Read local state ──

    def _read_workspace_pointer(self) -> Dict:
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute("SELECT * FROM workspaces WHERE is_active=1 LIMIT 1")
            row = cur.fetchone()
            if row:
                return {"workspace_id": row["id"], "name": row["name"]}
        return {}

    def _read_pinned_workspace(self) -> Dict:
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute("SELECT id, name FROM workspaces WHERE is_pinned=1 LIMIT 1")
            row = cur.fetchone()
            if row:
                return {"workspace_id": row["id"], "name": row["name"]}
        return {}

    def _read_workspace_metadata(self) -> List[Dict]:
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute("SELECT id, name, created_at, updated_at, status FROM workspaces WHERE status='active' ORDER BY updated_at DESC LIMIT 20")
            return [dict(r) for r in cur.fetchall()]

    def _read_intent_history(self) -> List[Dict]:
        """Read recent intent summaries (not full plans)."""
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

    def _read_clipboard_state(self) -> Dict:
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute("SELECT * FROM clipboard_state ORDER BY ts DESC LIMIT 1")
            row = cur.fetchone()
            if row:
                return dict(row)
        return {}

    def _read_preferences(self) -> Dict:
        """Read user preferences from memory_facts."""
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute(
                "SELECT key, value_json FROM memory_facts WHERE fact_type='preference' ORDER BY updated_at DESC LIMIT 20"
            )
            return {r["key"]: r["value_json"] for r in cur.fetchall()}

    def _read_snapshot_metadata(self) -> List[Dict]:
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute(
                "SELECT id, path, created_at, size_bytes FROM time_travel_snapshots ORDER BY created_at DESC LIMIT 10"
            )
            return [dict(r) for r in cur.fetchall()]

    # ── Internal: Apply incoming data ──

    def _apply_lww(self, category: str, data):
        """Last-writer-wins: store the incoming data as the latest state."""
        # LWW is effectively a no-op at the sync level—the data is logged.
        # Category-specific merging happens via the receiving service.
        pass

    def _apply_append(self, category: str, data):
        """Append-only merge for history/logs."""
        # Append data is logged via sync_state; no overwrite.
        pass

    def _is_device_trusted(self, device_id: str) -> bool:
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute("SELECT trust_level FROM devices WHERE device_id=?", (device_id,))
            row = cur.fetchone()
            return bool(row and row["trust_level"] >= 1)

    def _get_last_sync_ts(self, category: str) -> Optional[str]:
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute(
                "SELECT ts FROM sync_state WHERE category=? AND status='completed' ORDER BY ts DESC LIMIT 1",
                (category,)
            )
            row = cur.fetchone()
            return row["ts"] if row else None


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
        <signal name='SyncCompleted'>
          <arg type='s' name='category'/>
        </signal>
        <signal name='SyncError'>
          <arg type='s' name='error_json'/>
        </signal>
      </interface>
    </node>
    """
    SyncCompleted = signal()
    SyncError = signal()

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


def main():
    print("[anion-sync] Starting...")
    sys_path = os.path.dirname(os.path.abspath(__file__))
    if sys_path not in sys.path:
        sys.path.insert(0, sys_path)

    bus = SessionBus()
    logger = EventLogger()
    engine = SyncEngine(logger, bus)
    service = AnionSyncService(engine)
    bus.publish("org.anion.v1.Sync", service)

    logger.log_event("system", "sync.started", {})
    print("[anion-sync] D-Bus service org.anion.v1.Sync started.")

    loop = GLib.MainLoop()
    try:
        loop.run()
    except KeyboardInterrupt:
        print("[anion-sync] Stopping...")


if __name__ == "__main__":
    main()
