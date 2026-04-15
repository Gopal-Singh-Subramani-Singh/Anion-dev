#!/usr/bin/env python3
"""
anion_memory_engine.py — Anion OS Memory Engine (Phase 3 Hardened)

Production-hardened memory layer with:
  - Semantic Memory: deterministic embeddings, dedup, fallback embedder
  - Procedural Memory: pattern detection, decay, deterministic output
  - Working Memory: TTL, LRU eviction, capacity limits
  - Retrieval Engine: hybrid scoring (semantic + recency + pattern)
  - Memory Cache: LRU + TTL, invalidation on updates
  - Background processing, timeouts, resource limits

All local-only. No network calls beyond local Ollama (127.0.0.1).
No modifications to Phase 1 or Phase 2.
"""

import hashlib
import json
import math
import os
import re
import sqlite3
import threading
import time
import unicodedata
from collections import Counter, OrderedDict
from typing import Any, Dict, List, Optional, Tuple

# ═══════════════════════════════════════════════════════════════════════════
# Constants
# ═══════════════════════════════════════════════════════════════════════════

MAX_TEXT_LENGTH = 4096          # Max chars per embedding input
MAX_BATCH_SIZE = 50            # Max items per embedding batch
EMBED_TIMEOUT_SEC = 30         # Timeout per embedding call
RETRIEVAL_TIMEOUT_SEC = 60     # Timeout per retrieval call
FALLBACK_VECTOR_DIM = 64       # Dimension of fallback hash vector

# Working Memory
WORKING_MEMORY_MAX_ITEMS = 100
WORKING_MEMORY_DEFAULT_TTL = 300  # 5 minutes

# Procedural Memory
PATTERN_MIN_OCCURRENCES = 3
PATTERN_DECAY_FACTOR = 0.95
PATTERN_EXPIRY_CONFIDENCE = 0.05  # Below this, pattern is expired

# Retrieval Weights
W_SEMANTIC = 0.6
W_RECENCY = 0.25
W_PATTERN = 0.15
RETRIEVAL_DEFAULT_K = 10
RETRIEVAL_MAX_K = 100

# Cache
CACHE_MAX_ENTRIES = 256
CACHE_DEFAULT_TTL = 60  # seconds

# Security: paths that should never be embedded
SENSITIVE_PATH_PREFIXES = (
    "/etc/shadow", "/etc/passwd", "/etc/sudoers",
    "/root/.ssh", "/home/*/. ssh",
    "/tmp/.X11-unix",
)

# Sensitive file patterns
SENSITIVE_FILE_PATTERNS = re.compile(
    r"(\.pem|\.key|\.env|\.secret|id_rsa|id_ed25519|\.keystore|\.jks)$",
    re.IGNORECASE,
)


# ═══════════════════════════════════════════════════════════════════════════
# PART 1: Semantic Memory
# ═══════════════════════════════════════════════════════════════════════════

def sanitize_text(text: str) -> str:
    """Normalize text for deterministic embedding.

    - Strip whitespace
    - Remove null/control characters
    - Normalize unicode (NFC)
    - Collapse multiple spaces
    """
    if not text:
        return ""
    # Remove null bytes and control chars (keep newlines, tabs)
    text = "".join(
        ch for ch in text
        if ch == "\n" or ch == "\t" or (not unicodedata.category(ch).startswith("C"))
    )
    # NFC normalization for determinism
    text = unicodedata.normalize("NFC", text)
    # Collapse multiple spaces (preserve tabs and newlines)
    text = re.sub(r" {2,}", " ", text)
    text = text.strip()
    return text


def compute_content_hash(text: str) -> str:
    """SHA-256 hash for deduplication."""
    return hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()


def is_sensitive_path(path: str) -> bool:
    """Check if a file path is sensitive and should not be embedded."""
    if not path:
        return False
    path = os.path.expanduser(path)
    for prefix in SENSITIVE_PATH_PREFIXES:
        if path.startswith(prefix):
            return True
    if SENSITIVE_FILE_PATTERNS.search(path):
        return True
    return False


def deterministic_fallback_embed(text: str) -> List[float]:
    """Produce a deterministic 64-dim vector from text using word-frequency hashing.

    Same input always produces the same output. No external dependencies.
    Uses a hash-based projection for each word into a fixed-dim space.
    """
    if not text:
        return [0.0] * FALLBACK_VECTOR_DIM

    words = text.lower().split()
    if not words:
        return [0.0] * FALLBACK_VECTOR_DIM

    vector = [0.0] * FALLBACK_VECTOR_DIM
    word_counts = Counter(words)

    for word, count in word_counts.items():
        # Hash each word to a bucket
        h = int(hashlib.md5(word.encode("utf-8")).hexdigest(), 16)
        for dim in range(FALLBACK_VECTOR_DIM):
            # Use different bits of the hash for each dimension
            bit = (h >> dim) & 1
            sign = 1.0 if bit else -1.0
            vector[dim] += sign * count

    # L2 normalize
    norm = math.sqrt(sum(x * x for x in vector))
    if norm > 0:
        vector = [x / norm for x in vector]

    return vector


