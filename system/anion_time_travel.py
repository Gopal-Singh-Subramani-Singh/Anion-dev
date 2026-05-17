#!/usr/bin/env python3
"""
Anion Phase K — Subsystem D: Time Travel Versioning (Enhanced)

Extends the Phase 6 SnapshotEngine with:
  - Scope-based snapshots (file, directory, thread, workspace, project)
  - Meaningful labels (auto-generated and user-provided)
  - ZFS snapshot backend detection
  - Thread/workspace snapshot support
  - Snapshot triggers before risky actions
  - Diff/preview enhancements
  - FUSE-compatible snapshot metadata

Flow: create → label → diff → preview → approve → restore → log
"""

import datetime as dt
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from anion_ct import EventLogger

SNAPSHOT_BASE = os.path.expanduser("~/.anion/snapshots")

# Directories and patterns to ALWAYS exclude from snapshots.
# These are reproducible artifacts that waste disk and copy time.
SNAPSHOT_EXCLUDE_DIRS = {
    ".git",
    ".venv",
    "venv",
    "env",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    "node_modules",
    "target",         # Rust/Cargo build cache
    "dist",
    "build",
    ".next",
    ".nuxt",
    ".tox",
    ".eggs",
    "*.egg-info",
    ".cache",
    ".cargo",
    ".rustup",
}

# Max file size to include in snapshot (50 MB)
SNAPSHOT_MAX_FILE_SIZE = 50 * 1024 * 1024


def _snapshot_ignore(directory, contents):
    """shutil.copytree ignore function: skip heavy reproducible dirs and large files."""
    ignored = []
    for name in contents:
        # Skip excluded directory names
        if name in SNAPSHOT_EXCLUDE_DIRS or name.endswith(".egg-info"):
            ignored.append(name)
            continue
        fullpath = os.path.join(directory, name)
        # Skip large files (binaries, archives, etc.)
        if os.path.isfile(fullpath):
            try:
                if os.path.getsize(fullpath) > SNAPSHOT_MAX_FILE_SIZE:
                    ignored.append(name)
            except OSError:
                pass
    return set(ignored)


def _iso_now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _date_slug() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d")


# ── Snapshot Backend Detection ──

class SnapshotBackend:
    """Base class for snapshot backends."""

    def available(self) -> bool:
        return False

    def create_snapshot(self, scope: Dict, label: str) -> Dict:
        raise NotImplementedError

    def list_snapshots(self, scope: Optional[Dict] = None) -> List[Dict]:
        raise NotImplementedError

    def diff_snapshot(self, snapshot_id: str) -> Dict:
        raise NotImplementedError

    def restore_snapshot(self, snapshot_id: str,
                         targets: Optional[List[str]] = None) -> Dict:
        raise NotImplementedError


class BtrfsSnapshotBackend(SnapshotBackend):
    """Btrfs CoW snapshot backend."""

    def available(self) -> bool:
        try:
            proc = subprocess.run(
                ["btrfs", "--version"],
                capture_output=True, timeout=5,
            )
            return proc.returncode == 0
        except Exception:
            return False

    def is_btrfs(self, path: str) -> bool:
        """Check if path is on a btrfs filesystem."""
        try:
            proc = subprocess.run(
                ["stat", "-f", "--format=%T", path],
                capture_output=True, text=True, timeout=5,
            )
            return "btrfs" in proc.stdout.strip().lower() if proc.returncode == 0 else False
        except Exception:
            return False

    def create_btrfs_snapshot(self, source: str, dest: str) -> bool:
        """Create a btrfs read-only snapshot."""
        try:
            proc = subprocess.run(
                ["btrfs", "subvolume", "snapshot", "-r", source, dest],
                capture_output=True, text=True, timeout=60,
            )
            return proc.returncode == 0
        except Exception:
            return False


