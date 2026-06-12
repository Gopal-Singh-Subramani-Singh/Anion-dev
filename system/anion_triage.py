#!/usr/bin/env python3
"""
Anion Phase 10: Trusted Automation & System Maintenance

Triage engine, deduplication, cleanup planner, trash system, and undo manager.
All actions are safe, reversible, and user-controlled.

D-Bus: org.anion.v1.Triage
"""

import datetime as dt
import hashlib
import json
import os
import shutil
import sys
import time
from collections import defaultdict

import gi

gi.require_version('GLib', '2.0')
from gi.repository import GLib
from pydbus import SessionBus
from pydbus.generic import signal

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from anion_ct import EventLogger

# ── ai_policy migration ──
# When multiple triage suggestions land within TRIAGE_AMBIGUITY of
# each other on priority, ask ai_policy.decide() to pick the most
# context-relevant one. The deterministic priority order remains the
# authoritative fallback for clear winners and for every failure mode.
# Set ANION_TRIAGE_AMBIGUITY=0 to disable the AI tier entirely.

try:
    from ai_policy import decide as _ai_policy_decide  # noqa: F401
except Exception:  # pragma: no cover — defensive
    _ai_policy_decide = None  # type: ignore

try:
    TRIAGE_AMBIGUITY = float(
        os.environ.get("ANION_TRIAGE_AMBIGUITY", "0.10")
    )
except Exception:
    TRIAGE_AMBIGUITY = 0.10


def _iso_now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ── File Type Detection ──

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".tiff", ".tif", ".svg", ".ico"}
DOC_EXTS = {".pdf", ".docx", ".doc", ".pptx", ".ppt", ".xlsx", ".xls", ".odt", ".rtf"}
ARCHIVE_EXTS = {".zip", ".tar", ".gz", ".bz2", ".xz", ".7z", ".rar", ".deb", ".rpm"}
CODE_EXTS = {".py", ".js", ".ts", ".java", ".c", ".cpp", ".h", ".go", ".rs", ".rb", ".sh"}
TEXT_EXTS = {".txt", ".md", ".csv", ".log", ".json", ".yaml", ".yml", ".xml", ".toml", ".ini", ".cfg"}
MEDIA_EXTS = {".mp4", ".mkv", ".mov", ".webm", ".mp3", ".wav", ".flac", ".ogg", ".avi"}
TEMP_PATTERNS = {"*.tmp", "*.bak", "*~", "*.swp", "*.swo", "*.pyc", "*.pyo", ".DS_Store", "Thumbs.db"}

EXCLUDE_DIRS = {
    ".git", ".svn", ".hg", "__pycache__", "node_modules", "venv", ".venv",
    "env", ".env", "site-packages", "dist", "build", "target", "out",
    ".local", ".cache", ".mozilla", ".config", ".idea", ".vscode",
    ".anion",  # don't scan our own data
}

# System directories that must never be modified
SYSTEM_PREFIXES = ["/etc", "/usr", "/var", "/bin", "/sbin", "/lib", "/sys", "/proc", "/dev", "/boot", "/root"]


def _classify_file(path: str) -> str:
    """Classify a file by its extension."""
    ext = os.path.splitext(path)[1].lower()
    if ext in IMAGE_EXTS:
        return "image"
    if ext in DOC_EXTS:
        return "document"
    if ext in ARCHIVE_EXTS:
        return "archive"
    if ext in CODE_EXTS:
        return "code"
    if ext in TEXT_EXTS:
        return "text"
    if ext in MEDIA_EXTS:
        return "media"
    return "other"


def _is_temp_file(path: str) -> bool:
    """Check if a file matches temporary file patterns."""
    basename = os.path.basename(path)
    if basename.startswith(".") and basename not in (".gitignore", ".gitkeep"):
        # Hidden files that are likely temp
        if basename.endswith("~") or basename.endswith(".swp") or basename.endswith(".swo"):
            return True
    for pat in TEMP_PATTERNS:
        if pat.startswith("*"):
            if basename.endswith(pat[1:]):
                return True
        elif basename == pat:
            return True
    return False


def _is_safe_path(path: str) -> bool:
    """Ensure path is not in system directories."""
    abs_path = os.path.abspath(os.path.expanduser(path))
    for prefix in SYSTEM_PREFIXES:
        if abs_path.startswith(prefix):
            return False
    return True


def _file_sha256(path: str) -> str:
    """Compute SHA-256 hash of a file."""
    h = hashlib.sha256()
    try:
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1024 * 1024), b""):
                h.update(chunk)
    except (OSError, PermissionError):
        return ""
    return h.hexdigest()


def _perceptual_hash(path: str) -> str:
    """Compute a simple average perceptual hash for images.
    Returns empty string if Pillow is not available or file is not an image.
    """
    try:
        from PIL import Image
    except ImportError:
        return ""

    try:
        img = Image.open(path).convert("L").resize((8, 8), Image.Resampling.LANCZOS)
        pixels = list(img.getdata())
        avg = sum(pixels) / len(pixels)
        bits = "".join("1" if p > avg else "0" for p in pixels)
        # Convert 64-bit string to hex
        return format(int(bits, 2), "016x")
    except Exception:
        return ""


def _hamming_distance(h1: str, h2: str) -> int:
    """Hamming distance between two hex hash strings."""
    if not h1 or not h2 or len(h1) != len(h2):
        return 64  # max distance
    try:
        val = int(h1, 16) ^ int(h2, 16)
        return bin(val).count("1")
    except ValueError:
        return 64


# ── Configuration ──

DEFAULT_CONFIG = {
    "triage_enabled": True,
    "triage_paths": [
        os.path.expanduser("~/Downloads"),
        os.path.expanduser("~/Documents"),
        os.path.expanduser("~/Desktop"),
    ],
    "triage_scan_interval": 3600,
    "cleanup_auto_level": 0,
    "cleanup_retention_days": 30,
    "old_file_threshold_days": 90,
    "temp_file_patterns": list(TEMP_PATTERNS),
}

