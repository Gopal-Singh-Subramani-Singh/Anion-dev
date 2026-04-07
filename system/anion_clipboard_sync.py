#!/usr/bin/env python3
"""
Anion Phase 9: Clipboard Continuity Service

Syncs clipboard across trusted devices with:
  - Clipboard history (last N entries per device)
  - Content deduplication via hash
  - Size enforcement & safety validation
  - Configurable limits

D-Bus: org.anion.v1.ClipboardSync
"""

import datetime as dt
import hashlib
import json
import os
import subprocess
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


# Max clipboard content size for sync (64KB default)
MAX_CLIPBOARD_SIZE = 65536

# Max history entries per device
MAX_HISTORY_PER_DEVICE = 20

# Dedup window (seconds)
CLIPBOARD_DEDUP_WINDOW_S = 60

# Config path
CLIPBOARD_CONFIG_PATH = os.path.expanduser("~/.anion/clipboard_config.json")

# Default excluded apps
DEFAULT_EXCLUDED_APPS = ["keepassxc", "1password", "bitwarden", "gnome-keyring"]


def load_clipboard_config() -> Dict:
    defaults = {
        "enabled": False,
        "excluded_apps": DEFAULT_EXCLUDED_APPS,
        "max_size": MAX_CLIPBOARD_SIZE,
        "max_history_per_device": MAX_HISTORY_PER_DEVICE,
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


def _content_hash(content: str) -> str:
    """SHA256 hash of clipboard content for deduplication."""
    return hashlib.sha256(content.encode("utf-8", errors="replace")).hexdigest()


def _sanitize_content(content: str) -> str:
    """Strip null bytes and ensure valid UTF-8."""
    return content.replace("\x00", "").encode("utf-8", errors="replace").decode("utf-8")


class ClipboardSyncEngine:
    """Core clipboard sync logic with history and deduplication."""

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

        if content.startswith("/") and "\n" not in content and os.path.exists(content.strip()):
            content_type = "file_ref"

        return {
            "content": content[:self.config.get("max_size", MAX_CLIPBOARD_SIZE)],
            "content_type": content_type,
            "size": len(content),
        }

    def set_clipboard(self, content: str, content_type: str = "text") -> bool:
        """Set local clipboard content."""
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
        """Store a clipboard entry from a device with dedup and history limit."""
        max_size = self.config.get("max_size", MAX_CLIPBOARD_SIZE)

        # Sanitize content
        content = _sanitize_content(content)

        # Size check
        if len(content) > max_size:
            self.logger.log_event("system", "clipboard.rejected", {
                "device_id": device_id, "reason": "exceeds_size_limit",
                "size": len(content), "max_size": max_size,
            })
            return {"ok": False, "error": f"Content exceeds max size ({max_size} bytes)"}

        if content_type not in ("text", "file_ref"):
            return {"ok": False, "error": f"Invalid content_type: {content_type}"}

        # Dedup check: same content from same device within window
        chash = _content_hash(content)
        if self._is_duplicate(device_id, chash):
            self.logger.log_event("system", "clipboard.duplicate_skipped", {
                "device_id": device_id, "content_hash": chash[:16],
            })
            return {"ok": True, "status": "duplicate_skipped"}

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

        # Enforce history limit per device
        self._trim_history(device_id)

        self.logger.log_event("system", "clipboard.synced", {
            "device_id": device_id, "content_type": content_type,
            "size": len(content), "clip_id": clip_id,
        })
        return {"ok": True, "clip_id": clip_id, "ts": now}

    def _is_duplicate(self, device_id: str, content_hash: str) -> bool:
        """Check if identical content was stored recently for this device."""
        cutoff = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(seconds=CLIPBOARD_DEDUP_WINDOW_S)).strftime("%Y-%m-%dT%H:%M:%SZ")
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute(
                """SELECT content FROM clipboard_state
                   WHERE device_id=? AND ts >= ?
                   ORDER BY ts DESC LIMIT 5""",
                (device_id, cutoff)
            )
            for row in cur.fetchall():
                if _content_hash(row["content"]) == content_hash:
                    return True
        return False

    def _trim_history(self, device_id: str):
        """Keep only the last N entries per device."""
        max_history = self.config.get("max_history_per_device", MAX_HISTORY_PER_DEVICE)
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute(
                """SELECT id FROM clipboard_state WHERE device_id=?
                   ORDER BY ts DESC LIMIT -1 OFFSET ?""",
                (device_id, max_history)
            )
            old_ids = [r["id"] for r in cur.fetchall()]
            if old_ids:
                placeholders = ",".join(["?"] * len(old_ids))
                cur.execute(f"DELETE FROM clipboard_state WHERE id IN ({placeholders})", old_ids)
                self.logger._conn.commit()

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

    # ── Phase 9: Clipboard History ──

    def get_clipboard_history(self, device_id: str, limit: int = 20) -> List[Dict]:
        """Get clipboard history for a specific device."""
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute(
                """SELECT id, device_id, content_type,
                          SUBSTR(content, 1, 200) AS content_preview,
                          LENGTH(content) AS content_size, ts
                   FROM clipboard_state WHERE device_id=?
                   ORDER BY ts DESC LIMIT ?""",
                (device_id, limit)
            )
            return [dict(r) for r in cur.fetchall()]

    def get_all_clipboard_history(self, limit: int = 50) -> List[Dict]:
        """Get clipboard history across all devices."""
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute(
                """SELECT c.id, c.device_id, c.content_type,
                          SUBSTR(c.content, 1, 200) AS content_preview,
                          LENGTH(c.content) AS content_size, c.ts,
                          d.device_name
                   FROM clipboard_state c
                   LEFT JOIN devices d ON c.device_id = d.device_id
                   ORDER BY c.ts DESC LIMIT ?""",
                (limit,)
            )
            return [dict(r) for r in cur.fetchall()]

    def set_max_size(self, max_size: int) -> bool:
        """Update the max clipboard size limit."""
        if max_size < 1024 or max_size > 1048576:  # 1KB to 1MB
            return False
        self.config["max_size"] = max_size
        save_clipboard_config(self.config)
        return True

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
        if result.get("ok") and result.get("status") != "duplicate_skipped":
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
        <method name='GetClipboardHistory'>
          <arg type='s' name='device_id' direction='in'/>
          <arg type='i' name='limit' direction='in'/>
          <arg type='s' name='result' direction='out'/>
        </method>
        <method name='GetAllClipboardHistory'>
          <arg type='i' name='limit' direction='in'/>
          <arg type='s' name='result' direction='out'/>
        </method>
        <method name='SetMaxSize'>
          <arg type='i' name='max_size' direction='in'/>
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

    def GetClipboardHistory(self, device_id: str, limit: int) -> str:
        return json.dumps(self.engine.get_clipboard_history(device_id, limit))

    def GetAllClipboardHistory(self, limit: int) -> str:
        return json.dumps(self.engine.get_all_clipboard_history(limit))

    def SetMaxSize(self, max_size: int) -> bool:
        return self.engine.set_max_size(max_size)


def main():
    print("[anion-clipboard-sync] Starting (Phase 9)...")
    sys_path = os.path.dirname(os.path.abspath(__file__))
    if sys_path not in sys.path:
        sys.path.insert(0, sys_path)

    logger = EventLogger()
    engine = ClipboardSyncEngine(logger)
    service = AnionClipboardSyncService(engine)

    bus = SessionBus()
    bus.publish("org.anion.v1.ClipboardSync", service)

    logger.log_event("system", "clipboard_sync.started", {"version": "9"})
    print("[anion-clipboard-sync] D-Bus service org.anion.v1.ClipboardSync started.")

    loop = GLib.MainLoop()
    try:
        loop.run()
    except KeyboardInterrupt:
        print("[anion-clipboard-sync] Stopping...")


if __name__ == "__main__":
    main()
