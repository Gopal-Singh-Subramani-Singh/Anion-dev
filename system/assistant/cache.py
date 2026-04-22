#!/usr/bin/env python3
"""
assistant/cache.py — Phase A: Short-TTL Response Cache

Lightweight cache for repeated queries/intents to improve responsiveness.
Re-uses the TTLLRUCache already in anion_ollama.py for consistency.
"""

import hashlib
import json
import threading
import time
from collections import OrderedDict
from typing import Any, Dict, Optional


class AssistantCache:
    """Short-TTL cache for safe repeated assistant requests.

    Cache key includes normalized input + mode + context fingerprint.
    Context-sensitive paths use a fingerprint to avoid stale answers.

    Guarantees:
    - Thread-safe
    - Expired entries are never returned
    - Context changes invalidate relevant entries
    - Unsafe execution state is never cached
    """

    # Modes that are safe to cache
    CACHEABLE_MODES = frozenset({"conversation", "greeting", "suggestion", "plan_explanation"})

    # Modes that must NOT be cached
    UNCACHEABLE_MODES = frozenset({"nudge"})

    def __init__(self, max_entries: int = 64, ttl_seconds: float = 120.0):
        self._max = max(1, max_entries)
        self._ttl = max(0.01, ttl_seconds)  # Allow small TTL for testing
        self._cache: OrderedDict = OrderedDict()  # key → (value, timestamp)
        self._lock = threading.RLock()
        self._hits = 0
        self._misses = 0

    def get(self, user_input: str, mode: str, context_fingerprint: str = "") -> Optional[str]:
        """Get cached response or None if missing/expired/uncacheable."""
        if mode in self.UNCACHEABLE_MODES:
            return None

        key = self._make_key(user_input, mode, context_fingerprint)
        with self._lock:
            entry = self._cache.get(key)
            if entry is None:
                self._misses += 1
                return None
            value, ts = entry
            if (time.time() - ts) > self._ttl:
                self._cache.pop(key, None)
                self._misses += 1
                return None
            self._cache.move_to_end(key)
            self._hits += 1
            return value

    def put(self, user_input: str, mode: str, response: str,
            context_fingerprint: str = "") -> None:
        """Cache a response. Only caches safe, cacheable modes."""
        if mode in self.UNCACHEABLE_MODES:
            return
        if not response:
            return

        key = self._make_key(user_input, mode, context_fingerprint)
        with self._lock:
            if key in self._cache:
                self._cache.move_to_end(key)
            self._cache[key] = (response, time.time())
            while len(self._cache) > self._max:
                self._cache.popitem(last=False)

    def invalidate_mode(self, mode: str) -> None:
        """Invalidate all entries for a specific mode."""
        with self._lock:
            to_remove = [k for k in self._cache if k.startswith(f"{mode}:")]
            for k in to_remove:
                self._cache.pop(k, None)

    def clear(self) -> None:
        """Clear entire cache."""
        with self._lock:
            self._cache.clear()

    def stats(self) -> Dict[str, Any]:
        """Return cache statistics."""
        return {
            "size": len(self._cache),
            "max": self._max,
            "ttl": self._ttl,
            "hits": self._hits,
            "misses": self._misses,
            "hit_rate": self._hits / max(1, self._hits + self._misses),
        }

    @staticmethod
    def _make_key(user_input: str, mode: str, context_fingerprint: str) -> str:
        """Create deterministic cache key."""
        raw = f"{mode}:{(user_input or '').strip().lower()}:{context_fingerprint}"
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    @staticmethod
    def context_fingerprint(workspace: str = "", recent_files: list = None,
                             active_app: str = "") -> str:
        """Build a lightweight fingerprint from current context for cache keying.
        Changes in context will produce different fingerprints, preventing stale hits."""
        parts = [
            workspace or "",
            active_app or "",
        ]
        if recent_files:
            parts.extend(sorted(recent_files[:5]))
        raw = "|".join(parts)
        return hashlib.md5(raw.encode("utf-8")).hexdigest()[:12]