CONFIG_PATH = os.path.expanduser("~/.anion/triage_config.json")


def load_config() -> dict:
    """Load triage configuration, falling back to defaults."""
    cfg = dict(DEFAULT_CONFIG)
    try:
        if os.path.exists(CONFIG_PATH):
            with open(CONFIG_PATH) as f:
                user_cfg = json.load(f)
            cfg.update(user_cfg)
    except Exception:
        pass
    return cfg


def save_config(cfg: dict) -> bool:
    """Save triage configuration."""
    try:
        os.makedirs(os.path.dirname(CONFIG_PATH), exist_ok=True)
        with open(CONFIG_PATH, "w") as f:
            json.dump(cfg, f, indent=2)
        return True
    except Exception:
        return False


# ── Trash Manager ──

TRASH_DIR = os.path.expanduser("~/.anion/trash")


class TrashManager:
    """Safe trash system — moves files to ~/.anion/trash/ instead of deleting."""

    def __init__(self, logger: EventLogger):
        self.logger = logger
        os.makedirs(TRASH_DIR, exist_ok=True)

    def move_to_trash(self, path: str) -> dict:
        """Move a file to trash. Returns action record."""
        abs_path = os.path.abspath(os.path.expanduser(path))
        if not os.path.exists(abs_path):
            return {"ok": False, "error": f"File not found: {abs_path}"}
        if not _is_safe_path(abs_path):
            return {"ok": False, "error": f"Cannot trash system file: {abs_path}"}

        # Create unique trash path preserving original filename
        ts_slug = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%d_%H%M%S_%f")
        basename = os.path.basename(abs_path)
        trash_name = f"{ts_slug}_{basename}"
        trash_path = os.path.join(TRASH_DIR, trash_name)

        try:
            shutil.move(abs_path, trash_path)
        except Exception as e:
            return {"ok": False, "error": f"Failed to trash: {e}"}

        now = _iso_now()
        action_id = self._record_action("trash", abs_path, trash_path, now)

        self.logger.log_event("system", "triage.file_trashed", {
            "action_id": action_id,
            "source": abs_path,
            "trash_path": trash_path,
        })

        return {
            "ok": True,
            "action_id": action_id,
            "source_path": abs_path,
            "trash_path": trash_path,
        }

    def list_trash(self, days: int = 30) -> list[dict]:
        """List files in trash within retention window."""
        cutoff = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
        try:
            with self.logger._lock:
                cur = self.logger._conn.cursor()
                cur.execute(
                    """SELECT id, source_path, dest_path, created_at, metadata
                       FROM triage_actions
                       WHERE action_type='trash' AND status='executed' AND created_at >= ?
                       ORDER BY created_at DESC""",
                    (cutoff,)
                )
                return [dict(r) for r in cur.fetchall()]
        except Exception:
            return []

    def restore_from_trash(self, action_id: int) -> dict:
        """Restore a file from trash to its original location."""
        try:
            with self.logger._lock:
                cur = self.logger._conn.cursor()
                cur.execute(
                    "SELECT * FROM triage_actions WHERE id=? AND action_type='trash' AND status='executed'",
                    (action_id,)
                )
                row = cur.fetchone()
                if not row:
                    return {"ok": False, "error": f"Action {action_id} not found or not restorable"}

                action = dict(row)
        except Exception as e:
            return {"ok": False, "error": str(e)}

        trash_path = action["dest_path"]
        original = action["source_path"]

        if not os.path.exists(trash_path):
            return {"ok": False, "error": f"Trash file missing: {trash_path}"}

        # Ensure destination directory exists
        os.makedirs(os.path.dirname(original), exist_ok=True)

        try:
            shutil.move(trash_path, original)
        except Exception as e:
            return {"ok": False, "error": f"Restore failed: {e}"}

        now = _iso_now()
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute(
                "UPDATE triage_actions SET status='undone', undone_at=? WHERE id=?",
                (now, action_id)
            )
            self.logger._conn.commit()

        self.logger.log_event("system", "triage.file_restored", {
            "action_id": action_id,
            "restored_to": original,
        })

        return {"ok": True, "action_id": action_id, "restored_to": original}

    def purge_trash(self, days: int = 30) -> dict:
        """Permanently delete files older than retention period.
        This is the ONLY true-delete operation and requires explicit call.
        """
        cutoff = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
        purged = 0
        errors = 0

        try:
            with self.logger._lock:
                cur = self.logger._conn.cursor()
                cur.execute(
                    """SELECT id, dest_path FROM triage_actions
                       WHERE action_type='trash' AND status='executed' AND created_at < ?""",
                    (cutoff,)
                )
                rows = cur.fetchall()

            for row in rows:
                trash_path = row["dest_path"]
                try:
                    if os.path.exists(trash_path):
                        if os.path.isdir(trash_path):
                            shutil.rmtree(trash_path)
                        else:
                            os.remove(trash_path)
                    with self.logger._lock:
                        cur = self.logger._conn.cursor()
                        cur.execute(
                            "UPDATE triage_actions SET status='failed', metadata=json_set(metadata, '$.purged', 1) WHERE id=?",
                            (row["id"],)
                        )
                        self.logger._conn.commit()
                    purged += 1
                except Exception:
                    errors += 1

        except Exception as e:
            return {"ok": False, "error": str(e)}

        return {"ok": True, "purged": purged, "errors": errors}

    def _record_action(self, action_type: str, source: str, dest: str, ts: str) -> int:
        """Record an action in the triage_actions table."""
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute(
                """INSERT INTO triage_actions
                   (action_type, source_path, dest_path, status, created_at, executed_at)
                   VALUES (?,?,?,'executed',?,?)""",
                (action_type, source, dest, ts, ts)
            )
            action_id = cur.lastrowid
            self.logger._conn.commit()
        return action_id


# ── Undo Manager ──