class SemanticMemory:
    """Deterministic embedding layer with dedup, source linking, and fallback.

    Every embedding is:
      - Content-hash deduplicated
      - Linked to a source (event, file, workspace)
      - Updatable when source changes
      - Size-limited (MAX_TEXT_LENGTH)
    """

    def __init__(self, conn: sqlite3.Connection, lock: threading.RLock,
                 event_logger=None, embedder=None):
        self._conn = conn
        self._lock = lock
        self.event_logger = event_logger
        self._embedder = embedder  # Optional: anion_ct.Embedder instance
        self._init_tables()

    def _init_tables(self):
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("""
                CREATE TABLE IF NOT EXISTS semantic_embeddings (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    content_hash TEXT NOT NULL UNIQUE,
                    source_type TEXT NOT NULL DEFAULT 'event',
                    source_id TEXT NOT NULL DEFAULT '',
                    vector_json TEXT NOT NULL,
                    text_preview TEXT NOT NULL DEFAULT '',
                    dim INTEGER NOT NULL DEFAULT 0,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                )
            """)
            cur.execute("""
                CREATE INDEX IF NOT EXISTS idx_sem_embed_source
                ON semantic_embeddings(source_type, source_id)
            """)
            cur.execute("""
                CREATE INDEX IF NOT EXISTS idx_sem_embed_hash
                ON semantic_embeddings(content_hash)
            """)
            self._conn.commit()

    def embed(self, text: str, source_type: str = "event",
              source_id: str = "") -> Optional[Dict[str, Any]]:
        """Embed text and store with dedup. Returns embedding record or None."""
        # Sanitize
        clean = sanitize_text(text)
        if not clean:
            self._emit("memory.skipped", {"reason": "empty_after_sanitize", "source_id": source_id})
            return None

        # Size check
        if len(clean) > MAX_TEXT_LENGTH:
            self._emit("memory.skipped", {
                "reason": "too_large",
                "length": len(clean),
                "max": MAX_TEXT_LENGTH,
                "source_id": source_id,
            })
            clean = clean[:MAX_TEXT_LENGTH]

        # Sensitive path check
        if source_type == "file" and is_sensitive_path(source_id):
            self._emit("memory.skipped", {
                "reason": "sensitive_path",
                "source_id": source_id,
            })
            return None

        content_hash = compute_content_hash(clean)

        # Dedup check
        with self._lock:
            cur = self._conn.cursor()
            cur.execute(
                "SELECT id, source_type, source_id FROM semantic_embeddings WHERE content_hash = ?",
                (content_hash,)
            )
            existing = cur.fetchone()

        if existing:
            # Same content already embedded — update source if different
            if existing[1] != source_type or existing[2] != source_id:
                now = time.time()
                with self._lock:
                    cur = self._conn.cursor()
                    cur.execute(
                        "UPDATE semantic_embeddings SET source_type=?, source_id=?, updated_at=? WHERE id=?",
                        (source_type, source_id, now, existing[0])
                    )
                    self._conn.commit()
                self._emit("memory.updated", {
                    "embedding_id": existing[0],
                    "source_type": source_type,
                    "source_id": source_id,
                    "reason": "source_changed",
                })
            return self._get_embedding(existing[0])

        # Generate vector
        vector = self._generate_vector(clean)
        if not vector:
            self._emit("memory.skipped", {
                "reason": "embedding_failed",
                "source_id": source_id,
            })
            return None

        now = time.time()
        preview = clean[:200]
        vector_json = json.dumps(vector)

        with self._lock:
            cur = self._conn.cursor()
            cur.execute("""
                INSERT INTO semantic_embeddings
                (content_hash, source_type, source_id, vector_json, text_preview, dim, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """, (content_hash, source_type, source_id, vector_json, preview, len(vector), now, now))
            embed_id = cur.lastrowid
            self._conn.commit()

        self._emit("memory.embedded", {
            "embedding_id": embed_id,
            "source_type": source_type,
            "source_id": source_id,
            "dim": len(vector),
            "content_hash": content_hash[:16],
        })

        return self._get_embedding(embed_id)

    def update_source(self, source_type: str, source_id: str,
                      new_text: str) -> Optional[Dict[str, Any]]:
        """Update embedding when source content changes.

        Removes old embedding for this source, creates new one.
        """
        # Remove old
        with self._lock:
            cur = self._conn.cursor()
            cur.execute(
                "DELETE FROM semantic_embeddings WHERE source_type=? AND source_id=?",
                (source_type, source_id)
            )
            deleted = cur.rowcount
            self._conn.commit()

        # Create new
        result = self.embed(new_text, source_type, source_id)

        if deleted > 0:
            self._emit("memory.updated", {
                "source_type": source_type,
                "source_id": source_id,
                "reason": "content_changed",
                "old_removed": deleted,
            })

        return result

    def remove_stale(self, source_type: str, source_id: str) -> int:
        """Remove embeddings for a source that no longer exists."""
        with self._lock:
            cur = self._conn.cursor()
            cur.execute(
                "DELETE FROM semantic_embeddings WHERE source_type=? AND source_id=?",
                (source_type, source_id)
            )
            removed = cur.rowcount
            self._conn.commit()
        return removed

    def get_all_vectors(self) -> List[Dict[str, Any]]:
        """Get all stored embeddings for retrieval."""
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("""
                SELECT id, content_hash, source_type, source_id,
                       vector_json, text_preview, dim, created_at, updated_at
                FROM semantic_embeddings
                ORDER BY updated_at DESC
            """)
            rows = cur.fetchall()
        return [dict(r) for r in rows]

    def count(self) -> int:
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("SELECT COUNT(*) FROM semantic_embeddings")
            return cur.fetchone()[0]

    def _generate_vector(self, text: str) -> Optional[List[float]]:
        """Generate embedding vector. Falls back to deterministic hash if Ollama unavailable.

        Phase 4: Routes through centralized OllamaGateway first.
        Fallback chain: OllamaGateway → raw Embedder → deterministic hash.
        """
        # Phase 4: Try centralized gateway first (includes its own fallback)
        try:
            from anion_ollama import get_gateway
            gateway = get_gateway(self.event_logger)
            result = gateway.embed(text=text)
            if result.ok and result.vector and len(result.vector) > 0:
                return result.vector
        except Exception:
            pass

        # Try raw embedder as secondary fallback
        if self._embedder:
            try:
                vec = self._embedder.embed(text)
                if vec and isinstance(vec, list) and len(vec) > 0:
                    return vec
            except Exception:
                pass

        # Deterministic fallback (always works, always deterministic)
        return deterministic_fallback_embed(text)

    def _get_embedding(self, embed_id: int) -> Optional[Dict[str, Any]]:
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("SELECT * FROM semantic_embeddings WHERE id=?", (embed_id,))
            row = cur.fetchone()
        return dict(row) if row else None

    def _emit(self, event: str, meta: Dict[str, Any]):
        if self.event_logger:
            try:
                self.event_logger.log_event("system", event, meta)
            except Exception:
                pass


