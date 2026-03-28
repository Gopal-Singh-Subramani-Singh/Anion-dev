#!/usr/bin/env python3
"""
Anion Phase 7: Clipboard Continuity Service

Syncs latest clipboard item across trusted devices.
Supports text and file references (metadata only).

D-Bus: org.anion.v1.ClipboardSync
"""

import datetime as dt
import json
import os
import subprocess
import sys
from typing import Dict, Optional

import gi
gi.require_version('GLib', '2.0')
from gi.repository import GLib

from pydbus import SessionBus
from pydbus.generic import signal

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from anion_ct import EventLogger


def _iso_now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# Max clipboard content size for sync (64KB)
MAX_CLIPBOARD_SIZE = 65536

# Config path
CLIPBOARD_CONFIG_PATH = os.path.expanduser("~/.anion/clipboard_config.json")

# Default excluded apps
DEFAULT_EXCLUDED_APPS = ["keepassxc", "1password", "bitwarden", "gnome-keyring"]


def load_clipboard_config() -> Dict:
    defaults = {
        "enabled": False,
        "excluded_apps": DEFAULT_EXCLUDED_APPS,
        "max_size": MAX_CLIPBOARD_SIZE,
    }
    if os.path.isfile(CLIPBOARD_CONFIG_PATH):
        try:
            with open(CLIPBOARD_CONFIG_PATH, "r") as f:
                stored = json.load(f)
                defaults.update(stored)
        except Exception:
            pass
    return defaults


def save_clipboard_config(config: Dict):
    os.makedirs(os.path.dirname(CLIPBOARD_CONFIG_PATH), exist_ok=True)
    with open(CLIPBOARD_CONFIG_PATH, "w") as f:
        json.dump(config, f, indent=2)


class ClipboardSyncEngine:
    """Core clipboard sync logic."""

    def __init__(self, logger: EventLogger):
        self.logger = logger
        self.config = load_clipboard_config()

    @property
    def enabled(self) -> bool:
        return bool(self.config.get("enabled", False))

    @enabled.setter
    def enabled(self, val: bool):
        self.config["enabled"] = val
        save_clipboard_config(self.config)

    def get_current_clipboard(self) -> Dict:
        """Read current clipboard content from X11/Wayland."""
        content = ""
        content_type = "text"

        # Try wl-paste (Wayland) first, then xclip (X11)
        for cmd in [["wl-paste", "--no-newline"], ["xclip", "-selection", "clipboard", "-o"]]:
            try:
                result = subprocess.run(
                    cmd, capture_output=True, timeout=2, text=True
                )
                if result.returncode == 0:
                    content = result.stdout
                    break
            except (FileNotFoundError, subprocess.TimeoutExpired):
                continue

        if not content:
            return {"content": "", "content_type": "text", "size": 0}

        # Check if it looks like a file reference
        if content.startswith("/") and "\n" not in content and os.path.exists(content.strip()):
            content_type = "file_ref"

        return {
            "content": content[:self.config.get("max_size", MAX_CLIPBOARD_SIZE)],
            "content_type": content_type,
            "size": len(content),
        }

    def set_clipboard(self, content: str, content_type: str = "text") -> bool:
        """Set local clipboard content."""
        # Try wl-copy (Wayland) first, then xclip (X11)
        for cmd in [["wl-copy"], ["xclip", "-selection", "clipboard"]]:
            try:
                proc = subprocess.run(
                    cmd, input=content, capture_output=True, timeout=2, text=True
                )
                if proc.returncode == 0:
                    return True
            except (FileNotFoundError, subprocess.TimeoutExpired):
                continue
        return False

    def store_clipboard_state(self, device_id: str, content: str,
                              content_type: str = "text", metadata: str = "{}") -> Dict:
        """Store a clipboard entry from a device."""
        max_size = self.config.get("max_size", MAX_CLIPBOARD_SIZE)
        if len(content) > max_size:
            self.logger.log_event("system", "clipboard.rejected", {
                "device_id": device_id, "reason": "exceeds_size_limit",
                "size": len(content), "max_size": max_size,
            })
            return {"ok": False, "error": f"Content exceeds max size ({max_size} bytes)"}

        if content_type not in ("text", "file_ref"):
            return {"ok": False, "error": f"Invalid content_type: {content_type}"}

        now = _iso_now()
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute(
                """INSERT INTO clipboard_state(device_id, content_type, content, metadata, ts)
                   VALUES (?,?,?,?,?)""",
                (device_id, content_type, content, metadata, now)
            )
            clip_id = cur.lastrowid
            self.logger._conn.commit()

        self.logger.log_event("system", "clipboard.synced", {
            "device_id": device_id, "content_type": content_type,
            "size": len(content), "clip_id": clip_id,
        })
        return {"ok": True, "clip_id": clip_id, "ts": now}

    def get_latest_remote_clipboard(self, exclude_device_id: str = "") -> Dict:
        """Get the most recent clipboard entry from a remote device."""
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            if exclude_device_id:
                cur.execute(
                    "SELECT * FROM clipboard_state WHERE device_id != ? ORDER BY ts DESC LIMIT 1",
                    (exclude_device_id,)
                )
            else:
                cur.execute("SELECT * FROM clipboard_state ORDER BY ts DESC LIMIT 1")
            row = cur.fetchone()
            if row:
                return dict(row)
        return {}

    def sync_clipboard(self, local_device_id: str) -> Dict:
        """Capture current clipboard and store as sync entry."""
        if not self.enabled:
            return {"ok": False, "error": "Clipboard sync is disabled"}

        clip = self.get_current_clipboard()
        if not clip.get("content"):
            return {"ok": False, "error": "Clipboard is empty"}

        return self.store_clipboard_state(
            device_id=local_device_id,
            content=clip["content"],
            content_type=clip["content_type"],
        )

    def receive_clipboard(self, device_id: str, content: str,
                          content_type: str = "text") -> Dict:
        """Receive clipboard content from a remote device and optionally set locally."""
        if not self.enabled:
            return {"ok": False, "error": "Clipboard sync is disabled"}

        # Verify device trusted
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute("SELECT trust_level FROM devices WHERE device_id=?", (device_id,))
            row = cur.fetchone()
            if not row or row["trust_level"] < 1:
                self.logger.log_event("system", "clipboard.rejected", {
                    "device_id": device_id, "reason": "untrusted_device"
                })
                return {"ok": False, "error": "Device is not trusted"}

        result = self.store_clipboard_state(device_id, content, content_type)
        if result.get("ok"):
            self.logger.log_event("system", "clipboard.received", {
                "device_id": device_id, "content_type": content_type,
                "size": len(content),
            })
        return result


