#!/usr/bin/env python3
"""
semantic_threads.py — Phase S: Semantic Thread Engine

Semantic Threads are the main abstraction for "what the user is working on."
A thread is a dynamic cluster of files, edits, intent history, and semantic
meaning representing one line of work.

Built from weighted combination of:
  - semantic similarity between files/chunks
  - temporal proximity of edits
  - repeated co-access / co-edit behavior
  - shared workspace association
  - shared error or debugging context

Threads are:
  - coherent, somewhat persistent, understandable by humans
  - stable enough to trust (no excessive churn)
  - incrementally updated (no full global reclustering per change)
"""

import hashlib
import json
import math
import os
import re
import sqlite3
import threading
import time
from collections import Counter, defaultdict
from typing import Any, Dict, List, Optional, Tuple


# ═══════════════════════════════════════════════════════════════════════════
# Constants
# ═══════════════════════════════════════════════════════════════════════════

MAX_THREADS = 50
MAX_FILES_PER_THREAD = 100
MIN_CLUSTER_SIZE = 2
THREAD_CONFIDENCE_THRESHOLD = 0.3
THREAD_MERGE_SIMILARITY = 0.7
THREAD_RENAME_COOLDOWN_SEC = 3600  # 1 hour
THREAD_RECOMPUTE_INTERVAL_SEC = 120  # 2 min
MAX_THREAD_AGE_DAYS = 30

# Clustering weights
W_SEMANTIC_SIM = 0.35
W_CO_EDIT = 0.25
W_SAME_SESSION = 0.15
W_SAME_WORKSPACE = 0.15
W_REPEATED_ACCESS = 0.10


# ═══════════════════════════════════════════════════════════════════════════
# Schema Bootstrap
# ═══════════════════════════════════════════════════════════════════════════

THREAD_SCHEMA = """
CREATE TABLE IF NOT EXISTS semantic_threads (
    thread_id TEXT PRIMARY KEY,
    thread_name TEXT NOT NULL,
    slug TEXT NOT NULL,
    summary TEXT DEFAULT '',
    confidence REAL DEFAULT 0.5,
    dominant_workspace TEXT DEFAULT '',
    last_active REAL DEFAULT 0,
    created_at REAL DEFAULT 0,
    updated_at REAL DEFAULT 0,
    status TEXT DEFAULT 'active'
);

CREATE TABLE IF NOT EXISTS thread_file_edges (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    thread_id TEXT NOT NULL,
    file_id TEXT NOT NULL,
    canonical_path TEXT NOT NULL,
    membership_strength REAL DEFAULT 0.5,
    role TEXT DEFAULT 'supporting',
    added_at REAL DEFAULT 0,
    last_seen REAL DEFAULT 0,
    UNIQUE(thread_id, file_id)
);

CREATE TABLE IF NOT EXISTS thread_activity (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    thread_id TEXT NOT NULL,
    file_id TEXT NOT NULL,
    event_type TEXT DEFAULT 'edit',
    ts REAL DEFAULT 0,
    session_id TEXT DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_thread_edges_thread ON thread_file_edges(thread_id);
CREATE INDEX IF NOT EXISTS idx_thread_edges_file ON thread_file_edges(file_id);
CREATE INDEX IF NOT EXISTS idx_thread_activity_thread ON thread_activity(thread_id);
CREATE INDEX IF NOT EXISTS idx_thread_activity_ts ON thread_activity(ts);
"""


def _slugify(name: str) -> str:
    """Convert thread name to URL-safe slug."""
    s = name.lower().strip()
    s = re.sub(r'[^a-z0-9\s-]', '', s)
    s = re.sub(r'[\s]+', '-', s)
    s = re.sub(r'-+', '-', s)
    return s[:64] or "unnamed-thread"


def _generate_thread_id(files: list) -> str:
    """Deterministic thread ID from sorted file set."""
    key = "|".join(sorted(files))
    return hashlib.sha256(key.encode()).hexdigest()[:16]


# ═══════════════════════════════════════════════════════════════════════════
# Thread Engine
# ═══════════════════════════════════════════════════════════════════════════

