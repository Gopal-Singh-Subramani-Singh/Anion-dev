#!/usr/bin/env python3
"""
anion_semantic.py — Anion OS Phase 6 Hardening: Semantic File Layer

Adds meaning and relationships on top of existing files:
  - FileIdentity: stable file IDs from canonical paths
  - FileMetadataStore: per-file semantic metadata (tags, summary, workspaces)
  - SemanticRelationshipGraph: typed edges between files/workspaces/events/actions
  - SemanticFileEmbeddings: reuses Phase 3 memory embeddings
  - SemanticQueryEngine: hybrid search (vector + recency + graph)

Design constraints:
  - Does NOT redesign filesystem or replace Linux file model
  - No distributed systems or external services
  - All local-only (no network calls)
  - Deterministic: same input → same output
  - Bounded: graph caps, query limits, timeouts
"""

# Phase S: Thread Engine import
try:
    from semantic_threads import SemanticThreadEngine
    HAS_THREAD_ENGINE = True
except ImportError:
    HAS_THREAD_ENGINE = False

import hashlib
import json
import math
import os
import re
import sqlite3
import threading
import time
from typing import Any

# ═══════════════════════════════════════════════════════════════════════════
# Constants
# ═══════════════════════════════════════════════════════════════════════════

# Performance safeguards
MAX_RELATIONSHIPS_PER_NODE = 200
MAX_TOTAL_RELATIONSHIPS = 50_000
MAX_UPDATES_PER_CYCLE = 50
QUERY_TIMEOUT_SEC = 5.0
DECAY_FACTOR = 0.95
DECAY_MIN_WEIGHT = 0.01
STALE_DAYS = 7

# Embedding limits
MAX_CHUNKS_PER_FILE = 20
CONTENT_HASH_MAX_BYTES = 65536  # 64KB for content hashing

# Query defaults
DEFAULT_K = 10
MAX_K = 100

# Scoring weights for hybrid retrieval
W_SEMANTIC = 0.50
W_RECENCY = 0.30
W_GRAPH = 0.20

# Relationship types
RELATION_TYPES = frozenset({
    "semantic_similarity",
    "co_usage",
    "workspace_membership",
    "action_dependency",
})

# Security: sensitive paths and patterns (reuse Phase 3 rules)
SENSITIVE_PATH_PREFIXES = (
    "/etc/shadow", "/etc/passwd", "/etc/sudoers",
    "/root/.ssh", "/home/*/.ssh",
    "/tmp/.X11-unix",
)

SENSITIVE_FILE_PATTERNS = re.compile(
    r"(\.pem|\.key|\.env|\.secret|id_rsa|id_ed25519|\.keystore|\.jks)$",
    re.IGNORECASE,
)


# ═══════════════════════════════════════════════════════════════════════════
# PART 1: File Identity
# ═══════════════════════════════════════════════════════════════════════════

class FileIdentity:
    """Stable file identification based on canonical absolute paths.

    Every file gets a deterministic identifier:
      - Based on canonical absolute path (symlinks resolved, normalized)
      - Optional content hash for change detection

    Same path always produces the same file_id. No randomness.
    """

    @staticmethod
    def canonical_path(path: str) -> str:
        """Resolve a file path to its canonical form.

        - Expands ~ and env vars
        - Resolves symlinks (os.path.realpath)
        - Normalizes redundant segments (os.path.normpath)
        - Returns absolute path

        Raises ValueError on empty/invalid paths or traversal attempts.
        """
        if not path or not path.strip():
            raise ValueError("Empty path")

        expanded = os.path.expanduser(os.path.expandvars(path.strip()))
        real = os.path.realpath(expanded)
        normalized = os.path.normpath(real)

        # Path traversal prevention: must be absolute after normalization
        if not os.path.isabs(normalized):
            raise ValueError(f"Path is not absolute after normalization: {normalized}")

        # Prevent null bytes
        if "\x00" in normalized:
            raise ValueError("Null byte in path")

        return normalized

    @staticmethod
    def file_id(path: str) -> str:
        """Generate a stable file identifier from a canonical path.

        Uses SHA-256 of the canonical path string.
        Same path always produces the same ID.
        """
        canon = FileIdentity.canonical_path(path)
        return hashlib.sha256(canon.encode("utf-8")).hexdigest()

    @staticmethod
    def content_hash(path: str, max_bytes: int = CONTENT_HASH_MAX_BYTES) -> str:
        """Compute SHA-256 hash of file content (first max_bytes).

        Returns empty string if file is unreadable.
        """
        try:
            canon = FileIdentity.canonical_path(path)
            with open(canon, "rb") as f:
                data = f.read(max_bytes)
            return hashlib.sha256(data).hexdigest()
        except Exception:
            return ""

    @staticmethod
    def is_sensitive_path(path: str) -> bool:
        """Check if a path should be excluded from semantic processing.

        Reuses Phase 3 security rules.
        """
        if not path:
            return False
        try:
            canon = FileIdentity.canonical_path(path)
        except (ValueError, OSError):
            return True  # Invalid paths are treated as sensitive

        for prefix in SENSITIVE_PATH_PREFIXES:
            # Handle glob-like patterns in prefixes
            if "*" in prefix:
                # Convert glob to simple check
                parts = prefix.split("*")
                if len(parts) == 2 and canon.startswith(parts[0]) and canon.endswith(parts[1]):
                    return True
            elif canon.startswith(prefix):
                return True

        if SENSITIVE_FILE_PATTERNS.search(canon):
            return True

        return False

    @staticmethod
    def is_valid_path(path: str) -> bool:
        """Check if a path is safe and valid for semantic processing."""
        try:
            canon = FileIdentity.canonical_path(path)
            if FileIdentity.is_sensitive_path(canon):
                return False
            return True
        except (ValueError, OSError):
            return False


# ═══════════════════════════════════════════════════════════════════════════
# PART 2: File Metadata Store
# ═══════════════════════════════════════════════════════════════════════════