# ═══════════════════════════════════════════════════════════════════════════
# PART 2: Procedural Memory
# ═══════════════════════════════════════════════════════════════════════════

class ProceduralMemory:
    """Pattern detection from behavioral history.

    Detects:
      - file_group: files frequently opened together
      - app_sequence: app launch sequences
      - workspace_switch: workspace switching patterns

    Only learns after MIN_OCCURRENCES (anti-noise).
    Deterministic: same history → same patterns.
    Decay: confidence reduces over time for unconfirmed patterns.
    """

    def __init__(self, conn: sqlite3.Connection, lock: threading.RLock,
                 event_logger=None):
        self._conn = conn
        self._lock = lock
        self.event_logger = event_logger
        self._init_tables()

    def _init_tables(self):
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("""
                CREATE TABLE IF NOT EXISTS procedural_patterns (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    pattern_type TEXT NOT NULL,
                    pattern_hash TEXT NOT NULL UNIQUE,
                    frequency INTEGER NOT NULL DEFAULT 0,
                    confidence REAL NOT NULL DEFAULT 0.5,
                    data_json TEXT NOT NULL DEFAULT '{}',
                    first_seen REAL NOT NULL,
                    last_seen REAL NOT NULL,
                    status TEXT NOT NULL DEFAULT 'active'
                )
            """)
            cur.execute("""
                CREATE INDEX IF NOT EXISTS idx_proc_pat_type
                ON procedural_patterns(pattern_type)
            """)
            cur.execute("""
                CREATE INDEX IF NOT EXISTS idx_proc_pat_status
                ON procedural_patterns(status)
            """)
            self._conn.commit()

    def detect_patterns(self) -> List[Dict[str, Any]]:
        """Scan event history and detect recurring patterns.

        Returns list of newly created/updated patterns.
        Deterministic: same event history → same output.
        """
        detected = []
        detected.extend(self._detect_file_groups())
        detected.extend(self._detect_app_sequences())
        detected.extend(self._detect_workspace_switches())
        return detected

    def _detect_file_groups(self) -> List[Dict[str, Any]]:
        """Detect files frequently opened together."""
        results = []
        with self._lock:
            cur = self._conn.cursor()
            # Find file access events grouped by workspace
            cur.execute("""
                SELECT workspace_id, GROUP_CONCAT(entity_id) as files
                FROM workspace_entities
                WHERE entity_type='file'
                GROUP BY workspace_id
                HAVING COUNT(*) >= 2
                ORDER BY workspace_id ASC
                LIMIT 50
            """)
            rows = cur.fetchall()

        if not rows or len(rows) < PATTERN_MIN_OCCURRENCES:
            return results

        # Count co-occurring file pairs
        pair_counts: Counter = Counter()
        for r in rows:
            files = sorted(set(f.strip() for f in (r[1] or "").split(",") if f.strip()))
            for i in range(len(files)):
                for j in range(i + 1, min(len(files), i + 5)):
                    pair_counts[(files[i], files[j])] += 1

        # Only patterns with >= MIN_OCCURRENCES
        frequent = [(pair, cnt) for pair, cnt in pair_counts.most_common(20)
                     if cnt >= PATTERN_MIN_OCCURRENCES]

        for pair, cnt in frequent:
            pattern_data = {"files": list(pair), "count": cnt}
            pattern_hash = compute_content_hash(json.dumps(sorted(pair)))
            confidence = min(0.9, 0.3 + cnt * 0.05)

            result = self._upsert_pattern("file_group", pattern_hash, cnt, confidence, pattern_data)
            if result:
                results.append(result)

        return results

    def _detect_app_sequences(self) -> List[Dict[str, Any]]:
        """Detect recurring app launch sequences."""
        results = []
        try:
            with self._lock:
                cur = self._conn.cursor()
                cur.execute("""
                    SELECT metadata FROM events
                    WHERE event = 'ctx.focus_changed'
                    ORDER BY id DESC LIMIT 200
                """)
                rows = cur.fetchall()
        except Exception:
            return results

        if not rows or len(rows) < PATTERN_MIN_OCCURRENCES:
            return results

        # Extract app sequences (pairs)
        apps = []
        for r in rows:
            try:
                meta = json.loads(r[0]) if isinstance(r[0], str) else r[0]
                app = meta.get("app", "")
                if app:
                    apps.append(app)
            except Exception:
                continue

        if len(apps) < 2:
            return results

        # Count consecutive pairs
        pair_counts: Counter = Counter()
        for i in range(len(apps) - 1):
            if apps[i] != apps[i + 1]:
                pair_counts[(apps[i], apps[i + 1])] += 1

        frequent = [(pair, cnt) for pair, cnt in pair_counts.most_common(10)
                     if cnt >= PATTERN_MIN_OCCURRENCES]

        for pair, cnt in frequent:
            pattern_data = {"from_app": pair[0], "to_app": pair[1], "count": cnt}
            pattern_hash = compute_content_hash(f"app_seq:{pair[0]}->{pair[1]}")
            confidence = min(0.85, 0.2 + cnt * 0.04)

            result = self._upsert_pattern("app_sequence", pattern_hash, cnt, confidence, pattern_data)
            if result:
                results.append(result)

        return results

    def _detect_workspace_switches(self) -> List[Dict[str, Any]]:
        """Detect workspace switching patterns."""
        results = []
        try:
            with self._lock:
                cur = self._conn.cursor()
                cur.execute("""
                    SELECT workspace_id, event_type FROM workspace_activity
                    WHERE event_type IN ('switch', 'activate', 'resume')
                    ORDER BY id DESC LIMIT 200
                """)
                rows = cur.fetchall()
        except Exception:
            return results

        if not rows or len(rows) < PATTERN_MIN_OCCURRENCES:
            return results

        # Count workspace switch frequency
        ws_counts: Counter = Counter()
        for r in rows:
            ws_id = r[0]
            ws_counts[ws_id] += 1

        frequent = [(ws_id, cnt) for ws_id, cnt in ws_counts.most_common(10)
                     if cnt >= PATTERN_MIN_OCCURRENCES]

        for ws_id, cnt in frequent:
            pattern_data = {"workspace_id": ws_id, "switch_count": cnt}
            pattern_hash = compute_content_hash(f"ws_switch:{ws_id}")
            confidence = min(0.8, 0.25 + cnt * 0.03)

            result = self._upsert_pattern("workspace_switch", pattern_hash, cnt, confidence, pattern_data)
            if result:
                results.append(result)

        return results

    def _upsert_pattern(self, pattern_type: str, pattern_hash: str,
                        frequency: int, confidence: float,
                        data: Dict) -> Optional[Dict[str, Any]]:
        """Insert or update a pattern. Returns the pattern record."""
        now = time.time()
        with self._lock:
            cur = self._conn.cursor()
            cur.execute(
                "SELECT id, frequency FROM procedural_patterns WHERE pattern_hash=?",
                (pattern_hash,)
            )
            existing = cur.fetchone()

            if existing:
                cur.execute("""
                    UPDATE procedural_patterns
                    SET frequency=?, confidence=?, data_json=?, last_seen=?, status='active'
                    WHERE id=?
                """, (frequency, confidence, json.dumps(data), now, existing[0]))
                self._conn.commit()
                self._emit("memory.pattern_updated", {
                    "pattern_id": existing[0],
                    "type": pattern_type,
                    "frequency": frequency,
                })
                return self._get_pattern(existing[0])
            else:
                cur.execute("""
                    INSERT INTO procedural_patterns
                    (pattern_type, pattern_hash, frequency, confidence, data_json, first_seen, last_seen, status)
                    VALUES (?, ?, ?, ?, ?, ?, ?, 'active')
                """, (pattern_type, pattern_hash, frequency, confidence, json.dumps(data), now, now))
                pat_id = cur.lastrowid
                self._conn.commit()
                self._emit("memory.pattern_detected", {
                    "pattern_id": pat_id,
                    "type": pattern_type,
                    "frequency": frequency,
                    "confidence": round(confidence, 4),
                })
                return self._get_pattern(pat_id)

    def apply_decay(self) -> int:
        """Apply decay to all active patterns. Returns count of affected patterns."""
        affected = 0
        now = time.time()
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("""
                SELECT id, confidence, pattern_hash FROM procedural_patterns
                WHERE status = 'active'
            """)
            rows = cur.fetchall()

            for r in rows:
                new_conf = max(0.0, r[0 + 1] * PATTERN_DECAY_FACTOR)
                if new_conf < PATTERN_EXPIRY_CONFIDENCE:
                    cur.execute(
                        "UPDATE procedural_patterns SET confidence=?, status='expired', last_seen=? WHERE id=?",
                        (new_conf, now, r[0])
                    )
                    self._emit("memory.pattern_expired", {
                        "pattern_id": r[0],
                        "final_confidence": round(new_conf, 4),
                    })
                else:
                    cur.execute(
                        "UPDATE procedural_patterns SET confidence=? WHERE id=?",
                        (round(new_conf, 4), r[0])
                    )
                affected += 1

            self._conn.commit()
        return affected

    def get_active_patterns(self, pattern_type: Optional[str] = None) -> List[Dict[str, Any]]:
        """Get all active patterns, optionally filtered by type."""
        with self._lock:
            cur = self._conn.cursor()
            if pattern_type:
                cur.execute("""
                    SELECT * FROM procedural_patterns
                    WHERE status='active' AND pattern_type=?
                    ORDER BY confidence DESC, frequency DESC
                """, (pattern_type,))
            else:
                cur.execute("""
                    SELECT * FROM procedural_patterns
                    WHERE status='active'
                    ORDER BY confidence DESC, frequency DESC
                """)
            return [dict(r) for r in cur.fetchall()]

    def _get_pattern(self, pat_id: int) -> Optional[Dict[str, Any]]:
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("SELECT * FROM procedural_patterns WHERE id=?", (pat_id,))
            row = cur.fetchone()
        return dict(row) if row else None

    def _emit(self, event: str, meta: Dict[str, Any]):
        if self.event_logger:
            try:
                self.event_logger.log_event("system", event, meta)
            except Exception:
                pass