class UndoManager:
    """Tracks and reverses triage actions."""

    def __init__(self, logger: EventLogger, trash_mgr: TrashManager):
        self.logger = logger
        self.trash = trash_mgr

    def record_action(self, action_type: str, source: str, dest: str = "",
                      metadata: dict = None) -> int:
        """Record an action for future undo."""
        now = _iso_now()
        meta_json = json.dumps(metadata or {})
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute(
                """INSERT INTO triage_actions
                   (action_type, source_path, dest_path, metadata, status, created_at, executed_at)
                   VALUES (?,?,?,?,'executed',?,?)""",
                (action_type, source, dest, meta_json, now, now)
            )
            action_id = cur.lastrowid
            self.logger._conn.commit()
        return action_id

    def undo_action(self, action_id: int) -> dict:
        """Reverse an action by ID."""
        try:
            with self.logger._lock:
                cur = self.logger._conn.cursor()
                cur.execute(
                    "SELECT * FROM triage_actions WHERE id=? AND status='executed'",
                    (action_id,)
                )
                row = cur.fetchone()
                if not row:
                    return {"ok": False, "error": f"Action {action_id} not found or not undoable"}
                action = dict(row)
        except Exception as e:
            return {"ok": False, "error": str(e)}

        atype = action["action_type"]

        if atype == "trash":
            return self.trash.restore_from_trash(action_id)

        elif atype == "move":
            src = action["dest_path"]
            dst = action["source_path"]
            if not os.path.exists(src):
                return {"ok": False, "error": f"File missing: {src}"}
            try:
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                shutil.move(src, dst)
            except Exception as e:
                return {"ok": False, "error": f"Undo move failed: {e}"}

        elif atype in ("tag", "group", "link"):
            # Metadata-only operations — mark as undone (state reversal handled by caller)
            pass

        else:
            return {"ok": False, "error": f"Cannot undo action type: {atype}"}

        now = _iso_now()
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute(
                "UPDATE triage_actions SET status='undone', undone_at=? WHERE id=?",
                (now, action_id)
            )
            self.logger._conn.commit()

        self.logger.log_event("system", "triage.action_undone", {
            "action_id": action_id,
            "action_type": atype,
        })

        return {"ok": True, "action_id": action_id, "action_type": atype}

    def can_undo(self, action_id: int) -> bool:
        """Check if an action can be undone."""
        try:
            with self.logger._lock:
                cur = self.logger._conn.cursor()
                cur.execute(
                    "SELECT status, action_type FROM triage_actions WHERE id=?",
                    (action_id,)
                )
                row = cur.fetchone()
                if not row:
                    return False
                return row["status"] == "executed"
        except Exception:
            return False

    def list_actions(self, limit: int = 50, status_filter: str = "") -> list[dict]:
        """List recent triage actions."""
        limit = max(1, min(limit, 200))
        try:
            with self.logger._lock:
                cur = self.logger._conn.cursor()
                if status_filter:
                    cur.execute(
                        """SELECT * FROM triage_actions WHERE status=?
                           ORDER BY created_at DESC LIMIT ?""",
                        (status_filter, limit)
                    )
                else:
                    cur.execute(
                        "SELECT * FROM triage_actions ORDER BY created_at DESC LIMIT ?",
                        (limit,)
                    )
                return [dict(r) for r in cur.fetchall()]
        except Exception:
            return []


# ── Deduplication Engine ──

class DeduplicationEngine:
    """Exact and near-duplicate file detection."""

    def __init__(self, logger: EventLogger):
        self.logger = logger

    def get_exact_duplicate_groups(self, paths: list[str] = None) -> dict[str, list[str]]:
        """Find groups of identical files by SHA-256.
        Returns {hash: [path1, path2, ...]} for groups with >1 file.
        """
        hash_groups = defaultdict(list)

        try:
            with self.logger._lock:
                cur = self.logger._conn.cursor()
                if paths:
                    placeholders = ",".join("?" * len(paths))
                    # Match files under any of the given paths
                    conditions = " OR ".join("path LIKE ?" for _ in paths)
                    like_params = [p.rstrip("/") + "/%" for p in paths]
                    cur.execute(
                        f"SELECT path, sha256 FROM triage_file_cache WHERE {conditions}",
                        like_params
                    )
                else:
                    cur.execute("SELECT path, sha256 FROM triage_file_cache")

                for row in cur.fetchall():
                    if row["sha256"]:
                        hash_groups[row["sha256"]].append(row["path"])
        except Exception:
            pass

        # Only return groups with duplicates
        return {h: files for h, files in hash_groups.items() if len(files) > 1}

    def get_near_duplicate_groups(self, paths: list[str] = None,
                                  threshold: int = 8) -> list[list[str]]:
        """Find near-duplicate images by perceptual hash.
        threshold: max Hamming distance to consider near-duplicate (0 = identical, <=8 = very similar).
        Also checks filename+size similarity for documents.
        """
        groups = []
        seen = set()

        # Image near-duplicates by perceptual hash
        try:
            with self.logger._lock:
                cur = self.logger._conn.cursor()
                if paths:
                    conditions = " OR ".join("path LIKE ?" for _ in paths)
                    like_params = [p.rstrip("/") + "/%" for p in paths]
                    cur.execute(
                        f"""SELECT path, phash, size FROM triage_file_cache
                            WHERE file_type='image' AND phash != '' AND ({conditions})""",
                        like_params
                    )
                else:
                    cur.execute(
                        "SELECT path, phash, size FROM triage_file_cache WHERE file_type='image' AND phash != ''"
                    )
                image_rows = [dict(r) for r in cur.fetchall()]
        except Exception:
            image_rows = []

        # O(n^2) but fine for <1000 images in typical user directories
        for i, a in enumerate(image_rows):
            if a["path"] in seen:
                continue
            group = [a["path"]]
            for b in image_rows[i + 1:]:
                if b["path"] in seen:
                    continue
                dist = _hamming_distance(a["phash"], b["phash"])
                if dist <= threshold:
                    group.append(b["path"])
                    seen.add(b["path"])
            if len(group) > 1:
                groups.append(group)
                seen.add(a["path"])

        # Document near-duplicates by filename + size similarity
        try:
            with self.logger._lock:
                cur = self.logger._conn.cursor()
                if paths:
                    conditions = " OR ".join("path LIKE ?" for _ in paths)
                    like_params = [p.rstrip("/") + "/%" for p in paths]
                    cur.execute(
                        f"""SELECT path, size FROM triage_file_cache
                            WHERE file_type='document' AND ({conditions})""",
                        like_params
                    )
                else:
                    cur.execute(
                        "SELECT path, size FROM triage_file_cache WHERE file_type='document'"
                    )
                doc_rows = [dict(r) for r in cur.fetchall()]
        except Exception:
            doc_rows = []

        for i, a in enumerate(doc_rows):
            if a["path"] in seen:
                continue
            group = [a["path"]]
            a_name = os.path.splitext(os.path.basename(a["path"]))[0].lower()
            for b in doc_rows[i + 1:]:
                if b["path"] in seen:
                    continue
                b_name = os.path.splitext(os.path.basename(b["path"]))[0].lower()
                # Similar name and size within 10%
                name_sim = (a_name in b_name or b_name in a_name or
                            a_name.replace(" ", "") == b_name.replace(" ", ""))
                size_sim = abs(a["size"] - b["size"]) < max(a["size"], b["size"]) * 0.1
                if name_sim and size_sim:
                    group.append(b["path"])
                    seen.add(b["path"])
            if len(group) > 1:
                groups.append(group)
                seen.add(a["path"])

        return groups

    def preview_dedup(self, file_group: list[str], strategy: str = "keep_newest") -> dict:
        """Preview what would happen if we resolve a duplicate group."""
        if not file_group or len(file_group) < 2:
            return {"ok": False, "error": "Need at least 2 files to deduplicate"}

        # Gather file info
        files_info = []
        for fp in file_group:
            try:
                stat = os.stat(fp)
                files_info.append({
                    "path": fp,
                    "size": stat.st_size,
                    "mtime": stat.st_mtime,
                    "exists": True,
                })
            except OSError:
                files_info.append({"path": fp, "size": 0, "mtime": 0, "exists": False})

        # Determine which to keep
        if strategy == "keep_newest":
            files_info.sort(key=lambda f: f["mtime"], reverse=True)
        elif strategy == "keep_largest":
            files_info.sort(key=lambda f: f["size"], reverse=True)
        else:
            # Manual — keep first
            pass

        keep = files_info[0]
        trash = files_info[1:]

        space_saved = sum(f["size"] for f in trash if f["exists"])

        return {
            "ok": True,
            "strategy": strategy,
            "keep": keep,
            "trash": trash,
            "space_saved": space_saved,
            "total_files": len(file_group),
        }