class FileMetadataStore:
    """Per-file semantic metadata backed by SQLite.

    Stores:
      - file_id (stable identifier)
      - canonical_path
      - tags (list), summary (optional)
      - last_accessed, last_modified
      - linked_workspace_ids

    Operations:
      - track(): register or update a file
      - update_tags(), update_summary(), link_workspace()
      - mark_inactive(): soft-delete on file removal
      - remove(): hard delete

    All operations are idempotent. Re-tracking the same file
    with unchanged content is a no-op.
    """

    def __init__(self, conn: sqlite3.Connection, lock: threading.RLock,
                 event_logger=None):
        self._conn = conn
        self._lock = lock
        self._event_logger = event_logger

    def track(self, path: str, tags: list[str] = None,
              summary: str = "", workspace_ids: list[int] = None) -> dict[str, Any] | None:
        """Register or update a file in the metadata store.

        Idempotent: re-tracking with same content is a no-op.
        Returns the metadata record or None if path is invalid/sensitive.
        """
        if not FileIdentity.is_valid_path(path):
            return None

        try:
            canon = FileIdentity.canonical_path(path)
            fid = FileIdentity.file_id(path)
        except (ValueError, OSError):
            return None

        # Get file stats
        try:
            st = os.stat(canon)
            last_modified = st.st_mtime
            last_accessed = st.st_atime
        except OSError:
            last_modified = 0.0
            last_accessed = 0.0

        content_hash = FileIdentity.content_hash(path)
        now = time.time()
        tags_json = json.dumps(sorted(set(tags or [])))
        ws_json = json.dumps(sorted(set(workspace_ids or [])))

        with self._lock:
            cur = self._conn.cursor()

            # Check if already tracked
            cur.execute(
                "SELECT file_id, content_hash, status FROM semantic_file_metadata WHERE file_id = ?",
                (fid,)
            )
            existing = cur.fetchone()

            if existing:
                old_hash = existing[1] if existing else ""
                old_status = existing[2] if existing else "active"

                # If content hasn't changed and file is active, just update access time
                if old_hash == content_hash and old_status == "active":
                    cur.execute(
                        """UPDATE semantic_file_metadata
                           SET last_accessed = ?, updated_at = ?
                           WHERE file_id = ?""",
                        (last_accessed, now, fid)
                    )
                    self._conn.commit()
                    return self.get(fid)

                # Content changed or was inactive — full update
                cur.execute(
                    """UPDATE semantic_file_metadata
                       SET canonical_path = ?, tags = ?, summary = ?,
                           content_hash = ?, last_accessed = ?,
                           last_modified = ?, linked_workspace_ids = ?,
                           status = 'active', updated_at = ?
                       WHERE file_id = ?""",
                    (canon, tags_json, summary, content_hash,
                     last_accessed, last_modified, ws_json, now, fid)
                )
                self._conn.commit()

                self._emit("semantic.file_updated", {
                    "file_id": fid,
                    "path": canon,
                    "content_changed": old_hash != content_hash,
                    "reactivated": old_status == "inactive",
                })
                return self.get(fid)
            else:
                # New file
                cur.execute(
                    """INSERT INTO semantic_file_metadata
                       (file_id, canonical_path, tags, summary, content_hash,
                        last_accessed, last_modified, linked_workspace_ids,
                        status, created_at, updated_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?)""",
                    (fid, canon, tags_json, summary, content_hash,
                     last_accessed, last_modified, ws_json, now, now)
                )
                self._conn.commit()

                self._emit("semantic.file_tracked", {
                    "file_id": fid,
                    "path": canon,
                })
                return self.get(fid)

    def get(self, file_id: str) -> dict[str, Any] | None:
        """Get metadata for a file by its file_id."""
        with self._lock:
            cur = self._conn.cursor()
            cur.execute(
                "SELECT * FROM semantic_file_metadata WHERE file_id = ?",
                (file_id,)
            )
            row = cur.fetchone()
        if not row:
            return None
        d = dict(row)
        # Parse JSON fields
        try:
            d["tags"] = json.loads(d.get("tags", "[]"))
        except Exception:
            d["tags"] = []
        try:
            d["linked_workspace_ids"] = json.loads(d.get("linked_workspace_ids", "[]"))
        except Exception:
            d["linked_workspace_ids"] = []
        return d

    def get_by_path(self, path: str) -> dict[str, Any] | None:
        """Get metadata by file path."""
        try:
            fid = FileIdentity.file_id(path)
            return self.get(fid)
        except (ValueError, OSError):
            return None

    def get_active(self, limit: int = 100) -> list[dict[str, Any]]:
        """Get all active file metadata, ordered by last_modified DESC."""
        with self._lock:
            cur = self._conn.cursor()
            cur.execute(
                """SELECT * FROM semantic_file_metadata
                   WHERE status = 'active'
                   ORDER BY last_modified DESC
                   LIMIT ?""",
                (limit,)
            )
            rows = cur.fetchall()
        results = []
        for row in rows:
            d = dict(row)
            try:
                d["tags"] = json.loads(d.get("tags", "[]"))
            except Exception:
                d["tags"] = []
            try:
                d["linked_workspace_ids"] = json.loads(d.get("linked_workspace_ids", "[]"))
            except Exception:
                d["linked_workspace_ids"] = []
            results.append(d)
        return results

    def update_tags(self, file_id: str, tags: list[str]) -> bool:
        """Update tags for a tracked file."""
        tags_json = json.dumps(sorted(set(tags)))
        now = time.time()
        with self._lock:
            cur = self._conn.cursor()
            cur.execute(
                "UPDATE semantic_file_metadata SET tags = ?, updated_at = ? WHERE file_id = ? AND status = 'active'",
                (tags_json, now, file_id)
            )
            ok = cur.rowcount > 0
            self._conn.commit()
        return ok

    def update_summary(self, file_id: str, summary: str) -> bool:
        """Update summary for a tracked file."""
        now = time.time()
        with self._lock:
            cur = self._conn.cursor()
            cur.execute(
                "UPDATE semantic_file_metadata SET summary = ?, updated_at = ? WHERE file_id = ? AND status = 'active'",
                (summary, now, file_id)
            )
            ok = cur.rowcount > 0
            self._conn.commit()
        return ok

    def link_workspace(self, file_id: str, workspace_id: int) -> bool:
        """Add a workspace link to a tracked file."""
        meta = self.get(file_id)
        if not meta:
            return False
        ws_ids = set(meta.get("linked_workspace_ids", []))
        ws_ids.add(workspace_id)
        ws_json = json.dumps(sorted(ws_ids))
        now = time.time()
        with self._lock:
            cur = self._conn.cursor()
            cur.execute(
                "UPDATE semantic_file_metadata SET linked_workspace_ids = ?, updated_at = ? WHERE file_id = ?",
                (ws_json, now, file_id)
            )
            ok = cur.rowcount > 0
            self._conn.commit()
        return ok

    def unlink_workspace(self, file_id: str, workspace_id: int) -> bool:
        """Remove a workspace link from a tracked file."""
        meta = self.get(file_id)
        if not meta:
            return False
        ws_ids = set(meta.get("linked_workspace_ids", []))
        ws_ids.discard(workspace_id)
        ws_json = json.dumps(sorted(ws_ids))
        now = time.time()
        with self._lock:
            cur = self._conn.cursor()
            cur.execute(
                "UPDATE semantic_file_metadata SET linked_workspace_ids = ?, updated_at = ? WHERE file_id = ?",
                (ws_json, now, file_id)
            )
            ok = cur.rowcount > 0
            self._conn.commit()
        return ok

    def mark_inactive(self, file_id: str) -> bool:
        """Mark a file as inactive (soft-delete). Called when file is removed."""
        now = time.time()
        with self._lock:
            cur = self._conn.cursor()
            cur.execute(
                "UPDATE semantic_file_metadata SET status = 'inactive', updated_at = ? WHERE file_id = ?",
                (now, file_id)
            )
            ok = cur.rowcount > 0
            self._conn.commit()
        if ok:
            self._emit("semantic.file_removed", {"file_id": file_id})
        return ok

    def mark_inactive_by_path(self, path: str) -> bool:
        """Mark a file as inactive by path."""
        try:
            fid = FileIdentity.file_id(path)
            return self.mark_inactive(fid)
        except (ValueError, OSError):
            return False

    def remove(self, file_id: str) -> bool:
        """Hard-delete a file from the metadata store."""
        with self._lock:
            cur = self._conn.cursor()
            cur.execute(
                "DELETE FROM semantic_file_metadata WHERE file_id = ?",
                (file_id,)
            )
            ok = cur.rowcount > 0
            self._conn.commit()
        return ok

    def count(self, status: str = "") -> int:
        """Count tracked files, optionally filtered by status."""
        with self._lock:
            cur = self._conn.cursor()
            if status:
                cur.execute(
                    "SELECT COUNT(*) FROM semantic_file_metadata WHERE status = ?",
                    (status,)
                )
            else:
                cur.execute("SELECT COUNT(*) FROM semantic_file_metadata")
            return cur.fetchone()[0]

    def _emit(self, event: str, meta: dict[str, Any]):
        if self._event_logger:
            try:
                self._event_logger.log_event("system", event, meta)
            except Exception:
                pass


