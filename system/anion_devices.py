#!/usr/bin/env python3
"""
Anion Phase 7: Device Identity & Trust Service

Manages device registry with trust levels for cross-device sync.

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
                """INSERT INTO devices(device_id, device_name, device_role, trust_level, first_seen, last_seen, sync_enabled)
                   VALUES (?,?,?,0,?,?,0)""",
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
        """Set trust_level=1 and enable sync."""
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute(
                "UPDATE devices SET trust_level=1, sync_enabled=1 WHERE device_id=?",
                (device_id,)
            )
            ok = cur.rowcount > 0
            self.logger._conn.commit()
        if ok:
            self.logger.log_event("system", "device.trusted", {"device_id": device_id})
        return ok

    def untrust_device(self, device_id: str) -> bool:
        """Set trust_level=0 and disable sync."""
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute(
                "UPDATE devices SET trust_level=0, sync_enabled=0 WHERE device_id=?",
                (device_id,)
            )
            ok = cur.rowcount > 0
            self.logger._conn.commit()
        if ok:
            self.logger.log_event("system", "device.untrusted", {"device_id": device_id})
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
        <method name='SetDeviceRole'>
          <arg type='s' name='device_id' direction='in'/>
          <arg type='s' name='role' direction='in'/>
          <arg type='b' name='result' direction='out'/>
        </method>
        <method name='UpdateLastSeen'>
          <arg type='s' name='device_id' direction='in'/>
          <arg type='b' name='result' direction='out'/>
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
      </interface>
    </node>
    """
    DeviceRegistered = signal()
    DeviceTrusted = signal()
    DeviceUntrusted = signal()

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

    def SetDeviceRole(self, device_id: str, role: str) -> bool:
        return self.engine.set_device_role(device_id, role)

    def UpdateLastSeen(self, device_id: str) -> bool:
        return self.engine.update_last_seen(device_id)


def main():
    print("[anion-devices] Starting...")
    sys_path = os.path.dirname(os.path.abspath(__file__))
    if sys_path not in sys.path:
        sys.path.insert(0, sys_path)

    logger = EventLogger()
    engine = DeviceEngine(logger)
    service = AnionDeviceService(engine)

    bus = SessionBus()
    bus.publish("org.anion.v1.Devices", service)

    logger.log_event("system", "devices.started", {})
    print("[anion-devices] D-Bus service org.anion.v1.Devices started.")

    loop = GLib.MainLoop()
    try:
        loop.run()
    except KeyboardInterrupt:
        print("[anion-devices] Stopping...")


if __name__ == "__main__":
    main()