# ── Triage Engine ──

class TriageEngine:
    """Core scanning and analysis logic with incremental hash caching."""

    def __init__(self, logger: EventLogger, bus=None):
        self.logger = logger
        self.bus = bus
        self.config = load_config()

    def scan_path(self, path: str) -> dict:
        """Incrementally scan a directory, updating the file cache.
        Returns scan summary.
        """
        abs_path = os.path.abspath(os.path.expanduser(path))
        if not os.path.isdir(abs_path):
            return {"ok": False, "error": f"Not a directory: {abs_path}"}

        now = _iso_now()
        scan_id = self._create_scan_record(abs_path, now)

        files_scanned = 0
        files_cached = 0
        errors = 0

        try:
            for root, dirs, files in os.walk(abs_path):
                # Skip excluded directories
                dirs[:] = [d for d in dirs if d not in EXCLUDE_DIRS]

                for fname in files:
                    fpath = os.path.join(root, fname)
                    try:
                        stat = os.stat(fpath)
                    except OSError:
                        errors += 1
                        continue

                    files_scanned += 1

                    # Check cache — skip if unchanged
                    cached = self._get_cached(fpath)
                    if cached and abs(cached["mtime"] - stat.st_mtime) < 0.001:
                        continue

                    # Compute hashes
                    sha = _file_sha256(fpath)
                    if not sha:
                        errors += 1
                        continue

                    file_type = _classify_file(fpath)
                    phash = ""
                    if file_type == "image":
                        phash = _perceptual_hash(fpath)

                    # Get access time
                    try:
                        atime = os.path.getatime(fpath)
                    except OSError:
                        atime = 0.0

                    # Upsert cache
                    self._upsert_cache(fpath, sha, phash, stat.st_size,
                                       stat.st_mtime, atime, file_type, now)
                    files_cached += 1

            # Finalize scan
            self._finalize_scan(scan_id, files_scanned, now)

        except Exception as e:
            self._fail_scan(scan_id, str(e))
            return {"ok": False, "error": str(e), "scan_id": scan_id}

        self.logger.log_event("system", "triage.scan_completed", {
            "scan_id": scan_id,
            "path": abs_path,
            "files_scanned": files_scanned,
            "files_cached": files_cached,
            "errors": errors,
        })

        return {
            "ok": True,
            "scan_id": scan_id,
            "path": abs_path,
            "files_scanned": files_scanned,
            "files_cached": files_cached,
            "errors": errors,
        }

    def find_old_files(self, paths: list[str], days: int = None) -> list[dict]:
        """Find files not accessed in N days."""
        if days is None:
            days = self.config.get("old_file_threshold_days", 90)
        cutoff_ts = time.time() - (days * 86400)

        results = []
        try:
            with self.logger._lock:
                cur = self.logger._conn.cursor()
                conditions = " OR ".join("path LIKE ?" for _ in paths)
                like_params = [os.path.abspath(os.path.expanduser(p)).rstrip("/") + "/%" for p in paths]
                cur.execute(
                    f"""SELECT path, size, atime, mtime, file_type
                        FROM triage_file_cache
                        WHERE atime > 0 AND atime < ? AND ({conditions})
                        ORDER BY atime ASC LIMIT 200""",
                    [cutoff_ts] + like_params
                )
                for row in cur.fetchall():
                    last_access = dt.datetime.fromtimestamp(row["atime"], tz=dt.timezone.utc)
                    results.append({
                        "path": row["path"],
                        "size": row["size"],
                        "file_type": row["file_type"],
                        "last_access": last_access.strftime("%Y-%m-%dT%H:%M:%SZ"),
                        "days_unused": int((time.time() - row["atime"]) / 86400),
                    })
        except Exception:
            pass
        return results

    def find_temp_files(self, paths: list[str]) -> list[dict]:
        """Find temporary files in the scanned paths."""
        results = []
        try:
            with self.logger._lock:
                cur = self.logger._conn.cursor()
                conditions = " OR ".join("path LIKE ?" for _ in paths)
                like_params = [os.path.abspath(os.path.expanduser(p)).rstrip("/") + "/%" for p in paths]
                cur.execute(
                    f"SELECT path, size, mtime, file_type FROM triage_file_cache WHERE {conditions}",
                    like_params
                )
                for row in cur.fetchall():
                    if _is_temp_file(row["path"]):
                        results.append(dict(row))
        except Exception:
            pass
        return results

    def find_unorganized(self, path: str) -> list[dict]:
        """Find files sitting directly in a root directory (not in subdirectories)."""
        abs_path = os.path.abspath(os.path.expanduser(path))
        results = []
        try:
            with self.logger._lock:
                cur = self.logger._conn.cursor()
                # Files directly in the root, not in any subdirectory
                cur.execute(
                    """SELECT path, size, file_type, mtime FROM triage_file_cache
                       WHERE path LIKE ? AND path NOT LIKE ?""",
                    (abs_path + "/%", abs_path + "/%/%")
                )
                results = [dict(r) for r in cur.fetchall()]
        except Exception:
            pass
        return results

    def generate_suggestions(self, paths: list[str] = None) -> list[dict]:
        """Generate all triage suggestions for given paths.

        Each suggestion carries a ``priority`` field (0.0–1.0) computed
        from impact (waste, count, age). Callers wanting just the most
        relevant suggestion should call ``prioritize_suggestions(...)``
        on the result, which uses ai_policy to pick the best when
        multiple candidates have similar priority.

        The full list is returned unchanged so that callers like
        Smart Hub which display every applicable suggestion keep
        working without modification.
        """
        if not paths:
            paths = self.config.get("triage_paths", [])
        paths = [os.path.abspath(os.path.expanduser(p)) for p in paths]

        suggestions = []

        # Exact duplicates — high priority because waste is concrete.
        dedup = DeduplicationEngine(self.logger)
        exact_dupes = dedup.get_exact_duplicate_groups(paths)
        if exact_dupes:
            total_files = sum(len(f) for f in exact_dupes.values())
            total_waste = 0
            for h, files in exact_dupes.items():
                try:
                    size = os.path.getsize(files[0])
                    total_waste += size * (len(files) - 1)
                except OSError:
                    pass
            # Priority scales with waste: ≥500 MB → 0.95, ≥100 MB → 0.85, else 0.75
            mb_waste = total_waste // (1024 * 1024)
            if mb_waste >= 500:
                pri = 0.95
            elif mb_waste >= 100:
                pri = 0.85
            else:
                pri = 0.75
            suggestions.append({
                "type": "duplicate_cleanup",
                "priority": pri,
                "message": f"Found {len(exact_dupes)} groups of duplicate files ({total_files} files total, ~{mb_waste}MB wasted)",
                "data": {"groups": len(exact_dupes), "files": total_files, "waste_bytes": total_waste},
            })

        # Near duplicates — moderate priority (consolidation, not deletion).
        near_dupes = dedup.get_near_duplicate_groups(paths)
        if near_dupes:
            suggestions.append({
                "type": "organize_files",
                "priority": 0.65,
                "message": f"Found {len(near_dupes)} groups of similar files that could be consolidated",
                "data": {"groups": len(near_dupes)},
            })

        # Old files — priority by total size and threshold.
        old = self.find_old_files(paths)
        if old:
            total_size = sum(f["size"] for f in old)
            mb = total_size // (1024 * 1024)
            pri = 0.85 if mb >= 500 else (0.70 if mb >= 100 else 0.55)
            suggestions.append({
                "type": "old_file_cleanup",
                "priority": pri,
                "message": f"{len(old)} files haven't been accessed in {self.config.get('old_file_threshold_days', 90)}+ days (~{mb}MB)",
                "data": {"count": len(old), "size_bytes": total_size},
            })

        # Temp files — high priority because they're safe to remove.
        temp = self.find_temp_files(paths)
        if temp:
            total_size = sum(f["size"] for f in temp)
            mb = total_size // (1024 * 1024)
            pri = 0.90 if mb >= 100 else (0.80 if mb >= 10 else 0.65)
            suggestions.append({
                "type": "old_file_cleanup",
                "priority": pri,
                "message": f"{len(temp)} temporary files found (~{mb}MB)",
                "data": {"count": len(temp), "size_bytes": total_size, "temp": True},
            })

        # Unorganized files — moderate priority, scales with count.
        for p in paths:
            unorg = self.find_unorganized(p)
            if len(unorg) > 10:  # Only suggest if significant
                dir_name = os.path.basename(p)
                # Priority: 50+ → 0.70, else 0.55
                pri = 0.70 if len(unorg) >= 50 else 0.55
                suggestions.append({
                    "type": "organize_files",
                    "priority": pri,
                    "message": f"{dir_name} contains {len(unorg)} loose files — consider organizing",
                    "data": {"path": p, "count": len(unorg)},
                })

        # Emit events
        for s in suggestions:
            self.logger.log_event("system", "triage.suggestion_generated", {
                "type": s["type"],
                "priority": s.get("priority", 0.0),
                "message": s["message"][:200],
            })

        return suggestions

    # ── ai_policy-aware selection ────────────────────────────────────

    def prioritize_suggestions(
        self,
        suggestions: list[dict],
        context: dict | None = None,
    ) -> dict | None:
        """Pick the single most relevant suggestion to surface.

        Pipeline:
          1. Empty list → None.
          2. Single suggestion → return as-is, source="rule".
          3. Highest-priority dominates by > TRIAGE_AMBIGUITY → rule
             pick, source="rule:dominant".
          4. Two+ within TRIAGE_AMBIGUITY → ai_policy.decide() picks
             from the contested set, with rule pick as the fallback
             for every failure mode.

        The returned dict carries a ``decision_source`` key:
        "rule" | "rule:dominant" | "policy:llm" | "policy:cache" | "policy:fallback".

        Never raises. Returns the rule pick on any failure.
        """
        if not suggestions:
            return None
        if len(suggestions) == 1:
            picked = dict(suggestions[0])
            picked["decision_source"] = "rule"
            return picked

        ordered = sorted(
            suggestions, key=lambda s: s.get("priority", 0.0), reverse=True
        )
        rule_pick = dict(ordered[0])

        if TRIAGE_AMBIGUITY <= 0 or _ai_policy_decide is None:
            rule_pick["decision_source"] = "rule:dominant"
            return rule_pick

        top_p = rule_pick.get("priority", 0.0)
        contested = [
            s for s in ordered
            if (top_p - s.get("priority", 0.0)) <= TRIAGE_AMBIGUITY
        ]

        if len(contested) <= 1:
            rule_pick["decision_source"] = "rule:dominant"
            return rule_pick

        # Use suggestion type + a short discriminator (msg index) so two
        # suggestions of the same type don't collide as one option.
        labels: list[str] = []
        label_to_idx: dict[str, int] = {}
        for i, s in enumerate(contested):
            base = s.get("type", "unknown")
            label = base if base not in label_to_idx else f"{base}#{i}"
            label_to_idx[label] = i
            labels.append(label)

        ws = (context or {}).get("workspace") or ""
        active = (context or {}).get("active_window_title", "") or ""
        cache_key = (
            "triage:"
            + "|".join(sorted(labels))
            + f"|ws={ws}|af={active[:40]}"
        )

        hints = {
            label: (contested[label_to_idx[label]].get("message", "")[:160])
            for label in labels
        }

        situation = self._format_triage_situation(contested, context)
        rule_label = labels[0]

        try:
            d = _ai_policy_decide(
                situation=situation,
                options=labels,
                fallback=lambda: (
                    rule_label,
                    f"rule fallback (max priority={rule_pick.get('priority', 0.0):.2f})",
                ),
                hints=hints,
                cache_key=cache_key,
                ttl=60.0,
                timeout=2.5,
            )
        except Exception:
            rule_pick["decision_source"] = "policy:fallback"
            return rule_pick

        idx = label_to_idx.get(d.chosen)
        if idx is None:
            rule_pick["decision_source"] = "policy:fallback"
            return rule_pick

        picked = dict(contested[idx])
        picked["decision_source"] = f"policy:{d.source}"
        return picked

    @staticmethod
    def _format_triage_situation(
        contested: list[dict],
        context: dict | None,
    ) -> str:
        """Build a small situation string for ai_policy."""
        ctx = context or {}
        bits: list[str] = []
        ws = ctx.get("workspace") or ctx.get("workspace_name", "")
        if ws:
            bits.append(f"workspace={ws}")
        disk_pct = ctx.get("disk_percent")
        if disk_pct is not None:
            bits.append(f"disk={int(disk_pct)}%")
        af = ctx.get("active_window_title")
        if af:
            bits.append(f"active={af[:40]}")

        ctx_line = ", ".join(bits) if bits else "(no context)"

        items_line = "; ".join(
            f"{s.get('type', 'unknown')} (priority={s.get('priority', 0.0):.2f}): "
            f"{s.get('message', '')[:80]}"
            for s in contested
        )

        return (
            "Pick the cleanup suggestion most useful to the user right now. "
            "Context: " + ctx_line + ". Candidates: " + items_line
        )

    def get_scan_status(self, scan_id: int) -> dict:
        """Get status of a scan."""
        try:
            with self.logger._lock:
                cur = self.logger._conn.cursor()
                cur.execute("SELECT * FROM triage_scans WHERE id=?", (scan_id,))
                row = cur.fetchone()
                return dict(row) if row else {"error": "Scan not found"}
        except Exception as e:
            return {"error": str(e)}

    # ── Cache Operations ──

    def _get_cached(self, path: str) -> dict | None:
        """Get cached file info."""
        try:
            with self.logger._lock:
                cur = self.logger._conn.cursor()
                cur.execute("SELECT * FROM triage_file_cache WHERE path=?", (path,))
                row = cur.fetchone()
                return dict(row) if row else None
        except Exception:
            return None

    def _upsert_cache(self, path: str, sha256: str, phash: str, size: int,
                      mtime: float, atime: float, file_type: str, scanned_at: str):
        """Insert or update file cache entry."""
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute(
                """INSERT INTO triage_file_cache
                   (path, sha256, phash, size, mtime, atime, file_type, scanned_at)
                   VALUES (?,?,?,?,?,?,?,?)
                   ON CONFLICT(path) DO UPDATE SET
                     sha256=excluded.sha256, phash=excluded.phash,
                     size=excluded.size, mtime=excluded.mtime,
                     atime=excluded.atime, file_type=excluded.file_type,
                     scanned_at=excluded.scanned_at""",
                (path, sha256, phash, size, mtime, atime, file_type, scanned_at)
            )
            self.logger._conn.commit()

    def _create_scan_record(self, path: str, ts: str) -> int:
        """Create a new scan record."""
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute(
                "INSERT INTO triage_scans (path, started_at) VALUES (?,?)",
                (path, ts)
            )
            scan_id = cur.lastrowid
            self.logger._conn.commit()
        return scan_id

    def _finalize_scan(self, scan_id: int, files_scanned: int, ts: str):
        """Mark scan as completed."""
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute(
                """UPDATE triage_scans
                   SET status='completed', completed_at=?, files_scanned=?
                   WHERE id=?""",
                (ts, files_scanned, scan_id)
            )
            self.logger._conn.commit()

    def _fail_scan(self, scan_id: int, error: str):
        """Mark scan as failed."""
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute(
                """UPDATE triage_scans
                   SET status='failed', completed_at=?, metadata=?
                   WHERE id=?""",
                (_iso_now(), json.dumps({"error": error}), scan_id)
            )
            self.logger._conn.commit()