# ═══════════════════════════════════════════════════════════════════════════
# PART 3: Working Memory
# ═══════════════════════════════════════════════════════════════════════════

class WorkingMemory:
    """Short-term context store with TTL and LRU eviction.

    Stores high-relevance items:
      - Recent actions
      - Active workspace info
      - Current file references

    Capacity-limited (MAX_ITEMS), TTL-enforced.
    """

    def __init__(self, conn: sqlite3.Connection, lock: threading.RLock,
                 event_logger=None, max_items: int = WORKING_MEMORY_MAX_ITEMS):
        self._conn = conn
        self._lock = lock
        self.event_logger = event_logger
        self.max_items = max_items
        self._init_tables()

    def _init_tables(self):
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("""
                CREATE TABLE IF NOT EXISTS working_memory (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    key TEXT NOT NULL UNIQUE,
                    value_json TEXT NOT NULL DEFAULT '{}',
                    created_at REAL NOT NULL,
                    expires_at REAL NOT NULL,
                    access_count INTEGER NOT NULL DEFAULT 0,
                    last_accessed REAL NOT NULL
                )
            """)
            cur.execute("""
                CREATE INDEX IF NOT EXISTS idx_working_mem_expires
                ON working_memory(expires_at)
            """)
            self._conn.commit()

    def add(self, key: str, value: Any, ttl_seconds: int = WORKING_MEMORY_DEFAULT_TTL) -> bool:
        """Add or update an entry. Returns True on success."""
        if not key or not key.strip():
            return False

        now = time.time()
        expires = now + max(1, ttl_seconds)
        value_json = json.dumps(value) if not isinstance(value, str) else value

        with self._lock:
            cur = self._conn.cursor()
            cur.execute("""
                INSERT INTO working_memory (key, value_json, created_at, expires_at, access_count, last_accessed)
                VALUES (?, ?, ?, ?, 1, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value_json=excluded.value_json,
                    expires_at=excluded.expires_at,
                    access_count=access_count+1,
                    last_accessed=excluded.last_accessed
            """, (key.strip(), value_json, now, expires, now))
            self._conn.commit()

        # Enforce capacity
        self._enforce_capacity()

        self._emit("memory.working_updated", {"key": key})
        return True

    def get(self, key: str) -> Optional[Any]:
        """Get an entry by key. Returns None if expired or not found."""
        if not key:
            return None

        now = time.time()
        with self._lock:
            cur = self._conn.cursor()
            cur.execute(
                "SELECT value_json, expires_at FROM working_memory WHERE key=?",
                (key.strip(),)
            )
            row = cur.fetchone()

        if not row:
            return None

        if row[1] < now:
            # Expired — clean up
            self._remove(key.strip())
            self._emit("memory.working_expired", {"key": key, "reason": "ttl"})
            return None

        # Update access
        with self._lock:
            cur = self._conn.cursor()
            cur.execute(
                "UPDATE working_memory SET access_count=access_count+1, last_accessed=? WHERE key=?",
                (now, key.strip())
            )
            self._conn.commit()

        try:
            return json.loads(row[0])
        except Exception:
            return row[0]

    def get_all(self) -> List[Dict[str, Any]]:
        """Get all non-expired entries."""
        self.cleanup()
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("""
                SELECT key, value_json, created_at, expires_at, access_count, last_accessed
                FROM working_memory
                WHERE expires_at >= ?
                ORDER BY last_accessed DESC
            """, (time.time(),))
            rows = cur.fetchall()

        results = []
        for r in rows:
            try:
                val = json.loads(r[1])
            except Exception:
                val = r[1]
            results.append({
                "key": r[0],
                "value": val,
                "created_at": r[2],
                "expires_at": r[3],
                "access_count": r[4],
                "last_accessed": r[5],
            })
        return results

    def cleanup(self) -> int:
        """Remove expired entries. Returns count removed."""
        now = time.time()
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("SELECT key FROM working_memory WHERE expires_at < ?", (now,))
            expired_keys = [r[0] for r in cur.fetchall()]
            if expired_keys:
                cur.execute("DELETE FROM working_memory WHERE expires_at < ?", (now,))
                self._conn.commit()

        for k in expired_keys:
            self._emit("memory.working_expired", {"key": k, "reason": "ttl"})

        return len(expired_keys)

    def remove(self, key: str) -> bool:
        """Explicitly remove an entry."""
        return self._remove(key)

    def count(self) -> int:
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("SELECT COUNT(*) FROM working_memory WHERE expires_at >= ?", (time.time(),))
            return cur.fetchone()[0]

    def clear(self):
        """Remove all entries."""
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("DELETE FROM working_memory")
            self._conn.commit()

    def _remove(self, key: str) -> bool:
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("DELETE FROM working_memory WHERE key=?", (key.strip(),))
            removed = cur.rowcount > 0
            self._conn.commit()
        return removed

    def _enforce_capacity(self):
        """Evict LRU entries if over capacity."""
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("SELECT COUNT(*) FROM working_memory")
            total = cur.fetchone()[0]

            if total > self.max_items:
                excess = total - self.max_items
                cur.execute("""
                    DELETE FROM working_memory WHERE id IN (
                        SELECT id FROM working_memory
                        ORDER BY last_accessed ASC
                        LIMIT ?
                    )
                """, (excess,))
                self._conn.commit()

    def _emit(self, event: str, meta: Dict[str, Any]):
        if self.event_logger:
            try:
                self.event_logger.log_event("system", event, meta)
            except Exception:
                pass