class AnionClipboardSyncService:
    """
    <node>
      <interface name='org.anion.v1.ClipboardSync'>
        <method name='GetCurrentClipboard'>
          <arg type='s' name='result' direction='out'/>
        </method>
        <method name='GetRemoteClipboard'>
          <arg type='s' name='result' direction='out'/>
        </method>
        <method name='SyncClipboard'>
          <arg type='s' name='device_id' direction='in'/>
          <arg type='s' name='result' direction='out'/>
        </method>
        <method name='ReceiveClipboard'>
          <arg type='s' name='device_id' direction='in'/>
          <arg type='s' name='content' direction='in'/>
          <arg type='s' name='content_type' direction='in'/>
          <arg type='s' name='result' direction='out'/>
        </method>
        <method name='SetEnabled'>
          <arg type='b' name='enabled' direction='in'/>
          <arg type='b' name='result' direction='out'/>
        </method>
        <method name='IsEnabled'>
          <arg type='b' name='result' direction='out'/>
        </method>
        <signal name='ClipboardSynced'>
          <arg type='s' name='device_id'/>
        </signal>
        <signal name='ClipboardReceived'>
          <arg type='s' name='device_id'/>
        </signal>
      </interface>
    </node>
    """
    ClipboardSynced = signal()
    ClipboardReceived = signal()

    def __init__(self, engine: ClipboardSyncEngine):
        self.engine = engine

    def GetCurrentClipboard(self) -> str:
        return json.dumps(self.engine.get_current_clipboard())

    def GetRemoteClipboard(self) -> str:
        return json.dumps(self.engine.get_latest_remote_clipboard())

    def SyncClipboard(self, device_id: str) -> str:
        result = self.engine.sync_clipboard(device_id)
        if result.get("ok"):
            GLib.idle_add(self.ClipboardSynced, device_id)
        return json.dumps(result)

    def ReceiveClipboard(self, device_id: str, content: str, content_type: str) -> str:
        result = self.engine.receive_clipboard(device_id, content, content_type)
        if result.get("ok"):
            GLib.idle_add(self.ClipboardReceived, device_id)
        return json.dumps(result)

    def SetEnabled(self, enabled: bool) -> bool:
        self.engine.enabled = enabled
        return True

    def IsEnabled(self) -> bool:
        return self.engine.enabled


def main():
    print("[anion-clipboard-sync] Starting...")
    sys_path = os.path.dirname(os.path.abspath(__file__))
    if sys_path not in sys.path:
        sys.path.insert(0, sys_path)

    logger = EventLogger()
    engine = ClipboardSyncEngine(logger)
    service = AnionClipboardSyncService(engine)

    bus = SessionBus()
    bus.publish("org.anion.v1.ClipboardSync", service)

    logger.log_event("system", "clipboard_sync.started", {})
    print("[anion-clipboard-sync] D-Bus service org.anion.v1.ClipboardSync started.")

    loop = GLib.MainLoop()
    try:
        loop.run()
    except KeyboardInterrupt:
        print("[anion-clipboard-sync] Stopping...")


if __name__ == "__main__":
    main()