# ── Cleanup Planner ──

class CleanupPlanner:
    """Generates structured cleanup plans compatible with the intent engine."""

    def __init__(self, logger: EventLogger, triage: TriageEngine,
                 dedup: DeduplicationEngine, trash: TrashManager):
        self.logger = logger
        self.triage = triage
        self.dedup = dedup
        self.trash = trash

    def create_cleanup_plan(self, criteria: dict) -> dict:
        """Create a cleanup plan based on criteria.

        criteria can include:
          - paths: list of directories
          - include_duplicates: bool
          - include_old_files: bool
          - include_temp_files: bool
          - old_file_days: int
        """
        paths = criteria.get("paths") or self.triage.config.get("triage_paths", [])
        paths = [os.path.abspath(os.path.expanduser(p)) for p in paths]

        steps = []

        # Step 1: Snapshot suggestion
        steps.append({
            "tool": "snapshot.create",
            "args": {"path": paths[0] if paths else "."},
            "description": "Create safety snapshot before cleanup",
            "risk": "SAFE",
        })

        # Step 2: Duplicate cleanup
        if criteria.get("include_duplicates", True):
            dupes = self.dedup.get_exact_duplicate_groups(paths)
            for h, files in list(dupes.items())[:10]:  # Limit to 10 groups per plan
                # Keep newest, trash the rest
                files_sorted = sorted(files, key=lambda f: os.path.getmtime(f) if os.path.exists(f) else 0, reverse=True)
                for f in files_sorted[1:]:
                    steps.append({
                        "tool": "triage.move_to_trash",
                        "args": {"path": f},
                        "description": f"Trash duplicate: {os.path.basename(f)}",
                        "risk": "MODERATE",
                    })

        # Step 3: Temp file cleanup
        if criteria.get("include_temp_files", True):
            temp = self.triage.find_temp_files(paths)
            for f in temp[:20]:  # Limit
                steps.append({
                    "tool": "triage.move_to_trash",
                    "args": {"path": f["path"]},
                    "description": f"Trash temp file: {os.path.basename(f['path'])}",
                    "risk": "SAFE",
                })

        # Step 4: Old file cleanup
        if criteria.get("include_old_files", False):
            days = criteria.get("old_file_days", 90)
            old = self.triage.find_old_files(paths, days=days)
            for f in old[:20]:  # Limit
                steps.append({
                    "tool": "triage.move_to_trash",
                    "args": {"path": f["path"]},
                    "description": f"Trash old file ({f['days_unused']} days unused): {os.path.basename(f['path'])}",
                    "risk": "MODERATE",
                })

        plan = {
            "intent": "cleanup_filesystem",
            "intent_class": "filesystem",
            "steps": steps,
            "summary": f"Cleanup plan: {len(steps)} actions across {len(paths)} directories",
        }

        self.logger.log_event("system", "cleanup.plan_created", {
            "steps": len(steps),
            "paths": paths,
        })

        return plan


