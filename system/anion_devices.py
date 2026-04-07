#!/usr/bin/env python3
"""
Anion Phase 9: Device Identity & Trust Service

Manages device registry with 3-tier trust levels and per-category sync controls.

Trust levels:
  0 = blocked (no sync)
  1 = limited (metadata only)
  2 = full (all categories)

D-Bus: org.anion.v1.Devices
"""

import datetime as dt
import json
import os
import sys
import uuid
from typing import Dict, List

import gi
gi.require_version('GLib', '2.0')
from gi.repository import GLib

from pydbus import SessionBus
from pydbus.generic import signal

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from anion_ct import EventLogger


def _iso_now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


VALID_ROLES = ("desktop", "laptop", "server")
VALID_TRUST_LEVELS = (0, 1, 2)  # blocked, limited, full


class DeviceEngine:
    """Core device registry operations on the shared SQLite database."""

    def __init__(self, logger: EventLogger):
        self.logger = logger

    def register_device(self, name: str, role: str = "desktop") -> Dict:
        """Register a new device. Returns full device record."""
        if role not in VALID_ROLES:
            return {"error": f"Invalid role: {role}. Must be one of {VALID_ROLES}"}

        device_id = str(uuid.uuid4())
        now = _iso_now()
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute(
                """INSERT INTO devices(device_id, device_name, device_role, trust_level, first_seen, last_seen, sync_enabled, sync_categories)
                   VALUES (?,?,?,0,?,?,0,'{}')""",
                (device_id, name, role, now, now)
            )
            self.logger._conn.commit()

        self.logger.log_event("system", "device.registered", {
            "device_id": device_id, "device_name": name, "device_role": role
        })
        return self.get_device(device_id)

    def list_devices(self) -> List[Dict]:
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute("SELECT * FROM devices ORDER BY last_seen DESC")
            return [dict(r) for r in cur.fetchall()]

    def get_device(self, device_id: str) -> Dict:
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute("SELECT * FROM devices WHERE device_id=?", (device_id,))
            row = cur.fetchone()
            return dict(row) if row else {}

    def trust_device(self, device_id: str) -> bool:
        """Set trust_level=2 (full) and enable sync."""
        return self.set_trust_level(device_id, 2)

    def limit_device(self, device_id: str) -> bool:
        """Set trust_level=1 (limited/metadata only)."""
        return self.set_trust_level(device_id, 1)

    def untrust_device(self, device_id: str) -> bool:
        """Set trust_level=0 (blocked) and disable sync."""
        return self.set_trust_level(device_id, 0)

    def set_trust_level(self, device_id: str, level: int) -> bool:
        """Set device trust level. 0=blocked, 1=limited, 2=full."""
        if level not in VALID_TRUST_LEVELS:
            return False

        sync_enabled = 1 if level >= 1 else 0
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute(
                "UPDATE devices SET trust_level=?, sync_enabled=? WHERE device_id=?",
                (level, sync_enabled, device_id)
            )
            ok = cur.rowcount > 0
            self.logger._conn.commit()

        if ok:
            event = {0: "device.untrusted", 1: "device.limited", 2: "device.trusted"}[level]
            self.logger.log_event("system", event, {
                "device_id": device_id, "trust_level": level
            })
        return ok

    def set_device_role(self, device_id: str, role: str) -> bool:
        if role not in VALID_ROLES:
            return False
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute(
                "UPDATE devices SET device_role=? WHERE device_id=?",
                (role, device_id)
            )
            ok = cur.rowcount > 0
            self.logger._conn.commit()
        return ok

    def update_last_seen(self, device_id: str) -> bool:
        now = _iso_now()
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute(
                "UPDATE devices SET last_seen=? WHERE device_id=?",
                (now, device_id)
            )
            ok = cur.rowcount > 0
            self.logger._conn.commit()
        if ok:
            self.logger.log_event("system", "device.last_seen_updated", {"device_id": device_id})
        return ok

    def get_trusted_devices(self) -> List[Dict]:
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute("SELECT * FROM devices WHERE trust_level>=1 AND sync_enabled=1 ORDER BY last_seen DESC")
            return [dict(r) for r in cur.fetchall()]

    # ── Phase 9: Per-Category Sync Controls ──

    def set_device_sync_categories(self, device_id: str, categories_json: str) -> bool:
        """Set which sync categories are enabled for this specific device.
        Format: {"clipboard": true, "memory_facts": false, ...}
        """
        try:
            cats = json.loads(categories_json) if isinstance(categories_json, str) else categories_json
            if not isinstance(cats, dict):
                return False
        except (json.JSONDecodeError, TypeError):
            return False

        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute(
                "UPDATE devices SET sync_categories=? WHERE device_id=?",
                (json.dumps(cats), device_id)
            )
            ok = cur.rowcount > 0
            self.logger._conn.commit()

        if ok:
            self.logger.log_event("system", "device.sync_categories_updated", {
                "device_id": device_id, "categories": cats
            })
        return ok

    def get_device_sync_categories(self, device_id: str) -> Dict:
        """Get the per-device sync category config."""
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute("SELECT sync_categories FROM devices WHERE device_id=?", (device_id,))
            row = cur.fetchone()
            if row:
                try:
                    return json.loads(row["sync_categories"] or "{}")
                except Exception:
                    pass
        return {}