# ═══════════════════════════════════════════════════════════════════════════
# PART 3: Semantic Relationship Graph
# ═══════════════════════════════════════════════════════════════════════════

class SemanticRelationshipGraph:
    """Typed, weighted relationship graph between files, workspaces, events, actions.

    Edge types:
      - semantic_similarity: files with similar embeddings
      - co_usage: files opened/used together
      - workspace_membership: file ↔ workspace
      - action_dependency: file ↔ action

    Properties:
      - Deterministic: same event history → identical edges
      - Bounded: max edges per node, total graph cap
      - Weighted: 0–1 range, clamped
      - Observable: emits semantic.link_* events
      - Decayable: stale edges lose weight over time
    """

    def __init__(self, conn: sqlite3.Connection, lock: threading.RLock,
                 event_logger=None):
        self._conn = conn
        self._lock = lock
        self._event_logger = event_logger

    def add_relationship(self, src_id: str, src_type: str,
                         dst_id: str, dst_type: str,
                         relation_type: str, weight: float = 0.5) -> int | None:
        """Add or update a semantic relationship.

        Weight is clamped to [0, 1].
        Returns edge ID or None on failure.
        Idempotent: adding same edge updates weight.
        """
        if relation_type not in RELATION_TYPES:
            return None
        if not src_id or not dst_id:
            return None

        weight = max(0.0, min(1.0, weight))
        now = time.time()

        # Check graph size cap
        if self._total_count() >= MAX_TOTAL_RELATIONSHIPS:
            # Try to reclaim space via decay before rejecting
            self.decay_stale()
            if self._total_count() >= MAX_TOTAL_RELATIONSHIPS:
                return None

        # Check per-node cap
        src_count = self._node_edge_count(src_id, src_type)
        if src_count >= MAX_RELATIONSHIPS_PER_NODE:
            return None

        with self._lock:
            cur = self._conn.cursor()

            # Upsert: update weight if edge exists
            cur.execute(
                """SELECT id, weight FROM semantic_relationships
                   WHERE src_file_id = ? AND src_type = ?
                   AND dst_file_id = ? AND dst_type = ?
                   AND relation_type = ?""",
                (src_id, src_type, dst_id, dst_type, relation_type)
            )
            existing = cur.fetchone()

            if existing:
                # Update weight and timestamp
                new_weight = max(0.0, min(1.0, weight))
                cur.execute(
                    """UPDATE semantic_relationships
                       SET weight = ?, last_updated = ?
                       WHERE id = ?""",
                    (new_weight, now, existing[0])
                )
                self._conn.commit()

                self._emit("semantic.link_updated", {
                    "edge_id": existing[0],
                    "src_id": src_id, "dst_id": dst_id,
                    "relation_type": relation_type,
                    "old_weight": existing[1],
                    "new_weight": new_weight,
                })
                return existing[0]
            else:
                cur.execute(
                    """INSERT INTO semantic_relationships
                       (src_file_id, src_type, dst_file_id, dst_type,
                        relation_type, weight, last_updated, created_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                    (src_id, src_type, dst_id, dst_type,
                     relation_type, weight, now, now)
                )
                edge_id = cur.lastrowid
                self._conn.commit()

                self._emit("semantic.link_created", {
                    "edge_id": edge_id,
                    "src_id": src_id, "dst_id": dst_id,
                    "relation_type": relation_type,
                    "weight": weight,
                })
                return edge_id

    def remove_relationship(self, edge_id: int) -> bool:
        """Remove a specific relationship by ID."""
        with self._lock:
            cur = self._conn.cursor()
            # Get edge info for event emission before deleting
            cur.execute(
                "SELECT src_file_id, dst_file_id, relation_type FROM semantic_relationships WHERE id = ?",
                (edge_id,)
            )
            row = cur.fetchone()
            if not row:
                return False

            cur.execute("DELETE FROM semantic_relationships WHERE id = ?", (edge_id,))
            ok = cur.rowcount > 0
            self._conn.commit()

        if ok:
            self._emit("semantic.link_removed", {
                "edge_id": edge_id,
                "src_id": row[0], "dst_id": row[1],
                "relation_type": row[2],
            })
        return ok

    def remove_relationships_for(self, entity_id: str, entity_type: str) -> int:
        """Remove all relationships involving an entity. Returns count removed."""
        with self._lock:
            cur = self._conn.cursor()
            cur.execute(
                """DELETE FROM semantic_relationships
                   WHERE (src_file_id = ? AND src_type = ?)
                   OR (dst_file_id = ? AND dst_type = ?)""",
                (entity_id, entity_type, entity_id, entity_type)
            )
            count = cur.rowcount
            self._conn.commit()
        if count > 0:
            self._emit("semantic.link_removed", {
                "entity_id": entity_id,
                "entity_type": entity_type,
                "count": count,
            })
        return count

    def get_relationships(self, entity_id: str, entity_type: str = "",
                          relation_type: str = "",
                          limit: int = 50) -> list[dict[str, Any]]:
        """Get all relationships involving an entity."""
        with self._lock:
            cur = self._conn.cursor()
            params: list = []
            where_parts = ["(src_file_id = ? OR dst_file_id = ?)"]
            params.extend([entity_id, entity_id])

            if entity_type:
                where_parts.append("(src_type = ? OR dst_type = ?)")
                params.extend([entity_type, entity_type])
            if relation_type:
                where_parts.append("relation_type = ?")
                params.append(relation_type)

            where = " AND ".join(where_parts)
            cur.execute(
                f"""SELECT * FROM semantic_relationships
                    WHERE {where}
                    ORDER BY weight DESC, last_updated DESC
                    LIMIT ?""",
                (*params, limit)
            )
            return [dict(r) for r in cur.fetchall()]

    def get_related_entities(self, entity_id: str, entity_type: str = "",
                             relation_type: str = "",
                             limit: int = 50) -> list[dict[str, Any]]:
        """Get entities related to a given entity (returns the 'other side' of edges)."""
        rels = self.get_relationships(entity_id, entity_type, relation_type, limit)
        results = []
        seen = set()
        for r in rels:
            if r["src_file_id"] == entity_id:
                other_id = r["dst_file_id"]
                other_type = r["dst_type"]
            else:
                other_id = r["src_file_id"]
                other_type = r["src_type"]

            key = (other_id, other_type)
            if key not in seen:
                seen.add(key)
                results.append({
                    "entity_id": other_id,
                    "entity_type": other_type,
                    "relation_type": r["relation_type"],
                    "weight": r["weight"],
                    "last_updated": r["last_updated"],
                })
        return results

    def decay_stale(self, max_age_days: float = STALE_DAYS,
                    decay_factor: float = DECAY_FACTOR) -> int:
        """Decay or remove stale relationships.

        Relationships older than max_age_days have weight multiplied by decay_factor.
        Relationships with weight below DECAY_MIN_WEIGHT are removed.
        Returns count of affected edges.
        """
        cutoff = time.time() - (max_age_days * 86400)
        affected = 0

        with self._lock:
            cur = self._conn.cursor()
            # Decay weights for old edges
            cur.execute(
                """UPDATE semantic_relationships
                   SET weight = MAX(0.0, weight * ?)
                   WHERE last_updated < ?""",
                (decay_factor, cutoff)
            )
            affected = cur.rowcount

            # Remove edges below minimum weight
            cur.execute(
                "DELETE FROM semantic_relationships WHERE weight < ?",
                (DECAY_MIN_WEIGHT,)
            )
            removed = cur.rowcount
            self._conn.commit()

        if removed > 0:
            self._emit("semantic.links_decayed", {
                "decayed": affected,
                "removed": removed,
            })
        return affected + removed

    def total_count(self) -> int:
        """Get total number of semantic relationships."""
        return self._total_count()

    def _total_count(self) -> int:
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("SELECT COUNT(*) FROM semantic_relationships")
            return cur.fetchone()[0]

    def _node_edge_count(self, entity_id: str, entity_type: str) -> int:
        with self._lock:
            cur = self._conn.cursor()
            cur.execute(
                """SELECT COUNT(*) FROM semantic_relationships
                   WHERE (src_file_id = ? AND src_type = ?)
                   OR (dst_file_id = ? AND dst_type = ?)""",
                (entity_id, entity_type, entity_id, entity_type)
            )
            return cur.fetchone()[0]

    def _emit(self, event: str, meta: dict[str, Any]):
        if self._event_logger:
            try:
                self._event_logger.log_event("system", event, meta)
            except Exception:
                pass


# ═══════════════════════════════════════════════════════════════════════════
# PART 4: Semantic File Embeddings Integration
# ═══════════════════════════════════════════════════════════════════════════

class SemanticFileEmbeddings:
    """Embedding integration that reuses Phase 3 semantic memory.

    Does NOT duplicate embedding storage. Uses anion_memory_engine.SemanticMemory
    with source_type='file' and source_id=canonical_path.

    Provides:
      - File-level embedding (via aggregation of chunk embeddings)
      - Update triggers (content hash change)
      - Size handling (chunking, bounded)
    """

    def __init__(self, conn: sqlite3.Connection, lock: threading.RLock,
                 event_logger=None, embedder=None):
        self._conn = conn
        self._lock = lock
        self._event_logger = event_logger
        self._embedder = embedder

        # Lazy import to avoid circular deps
        self._semantic_memory = None

    def _get_memory(self):
        """Lazy-init SemanticMemory from Phase 3."""
        if self._semantic_memory is None:
            try:
                from anion_memory_engine import SemanticMemory
                self._semantic_memory = SemanticMemory(
                    self._conn, self._lock,
                    self._event_logger, self._embedder
                )
            except ImportError:
                pass
        return self._semantic_memory

    def embed_file(self, path: str, content: str = "") -> dict[str, Any] | None:
        """Embed a file's content into semantic memory.

        Uses Phase 3 SemanticMemory with source_type='file'.
        Large content is chunked (first MAX_CHUNKS_PER_FILE chunks of 500 words).
        Returns embedding record or None.
        """
        if FileIdentity.is_sensitive_path(path):
            return None

        try:
            canon = FileIdentity.canonical_path(path)
        except (ValueError, OSError):
            return None

        mem = self._get_memory()
        if not mem:
            return None

        # Get content if not provided
        if not content:
            try:
                with open(canon, encoding="utf-8", errors="replace") as f:
                    content = f.read(CONTENT_HASH_MAX_BYTES)
            except Exception:
                return None

        if not content.strip():
            return None

        # Chunk large content
        words = content.split()
        if len(words) > 500:
            # Take first N chunks, concatenate summaries
            chunks = []
            for i in range(0, min(len(words), 500 * MAX_CHUNKS_PER_FILE), 500):
                chunk = " ".join(words[i:i + 500])
                if chunk:
                    chunks.append(chunk)
            # Use first chunk as representative (mean pooling would require
            # accessing all embeddings; for v1 we use first chunk)
            content = chunks[0] if chunks else content

        # Embed via Phase 3 SemanticMemory (handles dedup internally)
        return mem.embed(content, source_type="file", source_id=canon)

    def update_if_changed(self, path: str, old_content_hash: str) -> dict[str, Any] | None:
        """Re-embed file if content has changed significantly."""
        new_hash = FileIdentity.content_hash(path)
        if not new_hash or new_hash == old_content_hash:
            return None  # No change

        return self.embed_file(path)

    def remove_embedding(self, path: str) -> int:
        """Remove embedding for a file."""
        mem = self._get_memory()
        if not mem:
            return 0
        try:
            canon = FileIdentity.canonical_path(path)
            return mem.remove_stale("file", canon)
        except (ValueError, OSError):
            return 0

    def get_file_vector(self, path: str) -> list[float] | None:
        """Get the embedding vector for a file. Returns None if not embedded."""
        mem = self._get_memory()
        if not mem:
            return None
        try:
            canon = FileIdentity.canonical_path(path)
        except (ValueError, OSError):
            return None

        try:
            all_vectors = mem.get_all_vectors()
        except Exception:
            # Phase 3 schema may not be fully available
            return None

        for emb in all_vectors:
            if emb.get("source_type") == "file" and emb.get("source_id") == canon:
                try:
                    return json.loads(emb.get("vector_json", "[]"))
                except Exception:
                    return None
        return None


# ═══════════════════════════════════════════════════════════════════════════
# PART 5: Semantic Query Engine
# ═══════════════════════════════════════════════════════════════════════════

def _cosine_sim(a: list[float], b: list[float]) -> float:
    """Cosine similarity between two vectors."""
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    norm_a = math.sqrt(sum(x * x for x in a))
    norm_b = math.sqrt(sum(x * x for x in b))
    if norm_a == 0 or norm_b == 0:
        return 0.0
    return dot / (norm_a * norm_b)


class SemanticQueryEngine:
    """Hybrid semantic query engine combining vector, recency, and graph signals.

    Query types:
      - semantic_search(query): "files related to <query>"
      - pivot_search(file_path): "files similar to <file>"
      - contextual_search(workspace_id): "files related to current workspace"

    Scoring:
      final = W_SEMANTIC * semantic_sim + W_RECENCY * recency_score + W_GRAPH * graph_weight

    Deterministic: same input → same results.
    Tie-breaking: score DESC → last_modified DESC → file_id ASC.
    Bounded: always top-K, never duplicates.
    """

    def __init__(self, metadata_store: FileMetadataStore,
                 relationship_graph: SemanticRelationshipGraph,
                 embeddings: SemanticFileEmbeddings,
                 conn: sqlite3.Connection, lock: threading.RLock,
                 event_logger=None):
        self._metadata = metadata_store
        self._graph = relationship_graph
        self._embeddings = embeddings
        self._conn = conn
        self._lock = lock
        self._event_logger = event_logger

    def semantic_search(self, query: str, k: int = DEFAULT_K) -> list[dict[str, Any]]:
        """Search for files semantically related to a text query.

        Returns top-K results with hybrid scoring.
        """
        t0 = time.time()
        k = max(1, min(k, MAX_K))

        if not query or not query.strip():
            self._emit_query(query, 0, 0, t0)
            return []

        try:
            results = self._search_inner(query, k, t0)
        except Exception:
            results = []

        self._emit_query(query, len(results), int((time.time() - t0) * 1000), t0)
        return results

    def _search_inner(self, query: str, k: int, t0: float) -> list[dict[str, Any]]:
        """Inner search logic with timeout enforcement."""
        # Generate query vector using Phase 3 deterministic fallback
        try:
            from anion_memory_engine import deterministic_fallback_embed, sanitize_text
            clean_query = sanitize_text(query)
            if not clean_query:
                return []
            query_vector = deterministic_fallback_embed(clean_query)
        except ImportError:
            return []

        # Get all active file metadata
        active_files = self._metadata.get_active(limit=500)
        if not active_files:
            return []

        now = time.time()
        scored = []

        for meta in active_files:
            # Timeout check
            if time.time() - t0 > QUERY_TIMEOUT_SEC:
                break

            fid = meta["file_id"]
            canon = meta["canonical_path"]

            if canon.endswith(".pyc") or "__pycache__" in canon:
                continue

            # Semantic score: compare query vector with file embedding
            file_vector = self._embeddings.get_file_vector(canon)
            if file_vector and len(file_vector) == len(query_vector):
                semantic_sim = max(0.0, _cosine_sim(query_vector, file_vector))
            else:
                semantic_sim = 0.0

            # Recency score
            last_mod = float(meta.get("last_modified", 0))
            age_days = max(0, (now - last_mod) / 86400) if last_mod > 0 else 365
            recency_score = math.exp(-age_days / 30)

            # Graph score: average weight of relationships
            rels = self._graph.get_relationships(fid, "file", limit=10)
            if rels:
                graph_score = sum(r["weight"] for r in rels) / len(rels)
            else:
                graph_score = 0.0

            # Hybrid score
            final = (
                W_SEMANTIC * semantic_sim +
                W_RECENCY * recency_score +
                W_GRAPH * graph_score
            )

            scored.append({
                "file_id": fid,
                "canonical_path": canon,
                "score": round(final, 6),
                "semantic_score": round(semantic_sim, 6),
                "recency_score": round(recency_score, 6),
                "graph_score": round(graph_score, 6),
                "last_modified": last_mod,
                "tags": meta.get("tags", []),
                "summary": meta.get("summary", ""),
            })

        # Deterministic sort: score DESC, last_modified DESC, file_id ASC
        scored.sort(key=lambda x: (-x["score"], -x["last_modified"], x["file_id"]))

        # Deduplicate by file_id
        seen = set()
        deduped = []
        for item in scored:
            if item["file_id"] not in seen:
                seen.add(item["file_id"])
                deduped.append(item)

        return deduped[:k]

    def pivot_search(self, file_path: str, k: int = DEFAULT_K) -> list[dict[str, Any]]:
        """Find files similar to a given file.

        Uses the file's embedding to find neighbors.
        """
        t0 = time.time()
        k = max(1, min(k, MAX_K))

        if not file_path:
            self._emit_query(f"pivot:{file_path}", 0, 0, t0)
            return []

        try:
            canon = FileIdentity.canonical_path(file_path)
            source_fid = FileIdentity.file_id(file_path)
        except (ValueError, OSError):
            self._emit_query(f"pivot:{file_path}", 0, 0, t0)
            return []

        # Get the source file's vector
        source_vector = self._embeddings.get_file_vector(canon)
        if not source_vector:
            self._emit_query(f"pivot:{file_path}", 0, 0, t0)
            return []

        # Get all active files
        active_files = self._metadata.get_active(limit=500)
        now = time.time()
        scored = []

        for meta in active_files:
            if time.time() - t0 > QUERY_TIMEOUT_SEC:
                break

            fid = meta["file_id"]
            if fid == source_fid:
                continue  # Skip the source file itself

            if meta["canonical_path"].endswith(".pyc") or "__pycache__" in meta["canonical_path"]:
                continue

            file_vector = self._embeddings.get_file_vector(meta["canonical_path"])
            if file_vector and len(file_vector) == len(source_vector):
                semantic_sim = max(0.0, _cosine_sim(source_vector, file_vector))
            else:
                semantic_sim = 0.0

            last_mod = float(meta.get("last_modified", 0))
            age_days = max(0, (now - last_mod) / 86400) if last_mod > 0 else 365
            recency_score = math.exp(-age_days / 30)

            rels = self._graph.get_relationships(fid, "file", limit=10)
            graph_score = sum(r["weight"] for r in rels) / len(rels) if rels else 0.0

            final = (
                W_SEMANTIC * semantic_sim +
                W_RECENCY * recency_score +
                W_GRAPH * graph_score
            )

            scored.append({
                "file_id": fid,
                "canonical_path": meta["canonical_path"],
                "score": round(final, 6),
                "semantic_score": round(semantic_sim, 6),
                "recency_score": round(recency_score, 6),
                "graph_score": round(graph_score, 6),
                "last_modified": last_mod,
                "tags": meta.get("tags", []),
                "summary": meta.get("summary", ""),
            })

        scored.sort(key=lambda x: (-x["score"], -x["last_modified"], x["file_id"]))

        seen = set()
        deduped = []
        for item in scored:
            if item["file_id"] not in seen:
                seen.add(item["file_id"])
                deduped.append(item)

        result = deduped[:k]
        self._emit_query(f"pivot:{file_path}", len(result),
                         int((time.time() - t0) * 1000), t0)
        return result

    def contextual_search(self, workspace_id: int, k: int = DEFAULT_K) -> list[dict[str, Any]]:
        """Find files related to a workspace context.

        Uses workspace membership relationships to find related files.
        """
        t0 = time.time()
        k = max(1, min(k, MAX_K))

        # Get files in the workspace via relationships
        ws_rels = self._graph.get_related_entities(
            str(workspace_id), "workspace",
            relation_type="workspace_membership",
            limit=50
        )

        if not ws_rels:
            self._emit_query(f"context:ws_{workspace_id}", 0, 0, t0)
            return []

        # Find files related to workspace files
        ws_file_ids = {r["entity_id"] for r in ws_rels if r["entity_type"] == "file"}

        active_files = self._metadata.get_active(limit=500)
        now = time.time()
        scored = []

        for meta in active_files:
            if time.time() - t0 > QUERY_TIMEOUT_SEC:
                break

            fid = meta["file_id"]
            if fid in ws_file_ids:
                continue  # Skip files already in workspace

            if meta["canonical_path"].endswith(".pyc") or "__pycache__" in meta["canonical_path"]:
                continue

            # Score based on relationships to workspace files
            relation_score = 0.0
            for ws_fid in ws_file_ids:
                rels = self._graph.get_relationships(fid, "file", limit=5)
                for r in rels:
                    other = r["dst_file_id"] if r["src_file_id"] == fid else r["src_file_id"]
                    if other == ws_fid:
                        relation_score = max(relation_score, r["weight"])

            last_mod = float(meta.get("last_modified", 0))
            age_days = max(0, (now - last_mod) / 86400) if last_mod > 0 else 365
            recency_score = math.exp(-age_days / 30)

            final = (
                W_SEMANTIC * relation_score +
                W_RECENCY * recency_score +
                W_GRAPH * relation_score
            )

            if final > 0.01:  # Only include files with some relevance
                scored.append({
                    "file_id": fid,
                    "canonical_path": meta["canonical_path"],
                    "score": round(final, 6),
                    "semantic_score": round(relation_score, 6),
                    "recency_score": round(recency_score, 6),
                    "graph_score": round(relation_score, 6),
                    "last_modified": last_mod,
                    "tags": meta.get("tags", []),
                    "summary": meta.get("summary", ""),
                })

        scored.sort(key=lambda x: (-x["score"], -x["last_modified"], x["file_id"]))

        seen = set()
        deduped = []
        for item in scored:
            if item["file_id"] not in seen:
                seen.add(item["file_id"])
                deduped.append(item)

        result = deduped[:k]
        self._emit_query(f"context:ws_{workspace_id}", len(result),
                         int((time.time() - t0) * 1000), t0)
        return result

    def _emit_query(self, query: str, result_count: int, latency_ms: int, t0: float):
        if self._event_logger:
            try:
                self._event_logger.log_event("system", "semantic.query_executed", {
                    "query": (query or "")[:200],
                    "latency_ms": latency_ms,
                    "result_count": result_count,
                })
            except Exception:
                pass


# ═══════════════════════════════════════════════════════════════════════════
# PART 6: Semantic System (Orchestrator)
# ═══════════════════════════════════════════════════════════════════════════

class SemanticSystem:
    """Orchestrator that ties together all semantic subsystems.

    Usage:
        system = SemanticSystem(conn, lock, event_logger)
        system.track_file("/path/to/file.py")
        results = system.search("something related")
    """

    def __init__(self, conn: sqlite3.Connection, lock: threading.RLock,
                 event_logger=None, embedder=None):
        self._conn = conn
        self._lock = lock
        self._event_logger = event_logger

        self.metadata = FileMetadataStore(conn, lock, event_logger)
        self.graph = SemanticRelationshipGraph(conn, lock, event_logger)
        self.embeddings = SemanticFileEmbeddings(conn, lock, event_logger, embedder)
        self.query_engine = SemanticQueryEngine(
            self.metadata, self.graph, self.embeddings,
            conn, lock, event_logger
        )

        self._bg_lock = threading.Lock()
        self._update_count = 0

        # Phase S: Thread engine (lazy init)
        self._thread_engine = None
        if HAS_THREAD_ENGINE:
            try:
                self._thread_engine = SemanticThreadEngine(conn, lock, event_logger)
            except Exception:
                pass

    def track_file(self, path: str, tags: list[str] = None,
                   summary: str = "", workspace_ids: list[int] = None) -> dict | None:
        """Track a file: register metadata and embed content."""
        meta = self.metadata.track(path, tags, summary, workspace_ids)
        if not meta:
            return None

        # Embed file content (non-blocking best-effort)
        try:
            self.embeddings.embed_file(path)
        except Exception:
            pass

        # Create workspace membership relationships
        for ws_id in (workspace_ids or []):
            try:
                self.graph.add_relationship(
                    meta["file_id"], "file",
                    str(ws_id), "workspace",
                    "workspace_membership", 0.8
                )
            except Exception:
                pass

        return meta

    def handle_file_change(self, path: str) -> dict | None:
        """Handle a file change event: update metadata, re-embed if needed."""
        if self._update_count >= MAX_UPDATES_PER_CYCLE:
            return None

        meta = self.metadata.get_by_path(path)
        if meta:
            old_hash = meta.get("content_hash", "")
            # Re-track to update metadata
            updated = self.metadata.track(path)
            if updated:
                new_hash = updated.get("content_hash", "")
                if new_hash != old_hash:
                    # Content changed — re-embed
                    try:
                        self.embeddings.embed_file(path)
                    except Exception:
                        pass
            # Phase S: Update thread membership
            if self._thread_engine:
                try:
                    fid = FileIdentity.file_id(path)
                    self._thread_engine.update_threads_for_file(
                        fid, path, {"workspace": ""})
                except Exception:
                    pass
            self._update_count += 1
            return updated
        else:
            # New file — track it
            self._update_count += 1
            return self.track_file(path)

    def handle_file_deletion(self, path: str) -> bool:
        """Handle a file deletion: mark inactive, remove relationships."""
        try:
            fid = FileIdentity.file_id(path)
        except (ValueError, OSError):
            return False

        # Mark metadata as inactive
        self.metadata.mark_inactive(fid)

        # Remove all semantic relationships
        self.graph.remove_relationships_for(fid, "file")

        # Remove embedding
        self.embeddings.remove_embedding(path)

        return True

    def record_co_usage(self, path1: str, path2: str, weight: float = 0.5) -> int | None:
        """Record that two files were used together."""
        if self._update_count >= MAX_UPDATES_PER_CYCLE:
            return None
        try:
            fid1 = FileIdentity.file_id(path1)
            fid2 = FileIdentity.file_id(path2)
            # Deterministic ordering for consistency
            if fid1 > fid2:
                fid1, fid2 = fid2, fid1
            self._update_count += 1
            return self.graph.add_relationship(
                fid1, "file", fid2, "file",
                "co_usage", weight
            )
        except (ValueError, OSError):
            return None

    def search(self, query: str, k: int = DEFAULT_K) -> list[dict]:
        """Semantic search for files."""
        return self.query_engine.semantic_search(query, k)

    def similar(self, file_path: str, k: int = DEFAULT_K) -> list[dict]:
        """Find files similar to a given file."""
        return self.query_engine.pivot_search(file_path, k)

    def context_files(self, workspace_id: int, k: int = DEFAULT_K) -> list[dict]:
        """Find files related to a workspace context."""
        return self.query_engine.contextual_search(workspace_id, k)

    def link_workspace_event(self, workspace_id: int, event_id: str,
                             weight: float = 0.5) -> int | None:
        """Create a workspace ↔ event relationship."""
        return self.graph.add_relationship(
            str(workspace_id), "workspace",
            str(event_id), "event",
            "action_dependency", weight
        )

    def link_file_action(self, path: str, action_id: str,
                         weight: float = 0.5) -> int | None:
        """Create a file ↔ action relationship."""
        try:
            fid = FileIdentity.file_id(path)
        except (ValueError, OSError):
            return None
        return self.graph.add_relationship(
            fid, "file",
            str(action_id), "action",
            "action_dependency", weight
        )

    def cleanup(self) -> dict[str, int]:
        """Run maintenance: decay stale relationships, reset update count."""
        decayed = self.graph.decay_stale()
        self._update_count = 0
        return {"decayed": decayed}

    def verify_consistency(self) -> dict[str, Any]:
        """Verify that graph and metadata are consistent with reality.

        Part 8 — Consistency Guarantees:
          - Check active metadata entries still point to real files
          - Check relationships don't reference nonexistent metadata
          - Return stats + list of inconsistencies found

        Idempotent: running this twice produces the same result.
        """
        report = {
            "checked_files": 0,
            "orphaned_metadata": 0,
            "orphaned_relationships": 0,
            "fixed": 0,
        }

        # Check active metadata → real files
        active_files = self.metadata.get_active(limit=1000)
        report["checked_files"] = len(active_files)

        for meta in active_files:
            canon = meta.get("canonical_path", "")
            if canon and not os.path.exists(canon):
                # File no longer exists — mark inactive
                fid = meta["file_id"]
                self.metadata.mark_inactive(fid)
                self.graph.remove_relationships_for(fid, "file")
                report["orphaned_metadata"] += 1
                report["fixed"] += 1

        # Check relationships → metadata exists
        # Get all unique file IDs from relationships
        with self._lock:
            cur = self._conn.cursor()
            cur.execute(
                """SELECT DISTINCT src_file_id FROM semantic_relationships
                   WHERE src_type = 'file'
                   UNION
                   SELECT DISTINCT dst_file_id FROM semantic_relationships
                   WHERE dst_type = 'file'"""
            )
            rel_file_ids = {row[0] for row in cur.fetchall()}

        for fid in rel_file_ids:
            meta = self.metadata.get(fid)
            if not meta or meta.get("status") == "inactive":
                # Orphaned relationship — clean up
                removed = self.graph.remove_relationships_for(fid, "file")
                report["orphaned_relationships"] += removed
                report["fixed"] += removed

        return report

    def get_stats(self) -> dict[str, Any]:
        """Get system-wide statistics."""
        stats = {
            "tracked_files_active": self.metadata.count("active"),
            "tracked_files_inactive": self.metadata.count("inactive"),
            "total_relationships": self.graph.total_count(),
            "update_count": self._update_count,
        }
        # Phase S: Thread stats
        if self._thread_engine:
            try:
                threads = self._thread_engine.list_threads(limit=100)
                stats["active_threads"] = len(threads)
            except Exception:
                stats["active_threads"] = 0
        return stats


# ═══════════════════════════════════════════════════════════════════════════
# PART 7: Background Event Handler (Consistency Layer)
# ═══════════════════════════════════════════════════════════════════════════

class SemanticEventHandler:
    """Background event-driven handler that keeps semantic layer in sync.

    Polls the event bus and applies updates to the semantic system:
      - fs.modified → track_file / handle_file_change
      - fs.deleted → handle_file_deletion
      - fs.created → track_file
      - ctx.focus_changed → record co-usage
      - workspace events → workspace membership links

    Runs in a background thread. Non-blocking. Bounded.

    Part 6.3 — Background Processing:
      Graph updates run off main thread without blocking UI or execution.

    Part 8 — Consistency Guarantees:
      Memory ↔ File sync, Graph ↔ Reality sync, Idempotency.
    """

    # Events that trigger semantic updates
    SEMANTIC_EVENTS = {
        "fs.modified",
        "fs.created",
        "fs.deleted",
        "ctx.focus_changed",
        "ctx.snapshot_created",
        "workspace.entity_added",
        "workspace.entity_removed",
    }

    def __init__(self, system: SemanticSystem, event_logger,
                 poll_interval: float = 5.0,
                 consistency_interval: float = 300.0):
        self._system = system
        self._logger = event_logger
        self._poll_interval = poll_interval
        self._consistency_interval = consistency_interval
        self._last_event_id = 0
        self._last_consistency_check = 0.0
        self._running = False
        self._thread: threading.Thread | None = None

        # Co-usage tracking window
        self._recent_files: list[str] = []
        self._recent_files_max = 10

    def start(self):
        """Start background processing thread."""
        if self._running:
            return
        self._running = True
        # Backfill up to 1000 recent events on startup to populate threads
        self._last_event_id = max(0, self._get_max_event_id() - 1000)
        self._thread = threading.Thread(
            target=self._poll_loop, daemon=True,
            name="anion-semantic-handler"
        )
        self._thread.start()

    def stop(self):
        """Stop background processing thread."""
        self._running = False
        if self._thread:
            self._thread.join(timeout=10)
            self._thread = None

    def _poll_loop(self):
        """Main polling loop. Runs until stopped."""
        while self._running:
            try:
                self._process_new_events()
            except Exception:
                pass  # Never crash the background thread

            # Periodic consistency check
            now = time.time()
            if now - self._last_consistency_check > self._consistency_interval:
                try:
                    self._system.verify_consistency()
                    self._system.cleanup()
                    self._last_consistency_check = now
                except Exception:
                    pass

            time.sleep(self._poll_interval)

    def _process_new_events(self):
        """Process events since last poll."""
        events = self._fetch_new_events()
        processed = 0

        for event in events:
            if processed >= MAX_UPDATES_PER_CYCLE:
                break

            try:
                handled = self._handle_event(event)
                if handled:
                    processed += 1
            except Exception:
                pass
            finally:
                self._last_event_id = max(self._last_event_id, event.get("id", 0))

    def _handle_event(self, event: dict) -> bool:
        """Handle a single event. Returns True if an update was made."""
        event_type = event.get("event", "")
        meta = event.get("metadata", {})
        if isinstance(meta, str):
            try:
                meta = json.loads(meta)
            except Exception:
                meta = {}

        if event_type in ("fs.modified", "fs.created"):
            path = meta.get("path", "")
            if path and FileIdentity.is_valid_path(path):
                self._system.handle_file_change(path)
                self._track_co_usage(path)
                return True

        elif event_type == "fs.deleted":
            path = meta.get("path", "")
            if path:
                self._system.handle_file_deletion(path)
                return True

        elif event_type == "ctx.focus_changed":
            path = meta.get("path", "") or meta.get("file", "")
            if path and FileIdentity.is_valid_path(path):
                self._track_co_usage(path)
                return True

        elif event_type == "workspace.entity_added":
            ws_id = meta.get("workspace_id")
            entity_id = meta.get("entity_id", "")
            entity_type = meta.get("entity_type", "file")
            if ws_id and entity_id and entity_type == "file":
                try:
                    fid = FileIdentity.file_id(entity_id)
                    self._system.graph.add_relationship(
                        fid, "file",
                        str(ws_id), "workspace",
                        "workspace_membership", 0.8
                    )
                    self._system.metadata.link_workspace(fid, int(ws_id))
                    return True
                except (ValueError, OSError):
                    pass

        elif event_type == "workspace.entity_removed":
            ws_id = meta.get("workspace_id")
            entity_id = meta.get("entity_id", "")
            if ws_id and entity_id:
                try:
                    fid = FileIdentity.file_id(entity_id)
                    self._system.metadata.unlink_workspace(fid, int(ws_id))
                    return True
                except (ValueError, OSError):
                    pass

        return False

    def _track_co_usage(self, path: str):
        """Track co-usage: files focused within a short window are related."""
        canon = ""
        try:
            canon = FileIdentity.canonical_path(path)
        except (ValueError, OSError):
            return

        # Avoid self-edges
        if canon in self._recent_files:
            return

        # Create co-usage edges with recent files
        for recent_path in self._recent_files:
            try:
                self._system.record_co_usage(canon, recent_path, 0.3)
            except Exception:
                pass

        # Maintain window
        self._recent_files.append(canon)
        if len(self._recent_files) > self._recent_files_max:
            self._recent_files.pop(0)

    def _fetch_new_events(self) -> list[dict]:
        """Fetch events since last processed ID."""
        try:
            with self._logger._lock:
                cur = self._logger._conn.cursor()
                event_filter = ",".join(f"'{e}'" for e in self.SEMANTIC_EVENTS)
                cur.execute(
                    f"""SELECT id, timestamp, source, event, metadata
                        FROM events
                        WHERE id > ? AND event IN ({event_filter})
                        ORDER BY id ASC
                        LIMIT ?""",
                    (self._last_event_id, MAX_UPDATES_PER_CYCLE)
                )
                rows = cur.fetchall()
            return [dict(r) for r in rows]
        except Exception:
            return []

    def _get_max_event_id(self) -> int:
        try:
            with self._logger._lock:
                cur = self._logger._conn.cursor()
                cur.execute("SELECT MAX(id) FROM events")
                row = cur.fetchone()
                return row[0] or 0
        except Exception:
            return 0


def main():
    print("[anion-semantic] Starting Semantic Indexer Service...")
    from anion_ct import EventLogger
    logger = EventLogger()
    system = SemanticSystem(logger._conn, logger._lock, logger)
    handler = SemanticEventHandler(system, logger)
    handler.start()

    import time
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        handler.stop()
        print("[anion-semantic] Stopping...")

if __name__ == "__main__":
    main()