# ── D-Bus Service ──

class AnionTriageService:
    """
    <node>
      <interface name='org.anion.v1.Triage'>
        <method name='StartScan'>
          <arg type='s' name='paths_json' direction='in'/>
          <arg type='s' name='result' direction='out'/>
        </method>
        <method name='GetScanStatus'>
          <arg type='i' name='scan_id' direction='in'/>
          <arg type='s' name='result' direction='out'/>
        </method>
        <method name='GetDuplicates'>
          <arg type='s' name='paths_json' direction='in'/>
          <arg type='s' name='result' direction='out'/>
        </method>
        <method name='GetNearDuplicates'>
          <arg type='s' name='paths_json' direction='in'/>
          <arg type='s' name='result' direction='out'/>
        </method>
        <method name='PreviewDedup'>
          <arg type='s' name='group_json' direction='in'/>
          <arg type='s' name='strategy' direction='in'/>
          <arg type='s' name='result' direction='out'/>
        </method>
        <method name='ResolveDuplicates'>
          <arg type='s' name='group_json' direction='in'/>
          <arg type='s' name='strategy' direction='in'/>
          <arg type='s' name='result' direction='out'/>
        </method>
        <method name='GetCleanupSuggestions'>
          <arg type='s' name='paths_json' direction='in'/>
          <arg type='s' name='result' direction='out'/>
        </method>
        <method name='CreateCleanupPlan'>
          <arg type='s' name='criteria_json' direction='in'/>
          <arg type='s' name='result' direction='out'/>
        </method>
        <method name='ListTrash'>
          <arg type='i' name='days' direction='in'/>
          <arg type='s' name='result' direction='out'/>
        </method>
        <method name='RestoreFromTrash'>
          <arg type='i' name='action_id' direction='in'/>
          <arg type='s' name='result' direction='out'/>
        </method>
        <method name='UndoAction'>
          <arg type='i' name='action_id' direction='in'/>
          <arg type='s' name='result' direction='out'/>
        </method>
        <method name='ListActions'>
          <arg type='i' name='limit' direction='in'/>
          <arg type='s' name='status_filter' direction='in'/>
          <arg type='s' name='result' direction='out'/>
        </method>
        <method name='GetConfig'>
          <arg type='s' name='result' direction='out'/>
        </method>
        <method name='SetConfig'>
          <arg type='s' name='config_json' direction='in'/>
          <arg type='b' name='result' direction='out'/>
        </method>
        <signal name='ScanCompleted'>
          <arg type='i' name='scan_id'/>
        </signal>
        <signal name='SuggestionGenerated'>
          <arg type='s' name='suggestion_json'/>
        </signal>
      </interface>
    </node>
    """
    ScanCompleted = signal()
    SuggestionGenerated = signal()

    def __init__(self, triage: TriageEngine, dedup: DeduplicationEngine,
                 planner: CleanupPlanner, trash: TrashManager, undo: UndoManager):
        self.triage = triage
        self.dedup = dedup
        self.planner = planner
        self.trash = trash
        self.undo = undo
        self._scan_thread = None

    def StartScan(self, paths_json: str) -> str:
        """Start a triage scan in the background."""
        try:
            paths = json.loads(paths_json) if paths_json else []
        except (json.JSONDecodeError, TypeError):
            paths = []

        if not paths:
            paths = self.triage.config.get("triage_paths", [])

        results = []
        for p in paths:
            result = self.triage.scan_path(p)
            results.append(result)
            if result.get("ok") and result.get("scan_id"):
                GLib.idle_add(self.ScanCompleted, result["scan_id"])

        return json.dumps(results)

    def GetScanStatus(self, scan_id: int) -> str:
        return json.dumps(self.triage.get_scan_status(scan_id))

    def GetDuplicates(self, paths_json: str) -> str:
        try:
            paths = json.loads(paths_json) if paths_json else []
        except (json.JSONDecodeError, TypeError):
            paths = []
        return json.dumps(self.dedup.get_exact_duplicate_groups(paths or None))

    def GetNearDuplicates(self, paths_json: str) -> str:
        try:
            paths = json.loads(paths_json) if paths_json else []
        except (json.JSONDecodeError, TypeError):
            paths = []
        return json.dumps(self.dedup.get_near_duplicate_groups(paths or None))

    def PreviewDedup(self, group_json: str, strategy: str) -> str:
        try:
            group = json.loads(group_json) if group_json else []
        except (json.JSONDecodeError, TypeError):
            group = []
        return json.dumps(self.dedup.preview_dedup(group, strategy or "keep_newest"))

    def ResolveDuplicates(self, group_json: str, strategy: str) -> str:
        """Resolve a duplicate group by trashing all but the kept file."""
        try:
            group = json.loads(group_json) if group_json else []
        except (json.JSONDecodeError, TypeError):
            return json.dumps({"ok": False, "error": "Invalid group JSON"})

        preview = self.dedup.preview_dedup(group, strategy or "keep_newest")
        if not preview.get("ok"):
            return json.dumps(preview)

        results = []
        for f in preview["trash"]:
            if f.get("exists"):
                result = self.trash.move_to_trash(f["path"])
                results.append(result)

        return json.dumps({
            "ok": True,
            "kept": preview["keep"]["path"],
            "trashed": len(results),
            "results": results,
        })

    def GetCleanupSuggestions(self, paths_json: str) -> str:
        try:
            paths = json.loads(paths_json) if paths_json else []
        except (json.JSONDecodeError, TypeError):
            paths = []
        suggestions = self.triage.generate_suggestions(paths or None)
        for s in suggestions:
            GLib.idle_add(self.SuggestionGenerated, json.dumps(s))
        return json.dumps(suggestions)

    def CreateCleanupPlan(self, criteria_json: str) -> str:
        try:
            criteria = json.loads(criteria_json) if criteria_json else {}
        except (json.JSONDecodeError, TypeError):
            criteria = {}
        return json.dumps(self.planner.create_cleanup_plan(criteria))

    def ListTrash(self, days: int) -> str:
        return json.dumps(self.trash.list_trash(max(1, days)))

    def RestoreFromTrash(self, action_id: int) -> str:
        return json.dumps(self.trash.restore_from_trash(action_id))

    def UndoAction(self, action_id: int) -> str:
        return json.dumps(self.undo.undo_action(action_id))

    def ListActions(self, limit: int, status_filter: str) -> str:
        return json.dumps(self.undo.list_actions(limit, status_filter))

    def GetConfig(self) -> str:
        return json.dumps(self.triage.config)

    def SetConfig(self, config_json: str) -> bool:
        try:
            new_cfg = json.loads(config_json)
            self.triage.config.update(new_cfg)
            return save_config(self.triage.config)
        except Exception:
            return False