class AnionDeviceService:
    """
    <node>
      <interface name='org.anion.v1.Devices'>
        <method name='ListDevices'>
          <arg type='s' name='result' direction='out'/>
        </method>
        <method name='GetDevice'>
          <arg type='s' name='device_id' direction='in'/>
          <arg type='s' name='result' direction='out'/>
        </method>
        <method name='RegisterDevice'>
          <arg type='s' name='name' direction='in'/>
          <arg type='s' name='role' direction='in'/>
          <arg type='s' name='result' direction='out'/>
        </method>
        <method name='TrustDevice'>
          <arg type='s' name='device_id' direction='in'/>
          <arg type='b' name='result' direction='out'/>
        </method>
        <method name='UntrustDevice'>
          <arg type='s' name='device_id' direction='in'/>
          <arg type='b' name='result' direction='out'/>
        </method>
        <method name='LimitDevice'>
          <arg type='s' name='device_id' direction='in'/>
          <arg type='b' name='result' direction='out'/>
        </method>
        <method name='SetTrustLevel'>
          <arg type='s' name='device_id' direction='in'/>
          <arg type='i' name='level' direction='in'/>
          <arg type='b' name='result' direction='out'/>
        </method>
        <method name='SetDeviceRole'>
          <arg type='s' name='device_id' direction='in'/>
          <arg type='s' name='role' direction='in'/>
          <arg type='b' name='result' direction='out'/>
        </method>
        <method name='UpdateLastSeen'>
          <arg type='s' name='device_id' direction='in'/>
          <arg type='b' name='result' direction='out'/>
        </method>
        <method name='SetDeviceSyncCategories'>
          <arg type='s' name='device_id' direction='in'/>
          <arg type='s' name='categories_json' direction='in'/>
          <arg type='b' name='result' direction='out'/>
        </method>
        <method name='GetDeviceSyncCategories'>
          <arg type='s' name='device_id' direction='in'/>
          <arg type='s' name='result' direction='out'/>
        </method>
        <signal name='DeviceRegistered'>
          <arg type='s' name='device_id'/>
        </signal>
        <signal name='DeviceTrusted'>
          <arg type='s' name='device_id'/>
        </signal>
        <signal name='DeviceUntrusted'>
          <arg type='s' name='device_id'/>
        </signal>
        <signal name='DeviceLimited'>
          <arg type='s' name='device_id'/>
        </signal>
      </interface>
    </node>
    """
    DeviceRegistered = signal()
    DeviceTrusted = signal()
    DeviceUntrusted = signal()
    DeviceLimited = signal()

    def __init__(self, engine: DeviceEngine):
        self.engine = engine

    def ListDevices(self) -> str:
        return json.dumps(self.engine.list_devices())

    def GetDevice(self, device_id: str) -> str:
        return json.dumps(self.engine.get_device(device_id))

    def RegisterDevice(self, name: str, role: str) -> str:
        result = self.engine.register_device(name, role)
        if "device_id" in result:
            GLib.idle_add(self.DeviceRegistered, result["device_id"])
        return json.dumps(result)

    def TrustDevice(self, device_id: str) -> bool:
        ok = self.engine.trust_device(device_id)
        if ok:
            GLib.idle_add(self.DeviceTrusted, device_id)
        return ok

    def UntrustDevice(self, device_id: str) -> bool:
        ok = self.engine.untrust_device(device_id)
        if ok:
            GLib.idle_add(self.DeviceUntrusted, device_id)
        return ok

    def LimitDevice(self, device_id: str) -> bool:
        ok = self.engine.limit_device(device_id)
        if ok:
            GLib.idle_add(self.DeviceLimited, device_id)
        return ok

    def SetTrustLevel(self, device_id: str, level: int) -> bool:
        return self.engine.set_trust_level(device_id, level)

    def SetDeviceRole(self, device_id: str, role: str) -> bool:
        return self.engine.set_device_role(device_id, role)

    def UpdateLastSeen(self, device_id: str) -> bool:
        return self.engine.update_last_seen(device_id)

    def SetDeviceSyncCategories(self, device_id: str, categories_json: str) -> bool:
        return self.engine.set_device_sync_categories(device_id, categories_json)

    def GetDeviceSyncCategories(self, device_id: str) -> str:
        return json.dumps(self.engine.get_device_sync_categories(device_id))


def main():
    print("[anion-devices] Starting (Phase 9)...")
    sys_path = os.path.dirname(os.path.abspath(__file__))
    if sys_path not in sys.path:
        sys.path.insert(0, sys_path)

    logger = EventLogger()
    engine = DeviceEngine(logger)
    service = AnionDeviceService(engine)

    bus = SessionBus()
    bus.publish("org.anion.v1.Devices", service)

    logger.log_event("system", "devices.started", {"version": "9"})
    print("[anion-devices] D-Bus service org.anion.v1.Devices started.")

    loop = GLib.MainLoop()
    try:
        loop.run()
    except KeyboardInterrupt:
        print("[anion-devices] Stopping...")


if __name__ == "__main__":
    main()