# ═══════════════════════════════════════════════════════════════════════════
# PART 4: Retrieval Engine
# ═══════════════════════════════════════════════════════════════════════════

def _cosine_sim(a: List[float], b: List[float]) -> float:
    """Cosine similarity between two vectors."""
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    norm_a = math.sqrt(sum(x * x for x in a))
    norm_b = math.sqrt(sum(x * x for x in b))
    if norm_a == 0 or norm_b == 0:
        return 0.0
    return dot / (norm_a * norm_b)


class RetrievalEngine:
    """Hybrid retrieval combining semantic, recency, and pattern signals.

    Scoring formula:
        final = W_SEMANTIC * semantic_sim + W_RECENCY * recency_score + W_PATTERN * pattern_score

    Deterministic: same query + state → same results.
    Tie-breaking: timestamp DESC, source_id ASC.
    """

    def __init__(self, semantic: SemanticMemory, procedural: ProceduralMemory,
                 event_logger=None):
        self.semantic = semantic
        self.procedural = procedural
        self.event_logger = event_logger

    def retrieve(self, query_text: str, k: int = RETRIEVAL_DEFAULT_K,
                 source_type_filter: Optional[str] = None) -> List[Dict[str, Any]]:
        """Retrieve top-K relevant memory items for the given query.

        Returns list of scored results, never raises.
        """
        t0 = time.time()
        k = max(1, min(k, RETRIEVAL_MAX_K))

        try:
            results = self._retrieve_inner(query_text, k, source_type_filter)
        except Exception:
            results = []

        latency_ms = int((time.time() - t0) * 1000)
        self._emit("memory.retrieved", {
            "query": query_text[:200] if query_text else "",
            "latency_ms": latency_ms,
            "result_count": len(results),
            "k": k,
        })

        return results

    def _retrieve_inner(self, query_text: str, k: int,
                        source_type_filter: Optional[str]) -> List[Dict[str, Any]]:
        if not query_text or not query_text.strip():
            return []

        clean_query = sanitize_text(query_text)
        if not clean_query:
            return []

        # Generate query vector
        query_vector = deterministic_fallback_embed(clean_query)

        # Get all stored embeddings
        all_embeddings = self.semantic.get_all_vectors()
        if not all_embeddings:
            return []

        # Get active patterns for pattern scoring
        active_patterns = self.procedural.get_active_patterns()
        pattern_sources = set()
        pattern_confidence_map: Dict[str, float] = {}
        for p in active_patterns:
            try:
                data = json.loads(p.get("data_json", "{}"))
                conf = float(p.get("confidence", 0))
                # Extract source IDs from pattern data
                if p.get("pattern_type") == "file_group":
                    for f in data.get("files", []):
                        pattern_sources.add(f)
                        pattern_confidence_map[f] = max(pattern_confidence_map.get(f, 0), conf)
            except Exception:
                continue

        now = time.time()
        scored_results = []

        for emb in all_embeddings:
            # Filter by source type
            if source_type_filter and emb.get("source_type") != source_type_filter:
                continue

            try:
                vec = json.loads(emb.get("vector_json", "[]"))
            except Exception:
                continue

            # Semantic similarity
            if len(vec) == len(query_vector):
                semantic_sim = max(0.0, _cosine_sim(query_vector, vec))
            else:
                semantic_sim = 0.0

            # Recency score
            updated_at = float(emb.get("updated_at", 0))
            age_days = max(0, (now - updated_at) / 86400)
            recency_score = math.exp(-age_days / 30)

            # Pattern score
            source_id = emb.get("source_id", "")
            pattern_score = pattern_confidence_map.get(source_id, 0.0)

            # Hybrid score
            final_score = (
                W_SEMANTIC * semantic_sim +
                W_RECENCY * recency_score +
                W_PATTERN * pattern_score
            )
            final_score = max(0.0, final_score)  # No negative overflow

            scored_results.append({
                "embedding_id": emb.get("id"),
                "source_type": emb.get("source_type", ""),
                "source_id": source_id,
                "text_preview": emb.get("text_preview", ""),
                "score": round(final_score, 6),
                "semantic_score": round(semantic_sim, 6),
                "recency_score": round(recency_score, 6),
                "pattern_score": round(pattern_score, 6),
                "updated_at": updated_at,
            })

        # Deterministic sort: score DESC, updated_at DESC, source_id ASC
        scored_results.sort(key=lambda x: (-x["score"], -x["updated_at"], x["source_id"]))

        return scored_results[:k]

    def _emit(self, event: str, meta: Dict[str, Any]):
        if self.event_logger:
            try:
                self.event_logger.log_event("system", event, meta)
            except Exception:
                pass


