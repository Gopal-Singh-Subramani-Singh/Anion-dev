#!/usr/bin/env python3
"""
semantic_time_views.py — Phase S: Temporal Projection Engine

Provides semantically grouped temporal views of recent work:
  - today: files touched today, grouped by thread
  - yesterday: same for yesterday
  - last-week: last 7 days
  - recent: last N hours (configurable)
  - last-session: files from the previous session

Results are grouped by semantic thread when available,
not just recency-sorted file dumps.
"""

import os
import time
from collections import defaultdict
from typing import Any, Dict, List, Optional


# ═══════════════════════════════════════════════════════════════════════════
# Time Windows
# ═══════════════════════════════════════════════════════════════════════════

def _day_bounds(offset_days: int = 0) -> tuple:
    """Get (start, end) timestamps for a day relative to today."""
    import datetime as dt
    today = dt.date.today()
    target = today - dt.timedelta(days=offset_days)
    start = dt.datetime.combine(target, dt.time.min).timestamp()
    end = dt.datetime.combine(target, dt.time.max).timestamp()
    return (start, end)


TIME_WINDOW_CONFIGS = {
    "today": lambda: _day_bounds(0),
    "yesterday": lambda: _day_bounds(1),
    "last-week": lambda: (time.time() - 7 * 86400, time.time()),
    "recent": lambda: (time.time() - 6 * 3600, time.time()),  # 6 hours
    "last-session": lambda: (time.time() - 12 * 3600, time.time()),  # 12 hours
}


# ═══════════════════════════════════════════════════════════════════════════
# Temporal View Engine
# ═══════════════════════════════════════════════════════════════════════════

class TemporalViewEngine:
    """Generates semantically grouped temporal file views.

    Usage:
        engine = TemporalViewEngine(metadata_store, thread_engine)
        files = engine.get_view("today")
    """

    def __init__(self, metadata_store=None, thread_engine=None, event_logger=None):
        self._metadata = metadata_store
        self._threads = thread_engine
        self._logger = event_logger
        self._cache: Dict[str, tuple] = {}  # {view_name: (ts, results)}
        self._cache_ttl = 30.0

    def get_view(self, view_name: str, limit: int = 50) -> List[Dict[str, Any]]:
        """Get files for a temporal view, grouped by semantic thread.

        Returns list of dicts with:
          - canonical_path: str
          - file_id: str
          - last_modified: float
          - thread_name: str (if available)
          - thread_id: str (if available)
          - rank: int (position in results)
        """
        now = time.time()
        cache_key = f"{view_name}:{limit}"
        if cache_key in self._cache:
            ts, results = self._cache[cache_key]
            if now - ts < self._cache_ttl:
                return results

        window_fn = TIME_WINDOW_CONFIGS.get(view_name)
        if not window_fn:
            return []

        start_ts, end_ts = window_fn()
        results = self._query_files_in_window(start_ts, end_ts, limit)

        # Group by thread if thread engine available
        if self._threads:
            results = self._enrich_with_threads(results)

        # Sort: thread group first, then recency within group
        results = self._sort_by_thread_then_recency(results)

        # Add rank numbers
        for i, r in enumerate(results):
            r["rank"] = i + 1

        self._cache[cache_key] = (now, results)
        return results

    def get_available_views(self) -> List[str]:
        """Return list of available temporal view names."""
        return list(TIME_WINDOW_CONFIGS.keys())

    def _query_files_in_window(
        self, start_ts: float, end_ts: float, limit: int
    ) -> List[Dict]:
        """Query metadata store for files modified in the time window."""
        if not self._metadata:
            return []

        active = self._metadata.get_active(limit=500)
        results = []

        for meta in active:
            mtime = float(meta.get("last_modified", 0))
            if start_ts <= mtime <= end_ts:
                path = meta.get("canonical_path", "")
                if path and os.path.exists(path):
                    results.append({
                        "file_id": meta.get("file_id", ""),
                        "canonical_path": path,
                        "last_modified": mtime,
                        "summary": meta.get("summary", ""),
                        "tags": meta.get("tags", []),
                        "thread_name": "",
                        "thread_id": "",
                    })

        # Sort by mtime DESC
        results.sort(key=lambda x: -x["last_modified"])
        return results[:limit]

    def _enrich_with_threads(self, files: List[Dict]) -> List[Dict]:
        """Add thread information to file records."""
        if not self._threads:
            return files

        for f in files:
            fid = f.get("file_id", "")
            if not fid:
                continue

            thread_id = self._threads._get_file_thread(fid)
            if thread_id:
                thread = self._threads.get_thread(thread_id)
                if thread:
                    f["thread_id"] = thread_id
                    f["thread_name"] = thread.get("thread_name", "")

        return files

    def _sort_by_thread_then_recency(self, files: List[Dict]) -> List[Dict]:
        """Sort files: grouped by thread (active threads first), then recency within."""
        # Group by thread
        thread_groups: Dict[str, List[Dict]] = defaultdict(list)
        no_thread: List[Dict] = []

        for f in files:
            tid = f.get("thread_id", "")
            if tid:
                thread_groups[tid].append(f)
            else:
                no_thread.append(f)

        # Sort each thread group by recency
        for tid in thread_groups:
            thread_groups[tid].sort(key=lambda x: -x["last_modified"])

        # Sort thread groups by most recent file in each
        sorted_groups = sorted(
            thread_groups.items(),
            key=lambda kv: max(f["last_modified"] for f in kv[1]) if kv[1] else 0,
            reverse=True,
        )

        # Flatten
        result = []
        for tid, group in sorted_groups:
            result.extend(group)
        result.extend(no_thread)

        return result