class ZfsSnapshotBackend(SnapshotBackend):
    """ZFS snapshot backend."""

    def available(self) -> bool:
        try:
            proc = subprocess.run(
                ["zfs", "version"],
                capture_output=True, timeout=5,
            )
            return proc.returncode == 0
        except Exception:
            return False

    def is_zfs(self, path: str) -> bool:
        """Check if path is on a ZFS filesystem."""
        try:
            proc = subprocess.run(
                ["stat", "-f", "--format=%T", path],
                capture_output=True, text=True, timeout=5,
            )
            return "zfs" in proc.stdout.strip().lower() if proc.returncode == 0 else False
        except Exception:
            return False


class FileCopySnapshotBackend(SnapshotBackend):
    """Fallback file-copy snapshot backend.

    Works on any filesystem. Copies to ~/.anion/snapshots/.
    """

    def available(self) -> bool:
        return True

    def create_file_snapshot(self, source: str, dest: str) -> bool:
        """Copy source to dest as a snapshot.

        Directories are copied with smart exclusions (see _snapshot_ignore):
          - .git, .venv, node_modules, target/, __pycache__, dist/, build/
          - Individual files larger than SNAPSHOT_MAX_FILE_SIZE (50 MB)
        This keeps snapshots small and fast.
        """
        try:
            if os.path.isdir(source):
                shutil.copytree(
                    source, dest,
                    symlinks=True,
                    ignore=_snapshot_ignore,
                    dirs_exist_ok=True,
                )
            else:
                # Single file: skip if too large
                if os.path.getsize(source) > SNAPSHOT_MAX_FILE_SIZE:
                    return False
                os.makedirs(dest, exist_ok=True)
                shutil.copy2(source, os.path.join(dest, os.path.basename(source)))
            return True
        except Exception:
            return False


# ── Enhanced Time Travel Engine ──