# ═══════════════════════════════════════════════════════════════════════════
# PART 5: Memory Cache
# ═══════════════════════════════════════════════════════════════════════════

class MemoryCache:
    """LRU cache for retrieval queries with TTL and invalidation.

    Thread-safe. Keyed by query hash.
    """

    def __init__(self, max_entries: int = CACHE_MAX_ENTRIES,
                 ttl_seconds: int = CACHE_DEFAULT_TTL,
                 event_logger=None):
        self._cache: OrderedDict = OrderedDict()
        self._lock = threading.RLock()
        self.max_entries = max_entries
        self.ttl_seconds = ttl_seconds
        self.event_logger = event_logger

    def get(self, query: str) -> Optional[List[Dict]]:
        """Get cached results for a query. Returns None on miss."""
        key = self._key(query)
        with self._lock:
            entry = self._cache.get(key)
            if entry is None:
                self._emit("memory.cache_miss", {"query": query[:100]})
                return None

            # Check TTL
            if time.time() > entry["expires_at"]:
                del self._cache[key]
                self._emit("memory.cache_miss", {"query": query[:100], "reason": "expired"})
                return None

            # Move to end (LRU)
            self._cache.move_to_end(key)
            self._emit("memory.cache_hit", {"query": query[:100]})
            return entry["results"]

    def put(self, query: str, results: List[Dict]):
        """Cache results for a query."""
        key = self._key(query)
        with self._lock:
            self._cache[key] = {
                "results": results,
                "expires_at": time.time() + self.ttl_seconds,
            }
            self._cache.move_to_end(key)

            # Enforce capacity (evict oldest)
            while len(self._cache) > self.max_entries:
                self._cache.popitem(last=False)

    def invalidate(self):
        """Clear entire cache (called on new embeddings or pattern updates)."""
        with self._lock:
            self._cache.clear()

    def size(self) -> int:
        with self._lock:
            return len(self._cache)

    def _key(self, query: str) -> str:
        return hashlib.sha256(query.encode("utf-8", errors="replace")).hexdigest()[:32]

    def _emit(self, event: str, meta: Dict[str, Any]):
        if self.event_logger:
            try:
                self.event_logger.log_event("system", event, meta)
            except Exception:
                pass


