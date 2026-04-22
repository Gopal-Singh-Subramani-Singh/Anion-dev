#!/usr/bin/env python3
"""
assistant/retrieval.py — Phase A: Lightweight Retrieval Layer

Local lightweight retrieval using nomic-embed-text embeddings.
Stores compact meaningful memory units and retrieves relevant ones
for greetings, prompts, nudges, and suggestions.
"""

import hashlib
import json
import logging
import math
import os
import sqlite3
import threading
import time
import uuid
from typing import Any, Dict, List, Optional

logger = logging.getLogger("anion-retrieval")

DB_PATH = os.path.expanduser("~/.anion/memory_items.db")
FALLBACK_DIM = 64


def _ensure_db(db_path: str = DB_PATH) -> sqlite3.Connection:
    os.makedirs(os.path.dirname(db_path), exist_ok=True)
    conn = sqlite3.connect(db_path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("""CREATE TABLE IF NOT EXISTS memory_items(
        id TEXT PRIMARY KEY,
        kind TEXT NOT NULL,
        workspace TEXT,
        timestamp DATETIME NOT NULL,
        text TEXT NOT NULL,
        embedding BLOB NOT NULL,
        metadata_json TEXT,
        text_hash TEXT
    )""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_mi_kind ON memory_items(kind)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_mi_ws ON memory_items(workspace)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_mi_hash ON memory_items(text_hash)")
    conn.commit()
    return conn


class MemoryRetrieval:
    """Lightweight local retrieval layer using nomic-embed-text."""

    def __init__(self, gateway=None, db_path: str = DB_PATH):
        self._gateway = gateway
        self._db_path = db_path
        self._conn: Optional[sqlite3.Connection] = None
        self._lock = threading.RLock()

    def _get_conn(self) -> sqlite3.Connection:
        if self._conn is None:
            self._conn = _ensure_db(self._db_path)
        return self._conn

    def embed_text(self, text: str) -> List[float]:
        """Generate embedding using nomic-embed-text via gateway."""
        if self._gateway:
            try:
                result = self._gateway.embed(text=text, timeout=5.0)
                if result.ok and result.vector:
                    return result.vector
            except Exception as e:
                logger.warning(f"Embed failed, using fallback: {e}")
        return _deterministic_embed(text)

    def store_memory_item(self, kind: str, text: str,
                          workspace: Optional[str] = None,
                          metadata: Optional[Dict] = None) -> str:
        """Embed and persist a memory item. Skips if unchanged."""
        text = (text or "").strip()
        if not text:
            return ""
        text_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()[:32]

        with self._lock:
            conn = self._get_conn()
            cur = conn.cursor()
            cur.execute("SELECT id FROM memory_items WHERE text_hash = ? AND kind = ?",
                        (text_hash, kind))
            existing = cur.fetchone()
            if existing:
                return existing["id"]

            embedding = self.embed_text(text)
            item_id = str(uuid.uuid4())
            ts = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

            cur.execute(
                """INSERT INTO memory_items(id, kind, workspace, timestamp, text,
                   embedding, metadata_json, text_hash) VALUES(?,?,?,?,?,?,?,?)""",
                (item_id, kind, workspace, ts, text,
                 json.dumps(embedding), json.dumps(metadata or {}), text_hash)
            )
            conn.commit()
        return item_id

    def retrieve_relevant_memories(self, query_text: str,
                                   workspace: Optional[str] = None,
                                   limit: int = 5) -> List[Dict]:
        """Return top relevant memory items using cosine similarity."""
        if not query_text:
            return []

        query_vec = self.embed_text(query_text)

        with self._lock:
            conn = self._get_conn()
            cur = conn.cursor()
            if workspace:
                cur.execute("SELECT * FROM memory_items WHERE workspace = ? OR workspace IS NULL",
                            (workspace,))
            else:
                cur.execute("SELECT * FROM memory_items")
            rows = cur.fetchall()

        if not rows:
            return []

        scored = []
        for row in rows:
            try:
                stored_vec = json.loads(row["embedding"])
                sim = _cosine_similarity(query_vec, stored_vec)
                # Workspace match boost
                if workspace and row["workspace"] == workspace:
                    sim += 0.1
                # Recency boost (slight)
                scored.append((sim, dict(row)))
            except Exception:
                continue

        scored.sort(key=lambda x: x[0], reverse=True)
        results = []
        for sim, item in scored[:limit]:
            item.pop("embedding", None)
            item["similarity"] = round(sim, 4)
            results.append(item)
        return results

    def build_retrieval_context(self, user_input: str,
                                current_context: Dict) -> Dict:
        """Build retrieval query and return relevant memories."""
        parts = []
        if user_input:
            parts.append(user_input)
        ws = current_context.get("workspace") or current_context.get("workspace_name", "")
        if ws:
            parts.append(f"workspace: {ws}")
        files = current_context.get("recent_files", [])
        if files:
            names = []
            for f in files[:3]:
                n = f.get("path") if isinstance(f, dict) else str(f)
                if n:
                    names.append(n.rsplit("/", 1)[-1] if "/" in n else n)
            if names:
                parts.append(f"files: {', '.join(names)}")

        query = " ".join(parts)
        memories = self.retrieve_relevant_memories(query, workspace=ws, limit=5)
        return {"query": query, "memories": memories}

    def close(self):
        with self._lock:
            if self._conn:
                self._conn.close()
                self._conn = None


def _deterministic_embed(text: str) -> List[float]:
    """Deterministic fallback embedding (hash-based, 64-dim)."""
    if not text:
        return [0.0] * FALLBACK_DIM
    words = text.lower().split()
    if not words:
        return [0.0] * FALLBACK_DIM
    from collections import Counter
    vec = [0.0] * FALLBACK_DIM
    for word, count in Counter(words).items():
        h = int(hashlib.md5(word.encode("utf-8")).hexdigest(), 16)
        for d in range(FALLBACK_DIM):
            sign = 1.0 if ((h >> d) & 1) else -1.0
            vec[d] += sign * count
    norm = math.sqrt(sum(x * x for x in vec))
    if norm > 0:
        vec = [x / norm for x in vec]
    return vec


def _cosine_similarity(a: List[float], b: List[float]) -> float:
    """Compute cosine similarity between two vectors."""
    if len(a) != len(b) or not a:
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(x * x for x in b))
    if na == 0 or nb == 0:
        return 0.0
    return dot / (na * nb)