# ── Periodic Background Scanner ──

def _periodic_scan(triage: TriageEngine, service: AnionTriageService) -> bool:
    """GLib timer callback for periodic scanning."""
    if not triage.config.get("triage_enabled", True):
        return True
    try:
        paths = triage.config.get("triage_paths", [])
        for p in paths:
            expanded = os.path.expanduser(p)
            if os.path.isdir(expanded):
                result = triage.scan_path(expanded)
                if result.get("ok") and result.get("scan_id"):
                    GLib.idle_add(service.ScanCompleted, result["scan_id"])
    except Exception as e:
        print(f"[anion-triage] Periodic scan error: {e}")
    return True


def main():
    print("[anion-triage] Starting Phase 10: Triage & Maintenance...")
    sys_path = os.path.dirname(os.path.abspath(__file__))
    if sys_path not in sys.path:
        sys.path.insert(0, sys_path)

    bus = SessionBus()
    logger = EventLogger()
    trash = TrashManager(logger)
    undo = UndoManager(logger, trash)
    triage = TriageEngine(logger, bus)
    dedup = DeduplicationEngine(logger)
    planner = CleanupPlanner(logger, triage, dedup, trash)
    service = AnionTriageService(triage, dedup, planner, trash, undo)

    bus.publish("org.anion.v1.Triage", service)
    logger.log_event("system", "triage.started", {"version": "10"})
    print("[anion-triage] D-Bus service org.anion.v1.Triage started.")

    # Periodic scan timer (default: every hour)
    interval_ms = triage.config.get("triage_scan_interval", 3600) * 1000
    GLib.timeout_add(interval_ms, _periodic_scan, triage, service)

    loop = GLib.MainLoop()
    try:
        loop.run()
    except KeyboardInterrupt:
        print("[anion-triage] Stopping...")


if __name__ == "__main__":
    main()