class TimeTravelEngine:
    """Phase K enhanced time travel system.

    Supports:
      - Scoped snapshots (file, directory, thread, workspace, project)
      - Meaningful labels
      - Multi-backend (btrfs, zfs, file-copy)
      - Thread/workspace integration
      - Risky action triggers
    """

    def __init__(self, logger: EventLogger, bus=None):
        self.logger = logger
        self.bus = bus
        os.makedirs(SNAPSHOT_BASE, exist_ok=True)

        # Init backends
        self._btrfs = BtrfsSnapshotBackend()
        self._zfs = ZfsSnapshotBackend()
        self._filecopy = FileCopySnapshotBackend()

    # ── Backend Detection ──

    def detect_backend(self, path: str) -> str:
        """Detect the best snapshot backend for a path."""
        abs_path = os.path.abspath(os.path.expanduser(path))

        if self._btrfs.available() and self._btrfs.is_btrfs(abs_path):
            return "btrfs"
        if self._zfs.available() and self._zfs.is_zfs(abs_path):
            return "zfs"
        return "file_copy"

    # ── Create Snapshot ──

    def create_snapshot(self, scope: Dict[str, Any], label: str = "") -> Dict[str, Any]:
        """Create a snapshot with scope and label.

        scope dict:
          - scope_type: "file", "directory", "thread", "workspace", "project", "config"
          - scope_id: thread slug, workspace name, etc.
          - paths: list of paths to snapshot
          - trigger: what caused this snapshot (e.g. "cleanup", "user_request")

        label: human-readable label (auto-generated if empty)
        """
        scope_type = scope.get("scope_type", "file")
        scope_id = scope.get("scope_id", "")
        paths = scope.get("paths", [])
        trigger = scope.get("trigger", "manual")

        if not paths:
            return {"ok": False, "error": "No paths specified for snapshot"}

        # Resolve paths
        resolved_paths = [os.path.abspath(os.path.expanduser(p)) for p in paths]

        # Verify paths exist
        existing_paths = [p for p in resolved_paths if os.path.exists(p)]
        if not existing_paths:
            return {"ok": False, "error": "None of the specified paths exist"}

        # Auto-generate label if not provided
        if not label:
            label = self._generate_label(scope_type, scope_id, trigger)

        # Create snapshot directory
        ts_slug = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d_%H-%M-%S")
        snap_id = str(uuid.uuid4())[:8]
        snap_dir_name = f"{ts_slug}_{scope_type}_{snap_id}"
        snap_dir = os.path.join(SNAPSHOT_BASE, snap_dir_name)
        os.makedirs(snap_dir, exist_ok=True)

        # Determine backend from first path
        backend = self.detect_backend(existing_paths[0])
        method = "file_copy"  # Default

        # Snapshot each path
        snapshots = []
        total_size = 0
        for path in existing_paths:
            basename = os.path.basename(path)
            dest = os.path.join(snap_dir, basename)

            success = False
            if backend == "btrfs" and os.path.isdir(path):
                success = self._btrfs.create_btrfs_snapshot(path, dest)
                if success:
                    method = "btrfs"

            if not success:
                success = self._filecopy.create_file_snapshot(path, dest)
                method = "file_copy"

            if success:
                snapshots.append({
                    "source": path,
                    "dest": dest,
                    "size": self._dir_size(dest),
                })
                total_size += snapshots[-1]["size"]

        if not snapshots:
            # Clean up empty snap dir
            try:
                os.rmdir(snap_dir)
            except Exception:
                pass
            return {"ok": False, "error": "Failed to create any snapshots"}

        # Write metadata file
        meta = {
            "snapshot_id": snap_id,
            "scope_type": scope_type,
            "scope_id": scope_id,
            "label": label,
            "trigger": trigger,
            "method": method,
            "created_at": _iso_now(),
            "paths": [s["source"] for s in snapshots],
            "total_size": total_size,
        }
        with open(os.path.join(snap_dir, "__snapshot_meta__.json"), "w") as f:
            json.dump(meta, f, indent=2)

        # Store in DB
        db_id = self._db_store_snapshot(snap_id, meta, snap_dir)

        self.logger.log_event("system", "time_travel.snapshot_created", {
            "snapshot_id": snap_id,
            "scope_type": scope_type,
            "scope_id": scope_id,
            "label": label,
            "method": method,
            "file_count": len(snapshots),
            "total_size": total_size,
        })

        return {
            "ok": True,
            "snapshot_id": snap_id,
            "db_id": db_id,
            "label": label,
            "scope_type": scope_type,
            "scope_id": scope_id,
            "method": method,
            "snapshot_dir": snap_dir,
            "file_count": len(snapshots),
            "total_size": total_size,
            "created_at": meta["created_at"],
        }

    # ── List Snapshots ──

    def list_snapshots(self, scope: Optional[Dict] = None) -> List[Dict]:
        """List snapshots, optionally filtered by scope."""
        try:
            with self.logger._lock:
                cur = self.logger._conn.cursor()
                if scope:
                    scope_type = scope.get("scope_type", "")
                    scope_id = scope.get("scope_id", "")
                    if scope_type and scope_id:
                        cur.execute(
                            "SELECT * FROM snapshots WHERE scope_type=? AND scope_id=? AND status='active' ORDER BY created_at DESC LIMIT 50",
                            (scope_type, scope_id),
                        )
                    elif scope_type:
                        cur.execute(
                            "SELECT * FROM snapshots WHERE scope_type=? AND status='active' ORDER BY created_at DESC LIMIT 50",
                            (scope_type,),
                        )
                    else:
                        cur.execute(
                            "SELECT * FROM snapshots WHERE status='active' ORDER BY created_at DESC LIMIT 50"
                        )
                else:
                    cur.execute(
                        "SELECT * FROM snapshots WHERE status='active' ORDER BY created_at DESC LIMIT 50"
                    )
                return [dict(r) for r in cur.fetchall()]
        except Exception:
            return []

    def get_snapshot(self, snapshot_id: str) -> Optional[Dict]:
        """Get a single snapshot by ID."""
        try:
            with self.logger._lock:
                cur = self.logger._conn.cursor()
                cur.execute("SELECT * FROM snapshots WHERE id=?", (snapshot_id,))
                row = cur.fetchone()
                return dict(row) if row else None
        except Exception:
            return None

    # ── Diff / Preview ──

    def diff_snapshot(self, snapshot_id: str) -> Dict[str, Any]:
        """Show what changed since the snapshot was taken."""
        snap = self.get_snapshot(snapshot_id)
        if not snap:
            return {"ok": False, "error": f"Snapshot {snapshot_id} not found"}

        meta_json = snap.get("metadata_json", "{}")
        try:
            meta = json.loads(meta_json)
        except Exception:
            meta = {}

        snap_dir = meta.get("snapshot_dir", "")
        if not snap_dir or not os.path.isdir(snap_dir):
            return {"ok": False, "error": "Snapshot directory not found"}

        original_paths = meta.get("paths", [])
        diff_results = {
            "added": [],
            "modified": [],
            "removed": [],
            "unchanged": [],
        }

        for orig_path in original_paths:
            basename = os.path.basename(orig_path)
            snap_path = os.path.join(snap_dir, basename)

            if not os.path.exists(snap_path):
                continue

            if os.path.isdir(snap_path):
                self._diff_directory(snap_path, orig_path, diff_results)
            else:
                snap_file = snap_path
                if os.path.isdir(snap_path):
                    snap_file = os.path.join(snap_path, basename)
                self._diff_file(snap_file, orig_path, diff_results)

        total_changes = len(diff_results["added"]) + len(diff_results["modified"]) + len(diff_results["removed"])

        return {
            "ok": True,
            "snapshot_id": snapshot_id,
            "label": snap.get("label", ""),
            "created_at": snap.get("created_at", ""),
            "diff": diff_results,
            "total_changes": total_changes,
            "risk_level": "low" if total_changes < 5 else ("medium" if total_changes < 20 else "high"),
        }

    # ── Restore ──

    def restore_snapshot(self, snapshot_id: str,
                         targets: Optional[List[str]] = None) -> Dict[str, Any]:
        """Restore from a snapshot.

        ALWAYS creates a backup of current state first.
        If targets is provided, only those files are restored.
        """
        snap = self.get_snapshot(snapshot_id)
        if not snap:
            return {"ok": False, "error": f"Snapshot {snapshot_id} not found"}

        meta_json = snap.get("metadata_json", "{}")
        try:
            meta = json.loads(meta_json)
        except Exception:
            meta = {}

        snap_dir = meta.get("snapshot_dir", "")
        original_paths = meta.get("paths", [])

        if not snap_dir or not os.path.isdir(snap_dir):
            return {"ok": False, "error": "Snapshot directory not found"}

        # Create safety backup
        backup_result = self.create_snapshot(
            scope={
                "scope_type": "backup",
                "scope_id": f"before-restore-{snapshot_id}",
                "paths": [p for p in original_paths if os.path.exists(p)],
                "trigger": "restore_safety",
            },
            label=f"before-restore-{snapshot_id}-{_date_slug()}",
        )

        if not backup_result.get("ok"):
            return {"ok": False, "error": f"Failed to create safety backup: {backup_result.get('error')}"}

        # Perform restore
        restored = []
        errors = []

        for orig_path in original_paths:
            basename = os.path.basename(orig_path)
            snap_path = os.path.join(snap_dir, basename)

            if not os.path.exists(snap_path):
                continue

            # If targets specified, only restore matching files
            if targets:
                if orig_path not in targets and basename not in targets:
                    continue

            try:
                if os.path.isdir(snap_path) and os.path.isdir(orig_path):
                    shutil.rmtree(orig_path)
                    shutil.copytree(snap_path, orig_path, symlinks=True)
                elif os.path.isfile(snap_path):
                    os.makedirs(os.path.dirname(orig_path), exist_ok=True)
                    shutil.copy2(snap_path, orig_path)
                elif os.path.isdir(snap_path):
                    # Snap path is a dir containing the file
                    snap_file = os.path.join(snap_path, basename)
                    if os.path.exists(snap_file):
                        os.makedirs(os.path.dirname(orig_path), exist_ok=True)
                        shutil.copy2(snap_file, orig_path)

                restored.append(orig_path)
            except Exception as e:
                errors.append({"path": orig_path, "error": str(e)})

        self.logger.log_event("system", "time_travel.snapshot_restored", {
            "snapshot_id": snapshot_id,
            "backup_id": backup_result.get("snapshot_id"),
            "restored_count": len(restored),
            "error_count": len(errors),
        })

        return {
            "ok": len(restored) > 0,
            "snapshot_id": snapshot_id,
            "backup_id": backup_result.get("snapshot_id"),
            "restored": restored,
            "errors": errors,
            "message": f"Restored {len(restored)} item(s). Safety backup: {backup_result.get('snapshot_id')}",
        }

    # ── Thread Snapshot ──

    def snapshot_thread(self, thread_slug: str, label: str = "",
                        trigger: str = "manual") -> Dict[str, Any]:
        """Snapshot all key files in a semantic thread."""
        # Get thread files from semantic thread engine
        thread_paths = self._get_thread_paths(thread_slug)
        if not thread_paths:
            return {"ok": False, "error": f"No files found for thread '{thread_slug}'"}

        if not label:
            label = f"thread-{thread_slug}-{_date_slug()}"

        return self.create_snapshot(
            scope={
                "scope_type": "thread",
                "scope_id": thread_slug,
                "paths": thread_paths,
                "trigger": trigger,
            },
            label=label,
        )

    # ── Workspace Snapshot ──

    def snapshot_workspace(self, workspace_name: str, label: str = "",
                           trigger: str = "manual") -> Dict[str, Any]:
        """Snapshot key files in a workspace."""
        ws_paths = self._get_workspace_paths(workspace_name)
        if not ws_paths:
            return {"ok": False, "error": f"No files found for workspace '{workspace_name}'"}

        if not label:
            label = f"workspace-{workspace_name}-{_date_slug()}"

        return self.create_snapshot(
            scope={
                "scope_type": "workspace",
                "scope_id": workspace_name,
                "paths": ws_paths,
                "trigger": trigger,
            },
            label=label,
        )

    # ── Pre-Action Triggers ──

    def snapshot_before_action(self, action_type: str,
                                paths: List[str]) -> Dict[str, Any]:
        """Create a snapshot before a risky action (cleanup, move, delete)."""
        label = f"before-{action_type}-{_date_slug()}"
        return self.create_snapshot(
            scope={
                "scope_type": "pre_action",
                "scope_id": action_type,
                "paths": paths,
                "trigger": action_type,
            },
            label=label,
        )

    # ── Helpers ──

    def _generate_label(self, scope_type: str, scope_id: str, trigger: str) -> str:
        """Generate a meaningful snapshot label."""
        date = _date_slug()
        if trigger == "cleanup":
            return f"before-cleanup-{scope_id or 'files'}-{date}"
        elif trigger == "restore_safety":
            return f"safety-backup-{date}"
        elif scope_type == "thread":
            return f"thread-{scope_id}-{date}"
        elif scope_type == "workspace":
            return f"workspace-{scope_id}-{date}"
        elif scope_type == "file":
            return f"file-snapshot-{date}"
        else:
            return f"{scope_type}-{scope_id or 'snapshot'}-{date}"

    def _diff_directory(self, snap_dir: str, orig_dir: str, results: Dict):
        """Diff a directory snapshot against the original."""
        snap_files = set()
        for root, dirs, files in os.walk(snap_dir):
            for f in files:
                if f == "__snapshot_meta__.json":
                    continue
                rel = os.path.relpath(os.path.join(root, f), snap_dir)
                snap_files.add(rel)

        orig_files = set()
        if os.path.isdir(orig_dir):
            for root, dirs, files in os.walk(orig_dir):
                for f in files:
                    rel = os.path.relpath(os.path.join(root, f), orig_dir)
                    orig_files.add(rel)

        results["added"].extend(sorted(orig_files - snap_files))
        results["removed"].extend(sorted(snap_files - orig_files))

        for rel in sorted(snap_files & orig_files):
            snap_file = os.path.join(snap_dir, rel)
            orig_file = os.path.join(orig_dir, rel)
            try:
                if os.path.getsize(snap_file) != os.path.getsize(orig_file):
                    results["modified"].append(rel)
                else:
                    h1 = self._file_hash(snap_file)
                    h2 = self._file_hash(orig_file)
                    if h1 != h2:
                        results["modified"].append(rel)
                    else:
                        results["unchanged"].append(rel)
            except Exception:
                results["modified"].append(rel)

    def _diff_file(self, snap_file: str, orig_file: str, results: Dict):
        """Diff a single file snapshot."""
        basename = os.path.basename(orig_file)
        if not os.path.exists(orig_file):
            results["removed"].append(basename)
        elif not os.path.exists(snap_file):
            results["added"].append(basename)
        else:
            h1 = self._file_hash(snap_file)
            h2 = self._file_hash(orig_file)
            if h1 != h2:
                results["modified"].append(basename)
            else:
                results["unchanged"].append(basename)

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

    def _dir_size(self, path: str) -> int:
        """Total size of a directory."""
        total = 0
        try:
            if os.path.isfile(path):
                return os.path.getsize(path)
            for root, dirs, files in os.walk(path):
                for f in files:
                    try:
                        total += os.path.getsize(os.path.join(root, f))
                    except OSError:
                        pass
        except Exception:
            pass
        return total

    def _get_thread_paths(self, thread_slug: str) -> List[str]:
        """Get file paths for a semantic thread."""
        try:
            from semantic_threads import SemanticThreadEngine
            engine = SemanticThreadEngine(
                self.logger._conn, self.logger._lock, self.logger
            )
            thread = engine.get_thread(thread_slug)
            if not thread:
                return []
            files = engine.get_thread_files(thread["thread_id"], limit=50)
            return [f["canonical_path"] for f in files
                    if f.get("canonical_path") and os.path.exists(f["canonical_path"])]
        except Exception:
            return []

    def _get_workspace_paths(self, workspace_name: str) -> List[str]:
        """Get file paths for a workspace."""
        try:
            with self.logger._lock:
                cur = self.logger._conn.cursor()
                cur.execute(
                    "SELECT id FROM workspaces WHERE name=?",
                    (workspace_name,)
                )
                row = cur.fetchone()
                if not row:
                    return []
                ws_id = row["id"] if isinstance(row, dict) else row[0]

                cur.execute(
                    "SELECT entity_id FROM workspace_entities WHERE workspace_id=? AND entity_type='file'",
                    (ws_id,)
                )
                paths = []
                for r in cur.fetchall():
                    p = r["entity_id"] if isinstance(r, dict) else r[0]
                    if p and os.path.exists(p):
                        paths.append(p)
                return paths[:50]  # Limit
        except Exception:
            return []

    def _db_store_snapshot(self, snap_id: str, meta: Dict, snap_dir: str) -> Optional[int]:
        """Store snapshot in DB."""
        meta["snapshot_dir"] = snap_dir
        try:
            with self.logger._lock:
                cur = self.logger._conn.cursor()
                cur.execute("""
                    INSERT INTO snapshots
                    (id, backend, scope_type, scope_id, label, created_at, metadata_json, status)
                    VALUES (?, ?, ?, ?, ?, ?, ?, 'active')
                """, (
                    snap_id,
                    meta.get("method", "file_copy"),
                    meta.get("scope_type", "file"),
                    meta.get("scope_id", ""),
                    meta.get("label", ""),
                    meta.get("created_at", _iso_now()),
                    json.dumps(meta),
                ))
                db_id = cur.lastrowid
                self.logger._conn.commit()
                return db_id
        except Exception:
            return None


# ── DB Table Init ──

def ensure_snapshot_tables(logger: EventLogger):
    """Create Phase K snapshot tables."""
    try:
        with logger._lock:
            cur = logger._conn.cursor()
            cur.execute("""
                CREATE TABLE IF NOT EXISTS snapshots (
                    id TEXT PRIMARY KEY,
                    backend TEXT NOT NULL DEFAULT 'file_copy',
                    scope_type TEXT NOT NULL DEFAULT 'file',
                    scope_id TEXT DEFAULT '',
                    label TEXT DEFAULT '',
                    created_at TEXT NOT NULL,
                    metadata_json TEXT DEFAULT '{}',
                    status TEXT NOT NULL DEFAULT 'active'
                )
            """)
            cur.execute("CREATE INDEX IF NOT EXISTS idx_snap_scope ON snapshots(scope_type, scope_id);")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_snap_created ON snapshots(created_at);")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_snap_status ON snapshots(status);")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_snap_label ON snapshots(label);")
            logger._conn.commit()
    except Exception:
        pass