class SemanticThreadEngine:
    """High-quality task-thread clustering system over files and activity.

    Usage:
        engine = SemanticThreadEngine(conn, lock, event_logger)
        engine.update_threads_for_file(file_id, path, context)
        threads = engine.list_threads(limit=10)
        active = engine.get_active_thread(context)
        files = engine.get_thread_files(thread_id)
    """

    def __init__(self, conn: sqlite3.Connection, lock: threading.RLock,
                 event_logger=None):
        self._conn = conn
        self._lock = lock
        self._logger = event_logger
        self._last_recompute = 0.0
        self._thread_cache: Dict[str, Dict] = {}
        self._cache_ts = 0.0
        self._cache_ttl = 30.0

        # Bootstrap schema
        self._ensure_schema()

    def _ensure_schema(self):
        """Create thread tables if they don't exist."""
        with self._lock:
            cur = self._conn.cursor()
            cur.executescript(THREAD_SCHEMA)
            self._conn.commit()

    # ── Core API ──────────────────────────────────────────────────────────

    def update_threads_for_file(
        self,
        file_id: str,
        canonical_path: str,
        context: Dict[str, Any] = None,
    ) -> Optional[str]:
        """Incrementally update thread membership when a file changes.

        Returns the thread_id the file was assigned to, or None.
        """
        context = context or {}
        now = time.time()

        # Find existing thread membership
        existing_thread = self._get_file_thread(file_id)

        # Get co-edited files from recent activity
        co_files = self._get_recent_co_files(file_id, window_sec=3600)

        if existing_thread:
            # Strengthen membership
            self._strengthen_membership(existing_thread, file_id, canonical_path, now)
            self._record_activity(existing_thread, file_id, "edit", now)
            self._record_cross_device_activity(existing_thread, canonical_path, context)
            return existing_thread

        # Try to find a matching thread via co-files
        best_thread = self._find_best_thread_for_file(file_id, co_files, context)

        if best_thread:
            self._add_file_to_thread(best_thread, file_id, canonical_path, now)
            self._record_activity(best_thread, file_id, "edit", now)
            self._record_cross_device_activity(best_thread, canonical_path, context)
            return best_thread

        # If enough co-files, create a new thread
        if len(co_files) >= MIN_CLUSTER_SIZE:
            thread_id = self._create_thread_from_files(
                [file_id] + list(co_files.keys()),
                {file_id: canonical_path, **{fid: co_files[fid].get("path", "") for fid in co_files}},
                context,
                now,
            )
            self._record_cross_device_activity(thread_id, canonical_path, context)
            return thread_id

        return None

    def _record_cross_device_activity(self, thread_id: str, file_path: str, context: Dict[str, Any]):
        """Auto-record thread activity into the CrossDeviceEngine."""
        try:
            from assistant.cross_device import record_thread_activity
            # build cross-device payload
            cd_context = {
                "files": [file_path],
                "confidence": 0.8,  # explicit file edit gives high confidence
                "workspace": context.get("workspace", ""),
                "actions": ["edit"]
            }
            record_thread_activity(thread_id, cd_context, self._conn)
        except Exception:
            pass

    def recompute_active_threads(self) -> int:
        """Periodic background consolidation of threads.

        - Merge near-identical threads
        - Decay stale memberships
        - Archive old threads
        - Update confidence scores

        Returns count of threads modified.
        """
        now = time.time()
        if now - self._last_recompute < THREAD_RECOMPUTE_INTERVAL_SEC:
            return 0

        self._last_recompute = now
        modified = 0

        # 1. Decay stale memberships
        modified += self._decay_stale_memberships(now)

        # 2. Archive old threads
        modified += self._archive_old_threads(now)

        # 3. Merge similar threads
        modified += self._merge_similar_threads()

        # 4. Update confidence scores
        modified += self._update_confidence_scores(now)

        # Invalidate cache
        self._cache_ts = 0

        return modified

    def get_active_thread(self, context: Dict[str, Any] = None) -> Optional[Dict]:
        """Get the currently most active semantic thread for the given context."""
        context = context or {}
        workspace = context.get("workspace", "")

        threads = self.list_threads(limit=5)
        if not threads:
            return None

        # Cross-device Resume Flow (CRITICAL)
        try:
            import sys
            import os
            sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
            from assistant.cross_device import detect_cross_device_resume
            for t in threads:
                chk_context = {
                    "thread_id": t["thread_id"],
                    "workspace": workspace,
                    "confidence": t.get("confidence", 0.5)
                }
                resume = detect_cross_device_resume(chk_context, self._conn)
                if resume:
                    return t
        except Exception as e:
            pass

        # Prefer threads matching current workspace
        for t in threads:
            if workspace and t.get("dominant_workspace") == workspace:
                return t

        # Return most recently active
        return threads[0] if threads else None

    def list_threads(self, limit: int = 20, status: str = "active") -> List[Dict]:
        """List threads ordered by last_active DESC."""
        now = time.time()
        if now - self._cache_ts < self._cache_ttl and self._thread_cache:
            cached = [t for t in self._thread_cache.values() if t.get("status", "active") == status]
            cached.sort(key=lambda x: -x.get("last_active", 0))
            return cached[:limit]

        with self._lock:
            cur = self._conn.cursor()
            cur.execute(
                """SELECT * FROM semantic_threads
                   WHERE status = ?
                   ORDER BY last_active DESC
                   LIMIT ?""",
                (status, limit)
            )
            threads = [dict(r) for r in cur.fetchall()]

        # Enrich with file counts
        for t in threads:
            t["file_count"] = self._get_thread_file_count(t["thread_id"])
            t["key_files"] = self._get_thread_key_files(t["thread_id"], limit=5)

        # Update cache
        self._thread_cache = {t["thread_id"]: t for t in threads}
        self._cache_ts = now

        return threads

    def get_thread(self, thread_id: str) -> Optional[Dict]:
        """Get a single thread by ID or slug."""
        with self._lock:
            cur = self._conn.cursor()
            cur.execute(
                "SELECT * FROM semantic_threads WHERE thread_id = ? OR slug = ?",
                (thread_id, thread_id)
            )
            row = cur.fetchone()

        if not row:
            return None

        t = dict(row)
        t["file_count"] = self._get_thread_file_count(t["thread_id"])
        t["key_files"] = self._get_thread_key_files(t["thread_id"], limit=10)
        return t

    def get_thread_files(self, thread_id: str, limit: int = 50) -> List[Dict]:
        """Get files belonging to a thread, ranked by membership strength."""
        with self._lock:
            cur = self._conn.cursor()
            cur.execute(
                """SELECT file_id, canonical_path, membership_strength, role, last_seen
                   FROM thread_file_edges
                   WHERE thread_id = ?
                   ORDER BY membership_strength DESC, last_seen DESC
                   LIMIT ?""",
                (thread_id, limit)
            )
            return [dict(r) for r in cur.fetchall()]

    def summarize_thread(self, thread_id: str) -> str:
        """Generate a human-readable summary for a thread."""
        t = self.get_thread(thread_id)
        if not t:
            return ""

        if t.get("summary"):
            return t["summary"]

        # Build from key files
        files = self.get_thread_files(thread_id, limit=5)
        if not files:
            return f"Thread: {t.get('thread_name', 'unnamed')}"

        file_names = [os.path.basename(f["canonical_path"]) for f in files if f.get("canonical_path")]
        summary = f"Working on {', '.join(file_names[:3])}"
        if len(file_names) > 3:
            summary += f" and {len(file_names) - 3} more files"

        ws = t.get("dominant_workspace", "")
        if ws:
            summary += f" in the {ws} workspace"

        return summary

    # ── Internal Helpers ──────────────────────────────────────────────────

    def _get_file_thread(self, file_id: str) -> Optional[str]:
        """Get the dominant thread for a file."""
        with self._lock:
            cur = self._conn.cursor()
            cur.execute(
                """SELECT thread_id FROM thread_file_edges
                   WHERE file_id = ?
                   ORDER BY membership_strength DESC
                   LIMIT 1""",
                (file_id,)
            )
            row = cur.fetchone()
            return row[0] if row else None

    def _get_recent_co_files(self, file_id: str, window_sec: int = 3600) -> Dict[str, Dict]:
        """Get files edited close in time to the given file by reading raw events."""
        import datetime
        import json
        now = time.time()
        cutoff_iso = datetime.datetime.fromtimestamp(now - window_sec, datetime.timezone.utc).astimezone().isoformat()
        
        with self._lock:
            cur = self._conn.cursor()
            try:
                cur.execute(
                    """SELECT metadata FROM events
                       WHERE event IN ('fs.modified', 'fs.created')
                       AND timestamp > ?
                       ORDER BY id DESC LIMIT 200""",
                    (cutoff_iso,)
                )
                rows = cur.fetchall()
            except Exception:
                rows = []

        result = {}
        for r in rows:
            try:
                meta = json.loads(r[0])
                p = meta.get("path", "")
                if p:
                    fid = os.path.basename(p)
                    # Exclude the triggering file itself
                    if fid != file_id and fid != os.path.basename(file_id):
                        result[fid] = {"path": p}
            except Exception:
                pass
        return result

    def _find_best_thread_for_file(
        self, file_id: str, co_files: Dict, context: Dict
    ) -> Optional[str]:
        """Find the best existing thread for a file based on co-file overlap."""
        if not co_files:
            return None

        co_file_ids = set(co_files.keys())
        threads = self.list_threads(limit=MAX_THREADS)

        best_thread = None
        best_overlap = 0

        for t in threads:
            tid = t["thread_id"]
            thread_files = self.get_thread_files(tid, limit=MAX_FILES_PER_THREAD)
            thread_file_ids = {f["file_id"] for f in thread_files}

            overlap = len(co_file_ids & thread_file_ids)
            if overlap > best_overlap:
                best_overlap = overlap
                best_thread = tid

        if best_overlap >= 1:
            return best_thread
        return None

    def _create_thread_from_files(
        self,
        file_ids: List[str],
        paths: Dict[str, str],
        context: Dict,
        now: float,
    ) -> str:
        """Create a new thread from a cluster of files."""
        thread_id = _generate_thread_id(file_ids)

        # Check if thread already exists
        existing = self.get_thread(thread_id)
        if existing:
            for fid in file_ids:
                path = paths.get(fid, "")
                if path:
                    self._add_file_to_thread(thread_id, fid, path, now)
            return thread_id

        # Generate name from file paths
        name = self._generate_thread_name(
            [paths.get(fid, "") for fid in file_ids if paths.get(fid)]
        )
        slug = _slugify(name)
        workspace = context.get("workspace", "")

        with self._lock:
            cur = self._conn.cursor()
            cur.execute(
                """INSERT OR IGNORE INTO semantic_threads
                   (thread_id, thread_name, slug, summary, confidence,
                    dominant_workspace, last_active, created_at, updated_at, status)
                   VALUES (?, ?, ?, '', ?, ?, ?, ?, ?, 'active')""",
                (thread_id, name, slug, 0.5, workspace, now, now, now)
            )

            for fid in file_ids:
                path = paths.get(fid, "")
                if path:
                    cur.execute(
                        """INSERT OR IGNORE INTO thread_file_edges
                           (thread_id, file_id, canonical_path, membership_strength,
                            role, added_at, last_seen)
                           VALUES (?, ?, ?, 0.5, 'supporting', ?, ?)""",
                        (thread_id, fid, path, now, now)
                    )

            self._conn.commit()

        # Update roles
        self._update_thread_roles(thread_id)
        self._cache_ts = 0

        self._emit("semantic.thread_created", {
            "thread_id": thread_id,
            "name": name,
            "file_count": len(file_ids),
        })

        return thread_id

    def _add_file_to_thread(self, thread_id: str, file_id: str,
                            canonical_path: str, now: float):
        """Add or update a file in a thread."""
        with self._lock:
            cur = self._conn.cursor()
            cur.execute(
                """INSERT INTO thread_file_edges
                   (thread_id, file_id, canonical_path, membership_strength,
                    role, added_at, last_seen)
                   VALUES (?, ?, ?, 0.5, 'supporting', ?, ?)
                   ON CONFLICT(thread_id, file_id) DO UPDATE SET
                     membership_strength = MIN(1.0, membership_strength + 0.1),
                     last_seen = ?,
                     canonical_path = ?""",
                (thread_id, file_id, canonical_path, now, now, now, canonical_path)
            )
            cur.execute(
                "UPDATE semantic_threads SET last_active = ?, updated_at = ? WHERE thread_id = ?",
                (now, now, thread_id)
            )
            self._conn.commit()
        self._cache_ts = 0

    def _strengthen_membership(self, thread_id: str, file_id: str,
                               canonical_path: str, now: float):
        """Strengthen an existing file-thread membership."""
        with self._lock:
            cur = self._conn.cursor()
            cur.execute(
                """UPDATE thread_file_edges
                   SET membership_strength = MIN(1.0, membership_strength + 0.05),
                       last_seen = ?, canonical_path = ?
                   WHERE thread_id = ? AND file_id = ?""",
                (now, canonical_path, thread_id, file_id)
            )
            cur.execute(
                "UPDATE semantic_threads SET last_active = ?, updated_at = ? WHERE thread_id = ?",
                (now, now, thread_id)
            )
            self._conn.commit()
        self._cache_ts = 0

    def _record_activity(self, thread_id: str, file_id: str,
                         event_type: str, ts: float):
        """Record a thread activity event."""
        with self._lock:
            cur = self._conn.cursor()
            cur.execute(
                """INSERT INTO thread_activity (thread_id, file_id, event_type, ts)
                   VALUES (?, ?, ?, ?)""",
                (thread_id, file_id, event_type, ts)
            )
            self._conn.commit()

    def _generate_thread_name(self, paths: List[str]) -> str:
        """Generate a human-meaningful thread name from file paths."""
        if not paths:
            return "Unnamed Thread"

        # Extract meaningful parts
        dir_counts: Counter = Counter()
        name_parts: Counter = Counter()
        ext_counts: Counter = Counter()

        for p in paths:
            if not p:
                continue
            base = os.path.basename(p)
            name_no_ext = os.path.splitext(base)[0]
            ext = os.path.splitext(base)[1]
            parent = os.path.basename(os.path.dirname(p))

            if name_no_ext and len(name_no_ext) > 1:
                # Split camelCase and snake_case
                parts = re.split(r'[_\-.]', name_no_ext)
                for part in parts:
                    if len(part) > 2:
                        name_parts[part.lower()] += 1

            if parent and parent not in (".", "/", "~", "home", "system"):
                dir_counts[parent] += 1

            if ext:
                ext_counts[ext] += 1

        # Build name from most common signals
        top_dir = dir_counts.most_common(1)
        top_names = name_parts.most_common(2)

        parts = []
        if top_names:
            parts.extend([n for n, _ in top_names[:2]])
        if top_dir:
            d = top_dir[0][0]
            if d not in parts:
                parts.append(d)

        if not parts:
            # Fallback to first file basename
            base = os.path.basename(paths[0])
            return os.path.splitext(base)[0] or "Unnamed Thread"

        name = "-".join(parts[:3])
        return name.lower()

    def _update_thread_roles(self, thread_id: str):
        """Top 3 files by strength are 'primary', rest are 'supporting'."""
        with self._lock:
            cur = self._conn.cursor()
            cur.execute(
                "UPDATE thread_file_edges SET role = 'supporting' WHERE thread_id = ?",
                (thread_id,)
            )
            cur.execute(
                """SELECT id FROM thread_file_edges
                   WHERE thread_id = ?
                   ORDER BY membership_strength DESC
                   LIMIT 3""",
                (thread_id,)
            )
            top_ids = [r[0] for r in cur.fetchall()]
            if top_ids:
                qs = ",".join(["?"] * len(top_ids))
                cur.execute(
                    f"UPDATE thread_file_edges SET role = 'primary' WHERE id IN ({qs})",
                    tuple(top_ids)
                )
            self._conn.commit()

    def _get_thread_file_count(self, thread_id: str) -> int:
        with self._lock:
            cur = self._conn.cursor()
            cur.execute(
                "SELECT COUNT(*) FROM thread_file_edges WHERE thread_id = ?",
                (thread_id,)
            )
            return cur.fetchone()[0]

    def _get_thread_key_files(self, thread_id: str, limit: int = 5) -> List[str]:
        with self._lock:
            cur = self._conn.cursor()
            cur.execute(
                """SELECT canonical_path FROM thread_file_edges
                   WHERE thread_id = ?
                   ORDER BY membership_strength DESC
                   LIMIT ?""",
                (thread_id, limit)
            )
            return [r[0] for r in cur.fetchall()]

    # ── Maintenance ───────────────────────────────────────────────────────

    def _decay_stale_memberships(self, now: float) -> int:
        """Decay membership strength for inactive file-thread edges."""
        cutoff = now - (7 * 86400)  # 7 days
        with self._lock:
            cur = self._conn.cursor()
            cur.execute(
                """UPDATE thread_file_edges
                   SET membership_strength = MAX(0.0, membership_strength * 0.9)
                   WHERE last_seen < ?""",
                (cutoff,)
            )
            decayed = cur.rowcount
            # Remove very weak edges
            cur.execute(
                "DELETE FROM thread_file_edges WHERE membership_strength < 0.05"
            )
            removed = cur.rowcount
            self._conn.commit()
        return decayed + removed

    def _archive_old_threads(self, now: float) -> int:
        """Archive threads that haven't been active in MAX_THREAD_AGE_DAYS."""
        cutoff = now - (MAX_THREAD_AGE_DAYS * 86400)
        with self._lock:
            cur = self._conn.cursor()
            cur.execute(
                """UPDATE semantic_threads SET status = 'archived'
                   WHERE last_active < ? AND status = 'active'""",
                (cutoff,)
            )
            count = cur.rowcount
            self._conn.commit()
        return count

    def _merge_similar_threads(self) -> int:
        """Merge threads with high file overlap."""
        threads = self.list_threads(limit=MAX_THREADS)
        merged = 0

        for i, t1 in enumerate(threads):
            for t2 in threads[i + 1:]:
                if t1["thread_id"] == t2["thread_id"]:
                    continue
                files1 = set(f["file_id"] for f in self.get_thread_files(t1["thread_id"]))
                files2 = set(f["file_id"] for f in self.get_thread_files(t2["thread_id"]))
                if not files1 or not files2:
                    continue
                overlap = len(files1 & files2) / min(len(files1), len(files2))
                if overlap >= THREAD_MERGE_SIMILARITY:
                    # Merge t2 into t1 (keep the more active one)
                    target = t1["thread_id"] if t1.get("last_active", 0) >= t2.get("last_active", 0) else t2["thread_id"]
                    source = t2["thread_id"] if target == t1["thread_id"] else t1["thread_id"]
                    self._merge_threads(target, source)
                    merged += 1

        return merged

    def _merge_threads(self, target_id: str, source_id: str):
        """Merge source thread into target thread."""
        now = time.time()
        with self._lock:
            cur = self._conn.cursor()
            # Move file edges
            cur.execute(
                """UPDATE OR IGNORE thread_file_edges
                   SET thread_id = ? WHERE thread_id = ?""",
                (target_id, source_id)
            )
            # Move activity
            cur.execute(
                "UPDATE thread_activity SET thread_id = ? WHERE thread_id = ?",
                (target_id, source_id)
            )
            # Archive source
            cur.execute(
                "UPDATE semantic_threads SET status = 'merged', updated_at = ? WHERE thread_id = ?",
                (now, source_id)
            )
            # Clean up duplicate edges from source
            cur.execute(
                "DELETE FROM thread_file_edges WHERE thread_id = ?",
                (source_id,)
            )
            self._conn.commit()

        self._update_thread_roles(target_id)
        self._cache_ts = 0

    def _update_confidence_scores(self, now: float) -> int:
        """Update thread confidence based on file count, recency, and activity."""
        threads = self.list_threads(limit=MAX_THREADS)
        updated = 0

        for t in threads:
            tid = t["thread_id"]
            file_count = t.get("file_count", 0)
            last_active = t.get("last_active", 0)

            # Confidence from file count (more files = more confident, up to a point)
            count_factor = min(1.0, file_count / 5.0) if file_count > 0 else 0.0

            # Confidence from recency
            age_days = max(0, (now - last_active) / 86400) if last_active > 0 else 30
            recency_factor = math.exp(-age_days / 14)

            confidence = 0.4 * count_factor + 0.6 * recency_factor
            confidence = round(max(0.0, min(1.0, confidence)), 4)

            with self._lock:
                cur = self._conn.cursor()
                cur.execute(
                    "UPDATE semantic_threads SET confidence = ? WHERE thread_id = ?",
                    (confidence, tid)
                )
                self._conn.commit()
            updated += 1

        return updated

    def _emit(self, event: str, meta: Dict):
        if self._logger:
            try:
                self._logger.log_event("system", event, meta)
            except Exception:
                pass
