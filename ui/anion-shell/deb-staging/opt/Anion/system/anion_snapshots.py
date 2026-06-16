#!/usr/bin/env python3
"""
Anion Phase 6: Time Travel (Snapshot System)

File-level rollback using btrfs copy-on-write snapshots.
Falls back to cp-based directory copies on non-btrfs filesystems.

D-Bus: org.anion.v1.Snapshots
"""

import datetime as dt
import hashlib
import json
import os
import shutil
import subprocess
import sys

import gi

gi.require_version('GLib', '2.0')
from gi.repository import GLib
from pydbus import SessionBus
from pydbus.generic import signal

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from anion_ct import EventLogger


def _iso_now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


SNAPSHOT_BASE = os.path.expanduser("~/.anion/snapshots")


class SnapshotEngine:
    """Core snapshot operations with btrfs preferred, cp-based fallback."""

    def __init__(self, logger: EventLogger, bus=None):
        self.logger = logger
        self.bus = bus
        os.makedirs(SNAPSHOT_BASE, exist_ok=True)

    # ── Filesystem Detection ──

    def detect_filesystem(self, path: str) -> dict:
        """Detect the filesystem type of a given path."""
        abs_path = os.path.abspath(os.path.expanduser(path))
        result = {"path": abs_path, "fs_type": "unknown", "btrfs": False}

        # Try stat -f
        try:
            proc = subprocess.run(
                ["stat", "-f", "--format=%T", abs_path],
                capture_output=True, text=True, timeout=5)
            if proc.returncode == 0:
                fs_type = proc.stdout.strip().lower()
                result["fs_type"] = fs_type
                result["btrfs"] = "btrfs" in fs_type
                return result
        except Exception:
            pass

        # Try /proc/mounts
        try:
            real_path = os.path.realpath(abs_path)
            with open("/proc/mounts") as f:
                best_match = ("", "unknown")
                for line in f:
                    parts = line.strip().split()
                    if len(parts) >= 3:
                        mount_point = parts[1]
                        fs = parts[2]
                        if real_path.startswith(mount_point) and len(mount_point) > len(best_match[0]):
                            best_match = (mount_point, fs)
                result["fs_type"] = best_match[1]
                result["btrfs"] = "btrfs" in best_match[1].lower()
        except Exception:
            pass

        return result

    def _is_btrfs(self, path: str) -> bool:
        """Quick check if path is on btrfs."""
        return self.detect_filesystem(path).get("btrfs", False)

    # ── Create Snapshot ──

    def create_snapshot(self, path: str) -> dict:
        """Create a snapshot of a file or directory.

        Returns: {ok, snapshot_id, snapshot_path, method, ...}
        """
        abs_path = os.path.abspath(os.path.expanduser(path))
        if not os.path.exists(abs_path):
            return {"ok": False, "error": f"Path does not exist: {abs_path}"}

        ts = _iso_now()
        ts_slug = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d_%H-%M-%S_%f")
        path_hash = hashlib.sha256(abs_path.encode()).hexdigest()[:12]
        snap_name = f"{path_hash}_{ts_slug}"
        snap_path = os.path.join(SNAPSHOT_BASE, snap_name)

        method = "btrfs" if self._is_btrfs(abs_path) and os.path.isdir(abs_path) else "copy"

        try:
            if method == "btrfs":
                proc = subprocess.run(
                    ["btrfs", "subvolume", "snapshot", "-r", abs_path, snap_path],
                    capture_output=True, text=True, timeout=60)
                if proc.returncode != 0:
                    # Fallback to copy
                    method = "copy"
                    print(f"[anion-snapshots] btrfs snapshot failed, falling back to copy: {proc.stderr.strip()}")

            if method == "copy":
                if os.path.isdir(abs_path):
                    ignore_func = shutil.ignore_patterns('.venv', 'node_modules', '.git', '__pycache__')
                    shutil.copytree(abs_path, snap_path, symlinks=True, ignore=ignore_func)
                else:
                    os.makedirs(snap_path, exist_ok=True)
                    dest = os.path.join(snap_path, os.path.basename(abs_path))
                    shutil.copy2(abs_path, dest)
        except Exception as e:
            return {"ok": False, "error": f"Snapshot creation failed: {e}"}

        # Calculate size
        size_bytes = self._dir_size(snap_path)

        # Get active workspace ID
        ws_id = self._get_active_workspace_id()

        # Store in DB
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute(
                """INSERT INTO time_travel_snapshots
                   (path, snapshot_path, workspace_id, created_at, size_bytes, metadata)
                   VALUES (?,?,?,?,?,?)""",
                (abs_path, snap_path, ws_id, ts, size_bytes,
                 json.dumps({"method": method}))
            )
            snap_id = cur.lastrowid
            self.logger._conn.commit()

        self.logger.log_event("system", "snapshot.created", {
            "snapshot_id": snap_id,
            "path": abs_path,
            "snapshot_path": snap_path,
            "method": method,
            "size_bytes": size_bytes,
        })

        return {
            "ok": True,
            "snapshot_id": snap_id,
            "path": abs_path,
            "snapshot_path": snap_path,
            "method": method,
            "size_bytes": size_bytes,
            "created_at": ts,
        }

    # ── List Snapshots ──

    def list_snapshots(self, path: str = "") -> list[dict]:
        """List snapshots, optionally filtered by source path."""
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            if path:
                abs_path = os.path.abspath(os.path.expanduser(path))
                cur.execute(
                    "SELECT * FROM time_travel_snapshots WHERE path=? ORDER BY created_at DESC",
                    (abs_path,))
            else:
                cur.execute("SELECT * FROM time_travel_snapshots ORDER BY created_at DESC LIMIT 100")
            return [dict(r) for r in cur.fetchall()]

    def get_snapshot(self, snapshot_id: int) -> dict | None:
        """Get a single snapshot by ID."""
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute("SELECT * FROM time_travel_snapshots WHERE id=?", (snapshot_id,))
            row = cur.fetchone()
            return dict(row) if row else None

    # ── Preview Restore ──

    def preview_restore(self, snapshot_id: int) -> dict:
        """Show what would change without applying. ALWAYS call before restore."""
        snap = self.get_snapshot(snapshot_id)
        if not snap:
            return {"ok": False, "error": f"Snapshot {snapshot_id} not found"}

        snap_path = snap["snapshot_path"]
        original_path = snap["path"]

        if not os.path.exists(snap_path):
            return {"ok": False, "error": f"Snapshot data missing at {snap_path}"}

        # Build file diff
        diff = {"added": [], "modified": [], "removed": [], "unchanged": []}

        if os.path.isdir(snap_path):
            # For directory snapshots
            snap_files = set()
            for root, dirs, files in os.walk(snap_path):
                for f in files:
                    rel = os.path.relpath(os.path.join(root, f), snap_path)
                    snap_files.add(rel)

            orig_files = set()
            if os.path.isdir(original_path):
                for root, dirs, files in os.walk(original_path):
                    for f in files:
                        rel = os.path.relpath(os.path.join(root, f), original_path)
                        orig_files.add(rel)

            diff["added"] = sorted(orig_files - snap_files)  # Files added since snapshot
            diff["removed"] = sorted(snap_files - orig_files)  # Files removed since snapshot

            common = snap_files & orig_files
            for rel in sorted(common):
                snap_file = os.path.join(snap_path, rel)
                orig_file = os.path.join(original_path, rel)
                try:
                    if os.path.getsize(snap_file) != os.path.getsize(orig_file):
                        diff["modified"].append(rel)
                    else:
                        # Quick content check via hash
                        h1 = self._file_hash(snap_file)
                        h2 = self._file_hash(orig_file)
                        if h1 != h2:
                            diff["modified"].append(rel)
                        else:
                            diff["unchanged"].append(rel)
                except Exception:
                    diff["modified"].append(rel)
        else:
            # Single file snapshot
            snap_file = os.path.join(snap_path, os.path.basename(original_path))
            if os.path.exists(original_path) and os.path.exists(snap_file):
                h1 = self._file_hash(snap_file)
                h2 = self._file_hash(original_path)
                if h1 != h2:
                    diff["modified"].append(os.path.basename(original_path))
                else:
                    diff["unchanged"].append(os.path.basename(original_path))
            elif os.path.exists(snap_file):
                diff["removed"].append(os.path.basename(original_path))

        return {
            "ok": True,
            "snapshot_id": snapshot_id,
            "original_path": original_path,
            "snapshot_path": snap_path,
            "created_at": snap.get("created_at", ""),
            "diff": diff,
            "total_changes": len(diff["added"]) + len(diff["modified"]) + len(diff["removed"]),
        }

    # ── Restore Snapshot ──

    def restore_snapshot(self, snapshot_id: int) -> dict:
        """Restore from a snapshot. ALWAYS creates a backup of current state first.

        Call preview_restore() first to see what will change.
        """
        snap = self.get_snapshot(snapshot_id)
        if not snap:
            return {"ok": False, "error": f"Snapshot {snapshot_id} not found"}

        snap_path = snap["snapshot_path"]
        original_path = snap["path"]

        if not os.path.exists(snap_path):
            return {"ok": False, "error": f"Snapshot data missing at {snap_path}"}

        # Safety: create a backup of the current state
        backup_result = {"ok": False}
        if os.path.exists(original_path):
            backup_result = self.create_snapshot(original_path)
            if not backup_result.get("ok"):
                return {"ok": False, "error": f"Failed to create safety backup: {backup_result.get('error', 'unknown')}"}

        # Perform restore
        try:
            if os.path.isdir(original_path) and os.path.isdir(snap_path):
                # Check if snapshot is a single-file snapshot (contains just 1 file)
                snap_contents = os.listdir(snap_path)
                if len(snap_contents) == 1 and os.path.isfile(os.path.join(snap_path, snap_contents[0])):
                    # Single file restore
                    src = os.path.join(snap_path, snap_contents[0])
                    shutil.copy2(src, original_path)
                else:
                    # Directory restore: sync snapshot contents to original
                    # Avoid rmtree so we don't destroy ignored dirs like .venv
                    shutil.copytree(snap_path, original_path, symlinks=True, dirs_exist_ok=True)
            elif os.path.isfile(original_path) or not os.path.exists(original_path):
                # Single file or new file
                snap_contents = os.listdir(snap_path)
                if snap_contents:
                    src = os.path.join(snap_path, snap_contents[0])
                    if os.path.isfile(src):
                        os.makedirs(os.path.dirname(original_path), exist_ok=True)
                        shutil.copy2(src, original_path)
                    else:
                        if os.path.exists(original_path):
                            shutil.rmtree(original_path)
                        shutil.copytree(src, original_path, symlinks=True)
            else:
                return {"ok": False, "error": "Unsupported restore scenario"}

        except Exception as e:
            return {"ok": False, "error": f"Restore failed: {e}",
                    "backup_id": backup_result.get("snapshot_id")}

        self.logger.log_event("system", "snapshot.restored", {
            "snapshot_id": snapshot_id,
            "path": original_path,
            "backup_id": backup_result.get("snapshot_id"),
        })

        return {
            "ok": True,
            "snapshot_id": snapshot_id,
            "path": original_path,
            "backup_id": backup_result.get("snapshot_id"),
            "message": f"Restored {original_path} from snapshot {snapshot_id}. Backup at snapshot {backup_result.get('snapshot_id', 'N/A')}.",
        }

    # ── Delete Snapshot ──

    def delete_snapshot(self, snapshot_id: int) -> dict:
        """Delete a snapshot and clean up files."""
        snap = self.get_snapshot(snapshot_id)
        if not snap:
            return {"ok": False, "error": f"Snapshot {snapshot_id} not found"}

        snap_path = snap["snapshot_path"]

        # Remove snapshot data
        try:
            if os.path.exists(snap_path):
                # Try btrfs delete first
                if self._is_btrfs(snap_path):
                    proc = subprocess.run(
                        ["btrfs", "subvolume", "delete", snap_path],
                        capture_output=True, text=True, timeout=30)
                    if proc.returncode != 0:
                        # Fallback to rm
                        shutil.rmtree(snap_path)
                else:
                    shutil.rmtree(snap_path)
        except Exception as e:
            return {"ok": False, "error": f"Failed to remove snapshot data: {e}"}

        # Remove from DB
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute("DELETE FROM time_travel_snapshots WHERE id=?", (snapshot_id,))
            self.logger._conn.commit()

        self.logger.log_event("system", "snapshot.deleted", {
            "snapshot_id": snapshot_id,
            "path": snap.get("path", ""),
        })

        return {"ok": True, "snapshot_id": snapshot_id, "deleted_path": snap_path}

    # ── Helpers ──

    def _dir_size(self, path: str) -> int:
        """Calculate total size of a directory or file."""
        total = 0
        try:
            if os.path.isfile(path):
                return os.path.getsize(path)
            for root, dirs, files in os.walk(path):
                for f in files:
                    fp = os.path.join(root, f)
                    try:
                        total += os.path.getsize(fp)
                    except OSError:
                        pass
        except Exception:
            pass
        return total

    def _file_hash(self, path: str) -> str:
        """SHA-256 hash of a file."""
        h = hashlib.sha256()
        try:
            with open(path, "rb") as f:
                for chunk in iter(lambda: f.read(65536), b""):
                    h.update(chunk)
        except Exception:
            return ""
        return h.hexdigest()

    def _get_active_workspace_id(self) -> int | None:
        """Get the active workspace ID if available."""
        if not self.bus:
            return None
        try:
            ws_srv = self.bus.get("org.anion.v1.Workspace")
            ws_json = ws_srv.GetActiveWorkspace()
            if ws_json and ws_json != "{}":
                return json.loads(ws_json).get("id")
        except Exception:
            pass
        return None


