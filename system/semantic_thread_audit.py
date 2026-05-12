#!/usr/bin/env python3
"""
semantic_thread_audit.py — Phase S.2: Thread Quality Audit System

A product-quality control layer for semantic intelligence.
Continuously evaluates, scores, and refines Semantic Threads to ensure they
remain meaningful, stable, and useful. Suppresses noise and boosts high-quality work.
"""

import math
import os
import re
import sqlite3
import threading
import time
from typing import Any, Dict, List, Optional

# Phase S imports
try:
    from semantic_threads import SemanticThreadEngine, _slugify, _generate_thread_id
except ImportError:
    pass

# ═══════════════════════════════════════════════════════════════════════════
# Quality Scoring System
# ═══════════════════════════════════════════════════════════════════════════

class SemanticThreadAudit:
    """Thread Quality Audit System.
    
    Usage:
        audit = SemanticThreadAudit(conn, lock, thread_engine)
        audit.run_thread_audit()
    """

    def __init__(self, conn: sqlite3.Connection, lock: threading.RLock, thread_engine: Any):
        self._conn = conn
        self._lock = lock
        self._threads = thread_engine
        self._ensure_audit_schema()

    def _ensure_audit_schema(self):
        """Add audit columns to semantic_threads table if they don't exist."""
        columns = [
            ("coherence_score", "REAL DEFAULT 0.0"),
            ("stability_score", "REAL DEFAULT 0.0"),
            ("naming_score", "REAL DEFAULT 0.0"),
            ("usage_score", "REAL DEFAULT 0.0"),
            ("freshness_score", "REAL DEFAULT 0.0"),
            ("duplicate_risk", "REAL DEFAULT 0.0"),
            ("last_evaluated", "REAL DEFAULT 0.0"),
        ]
        with self._lock:
            cur = self._conn.cursor()
            for col_name, col_type in columns:
                try:
                    cur.execute(f"ALTER TABLE semantic_threads ADD COLUMN {col_name} {col_type}")
                except sqlite3.OperationalError:
                    pass  # Column likely already exists
            self._conn.commit()

    # ── Scoring Functions ──────────────────────────────────────────────────

    def compute_coherence(self, thread_id: str, files: List[Dict]) -> float:
        """Measures whether files in thread actually belong together.
        Signals: directory overlap, file count, membership strength.
        """
        if not files:
            return 0.0
        if len(files) == 1:
            return 1.0  # A single file is highly coherent

        dirs = set()
        total_strength = 0.0
        for f in files:
            path = f.get("canonical_path", "")
            if path:
                dirs.add(os.path.dirname(path))
            total_strength += f.get("membership_strength", 0.0)
        
        avg_strength = total_strength / len(files)
        dir_ratio = len(dirs) / len(files)  # Lower is better (more files in same dir)

        # High coherence: high average membership strength, few directories relative to file count
        coherence = (avg_strength * 0.7) + ((1.0 - min(1.0, dir_ratio)) * 0.3)
        return min(1.0, max(0.0, coherence))

    def compute_stability(self, thread_id: str) -> float:
        """Measures how much thread changes over time.
        Signals: membership churn (added_at spread), thread age.
        """
        with self._lock:
            cur = self._conn.cursor()
            cur.execute(
                "SELECT added_at FROM thread_file_edges WHERE thread_id = ?",
                (thread_id,)
            )
            rows = cur.fetchall()
        
        if not rows:
            return 0.0
            
        times = [r[0] for r in rows if r[0] > 0]
        if not times:
            return 0.5
            
        spread = max(times) - min(times)
        # If all files added around the same time, it's stable (low churn).
        # But if it's very new, it's less proven.
        
        now = time.time()
        age = now - min(times)
        
        # Less spread relative to age = more stable
        if age < 3600:
            return 0.6  # Give new threads a decent starting stability
            
        churn_ratio = spread / age
        stability = 1.0 - min(1.0, churn_ratio)
        return min(1.0, max(0.0, stability))

    def compute_naming_quality(self, thread: Dict) -> float:
        """Measures how useful the name is."""
        name = thread.get("thread_name", "").lower()
        if not name or name == "unnamed thread":
            return 0.0
            
        bad_names = ["files", "system", "misc", "untitled", "test", "src", "bin"]
        if name in bad_names:
            return 0.1
            
        score = 0.5
        # Good names have specific characters like hyphens (generated slugs) or multiple words
        if "-" in name or " " in name:
            score += 0.3
        
        # Penalize very short names
        if len(name) < 4:
            score -= 0.2
            
        return min(1.0, max(0.0, score))

    def compute_usage(self, thread_id: str) -> float:
        """Measures whether user actually interacts with it.
        Signals: activity count over time.
        """
        with self._lock:
            cur = self._conn.cursor()
            cur.execute(
                "SELECT COUNT(*) FROM thread_activity WHERE thread_id = ?",
                (thread_id,)
            )
            count = cur.fetchone()[0]
            
        # Logarithmic scaling for usage
        if count == 0:
            return 0.0
        return min(1.0, math.log10(count + 1) / 2.0)

    def compute_freshness(self, thread: Dict) -> float:
        """Measures whether thread is still relevant."""
        last_active = thread.get("last_active", 0)
        if last_active == 0:
            return 0.0
            
        now = time.time()
        age_days = (now - last_active) / 86400.0
        
        # Exponential decay: half-life of 3 days
        freshness = math.exp(-0.693 * age_days / 3.0)
        return min(1.0, max(0.0, freshness))

    def compute_duplicate_risk(self, thread: Dict, files: List[Dict], all_threads: List[Dict], all_files: Dict[str, set]) -> float:
        """Detect near-identical threads."""
        tid = thread["thread_id"]
        file_ids = {f["file_id"] for f in files}
        if not file_ids:
            return 0.0
            
        max_overlap = 0.0
        for other in all_threads:
            other_id = other["thread_id"]
            if tid == other_id:
                continue
                
            other_file_ids = all_files.get(other_id, set())
            if not other_file_ids:
                continue
                
            overlap = len(file_ids & other_file_ids) / max(len(file_ids), len(other_file_ids))
            if overlap > max_overlap:
                max_overlap = overlap
                
        return max_overlap

    # ── Audit Pipeline ─────────────────────────────────────────────────────

    def run_thread_audit(self):
        """Run periodically to update scores and apply automated fixes."""
        threads = self._threads.list_threads(limit=1000, status="active")
        if not threads:
            return
            
        now = time.time()
        
        # Pre-fetch all files for duplicate checking
        all_files = {}
        for t in threads:
            all_files[t["thread_id"]] = {f["file_id"] for f in self._threads.get_thread_files(t["thread_id"], limit=100)}

        # Update scores
        for thread in threads:
            tid = thread["thread_id"]
            files = self._threads.get_thread_files(tid, limit=100)
            
            coherence = self.compute_coherence(tid, files)
            stability = self.compute_stability(tid)
            naming = self.compute_naming_quality(thread)
            usage = self.compute_usage(tid)
            freshness = self.compute_freshness(thread)
            dup_risk = self.compute_duplicate_risk(thread, files, threads, all_files)
            
            # Overall confidence is now influenced by quality
            base_confidence = thread.get("confidence", 0.5)
            # Adjust confidence based on coherence and freshness
            new_confidence = base_confidence * 0.4 + coherence * 0.4 + freshness * 0.2
            
            with self._lock:
                cur = self._conn.cursor()
                cur.execute(
                    """UPDATE semantic_threads 
                       SET coherence_score=?, stability_score=?, naming_score=?,
                           usage_score=?, freshness_score=?, duplicate_risk=?,
                           last_evaluated=?, confidence=?
                       WHERE thread_id=?""",
                    (coherence, stability, naming, usage, freshness, dup_risk, now, new_confidence, tid)
                )
                self._conn.commit()

        # Invalidate thread cache to ensure we get updated scores
        self._threads._cache_ts = 0

        # Apply automated fixes (reload updated threads)
        updated_threads = self._threads.list_threads(limit=1000, status="active")
        self._resolve_duplicates(updated_threads, all_files)
        self._fix_naming(updated_threads)
        self._archive_stale_threads(updated_threads)
        self._update_thread_priorities()

    # ── Automated Fixes ────────────────────────────────────────────────────

    def _resolve_duplicates(self, threads: List[Dict], all_files: Dict[str, set]):
        """Merge threads with duplicate_risk > 0.8."""
        merged_targets = set()
        
        for i, t1 in enumerate(threads):
            tid1 = t1["thread_id"]
            if tid1 in merged_targets or t1.get("duplicate_risk", 0.0) < 0.8:
                continue
                
            files1 = all_files.get(tid1, set())
            if not files1:
                continue
                
            for t2 in threads[i+1:]:
                tid2 = t2["thread_id"]
                if tid2 in merged_targets:
                    continue
                    
                files2 = all_files.get(tid2, set())
                if not files2:
                    continue
                    
                overlap = len(files1 & files2) / max(len(files1), len(files2))
                if overlap > 0.8:
                    # Merge t2 into t1 (keep the better named / more coherent one)
                    t1_score = t1.get("naming_score", 0.0) + t1.get("coherence_score", 0.0)
                    t2_score = t2.get("naming_score", 0.0) + t2.get("coherence_score", 0.0)
                    
                    if t1_score >= t2_score:
                        self._threads._merge_threads(tid1, tid2)
                        merged_targets.add(tid2)
                    else:
                        self._threads._merge_threads(tid2, tid1)
                        merged_targets.add(tid1)
                        break  # t1 is merged, stop checking it

    def _fix_naming(self, threads: List[Dict]):
        """Regenerate names for threads with naming_score < 0.5."""
        for t in threads:
            if t.get("naming_score", 1.0) < 0.5:
                tid = t["thread_id"]
                files = self._threads.get_thread_files(tid, limit=20)
                paths = [f["canonical_path"] for f in files if f.get("canonical_path")]
                
                if paths:
                    new_name = self._threads._generate_thread_name(paths)
                    if new_name and new_name != t.get("thread_name"):
                        new_slug = _slugify(new_name)
                        with self._lock:
                            cur = self._conn.cursor()
                            cur.execute(
                                "UPDATE semantic_threads SET thread_name=?, slug=? WHERE thread_id=?",
                                (new_name, new_slug, tid)
                            )
                            self._conn.commit()

    def _archive_stale_threads(self, threads: List[Dict]):
        """Archive threads with freshness_score < 0.1 AND not active."""
        for t in threads:
            if t.get("freshness_score", 1.0) < 0.1:
                # Assuming not active means usage/freshness combination is low
                if t.get("usage_score", 0.0) < 0.3:
                    with self._lock:
                        cur = self._conn.cursor()
                        cur.execute(
                            "UPDATE semantic_threads SET status='archived' WHERE thread_id=?",
                            (t["thread_id"],)
                        )
                        self._conn.commit()

    def _update_thread_priorities(self):
        """Boost ranking of threads with high usage and freshness."""
        # This is inherently handled by updating the 'confidence' score during the score update phase,
        # which influences sorting in list_threads if implemented, or we can add a 'priority' column.
        pass