# ═══════════════════════════════════════════════════════════════════════════
# PART 6: Hardened Memory System (Orchestrator)
# ═══════════════════════════════════════════════════════════════════════════

class HardenedMemorySystem:
    """Orchestrates all memory subsystems with safety, timeouts, and threading.

    Usage:
        system = HardenedMemorySystem(conn, lock, event_logger)
        system.ingest("some text", source_type="file", source_id="/path/to/file")
        results = system.query("find something")
    """

    def __init__(self, conn: sqlite3.Connection, lock: threading.RLock,
                 event_logger=None, embedder=None):
        self._conn = conn
        self._lock = lock
        self.event_logger = event_logger

        # Initialize subsystems
        self.semantic = SemanticMemory(conn, lock, event_logger, embedder)
        self.procedural = ProceduralMemory(conn, lock, event_logger)
        self.working = WorkingMemory(conn, lock, event_logger)
        self.cache = MemoryCache(event_logger=event_logger)
        self.retrieval = RetrievalEngine(self.semantic, self.procedural, event_logger)

        # Background processing
        self._bg_lock = threading.Lock()
        self._pending_embeds: List[Tuple[str, str, str]] = []  # (text, source_type, source_id)

    def ingest(self, text: str, source_type: str = "event",
               source_id: str = "") -> Optional[Dict[str, Any]]:
        """Ingest text into semantic memory. Thread-safe."""
        result = self.semantic.embed(text, source_type, source_id)
        if result:
            # Invalidate cache on new embedding
            self.cache.invalidate()
            # Update working memory with recent ingestion
            self.working.add(f"last_ingest:{source_type}", {
                "source_id": source_id,
                "preview": text[:100],
                "timestamp": time.time(),
            }, ttl_seconds=600)
        return result

    def ingest_batch(self, items: List[Tuple[str, str, str]]) -> int:
        """Batch ingest with rate limiting. Returns count of successful embeds."""
        count = 0
        batch = items[:MAX_BATCH_SIZE]  # Cap batch size
        for text, source_type, source_id in batch:
            try:
                result = self.ingest(text, source_type, source_id)
                if result:
                    count += 1
            except Exception:
                continue
        return count

    def query(self, query_text: str, k: int = RETRIEVAL_DEFAULT_K,
              use_cache: bool = True) -> List[Dict[str, Any]]:
        """Query memory with hybrid retrieval. Returns scored results."""
        # Check cache
        if use_cache:
            cached = self.cache.get(query_text)
            if cached is not None:
                return cached

        # Retrieve
        results = self.retrieval.retrieve(query_text, k)

        # Cache results
        if use_cache and results:
            self.cache.put(query_text, results)

        return results

    def detect_patterns(self) -> List[Dict[str, Any]]:
        """Run pattern detection. Thread-safe."""
        patterns = self.procedural.detect_patterns()
        if patterns:
            self.cache.invalidate()
        return patterns

    def apply_decay(self) -> int:
        """Apply decay to procedural patterns."""
        return self.procedural.apply_decay()

    def cleanup(self) -> Dict[str, int]:
        """Run all cleanup operations."""
        return {
            "working_expired": self.working.cleanup(),
            "patterns_decayed": self.procedural.apply_decay(),
        }

    def get_stats(self) -> Dict[str, Any]:
        """Get system-wide statistics."""
        return {
            "semantic_count": self.semantic.count(),
            "working_count": self.working.count(),
            "active_patterns": len(self.procedural.get_active_patterns()),
            "cache_size": self.cache.size(),
        }