class AnionSnapshotService:
    """
    <node>
      <interface name='org.anion.v1.Snapshots'>
        <method name='CreateSnapshot'>
          <arg type='s' name='path' direction='in'/>
          <arg type='s' name='result' direction='out'/>
        </method>
        <method name='ListSnapshots'>
          <arg type='s' name='path' direction='in'/>
          <arg type='s' name='result' direction='out'/>
        </method>
        <method name='PreviewRestore'>
          <arg type='i' name='snapshot_id' direction='in'/>
          <arg type='s' name='result' direction='out'/>
        </method>
        <method name='RestoreSnapshot'>
          <arg type='i' name='snapshot_id' direction='in'/>
          <arg type='s' name='result' direction='out'/>
        </method>
        <method name='DeleteSnapshot'>
          <arg type='i' name='snapshot_id' direction='in'/>
          <arg type='s' name='result' direction='out'/>
        </method>
        <method name='DetectFilesystem'>
          <arg type='s' name='path' direction='in'/>
          <arg type='s' name='result' direction='out'/>
        </method>
        <signal name='SnapshotCreated'>
          <arg type='i' name='snapshot_id'/>
        </signal>
        <signal name='SnapshotRestored'>
          <arg type='i' name='snapshot_id'/>
        </signal>
      </interface>
    </node>
    """
    SnapshotCreated = signal()
    SnapshotRestored = signal()

    def __init__(self, engine: SnapshotEngine):
        self.engine = engine

    def CreateSnapshot(self, path: str) -> str:
        result = self.engine.create_snapshot(path)
        if result.get("ok"):
            GLib.idle_add(self.SnapshotCreated, result.get("snapshot_id", 0))
        return json.dumps(result)

    def ListSnapshots(self, path: str) -> str:
        return json.dumps(self.engine.list_snapshots(path))

    def PreviewRestore(self, snapshot_id: int) -> str:
        return json.dumps(self.engine.preview_restore(snapshot_id))

    def RestoreSnapshot(self, snapshot_id: int) -> str:
        result = self.engine.restore_snapshot(snapshot_id)
        if result.get("ok"):
            GLib.idle_add(self.SnapshotRestored, snapshot_id)
        return json.dumps(result)

    def DeleteSnapshot(self, snapshot_id: int) -> str:
        return json.dumps(self.engine.delete_snapshot(snapshot_id))

    def DetectFilesystem(self, path: str) -> str:
        return json.dumps(self.engine.detect_filesystem(path))


def main():
    print("[anion-snapshots] Starting...")
    sys_path = os.path.dirname(os.path.abspath(__file__))
    if sys_path not in sys.path:
        sys.path.insert(0, sys_path)

    bus = SessionBus()
    logger = EventLogger()
    engine = SnapshotEngine(logger, bus)
    service = AnionSnapshotService(engine)
    bus.publish("org.anion.v1.Snapshots", service)

    logger.log_event("system", "snapshots.started", {})
    print("[anion-snapshots] D-Bus service org.anion.v1.Snapshots started.")

    loop = GLib.MainLoop()
    try:
        loop.run()
    except KeyboardInterrupt:
        print("[anion-snapshots] Stopping...")


if __name__ == "__main__":
    main()
