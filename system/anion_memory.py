#!/usr/bin/env python3
"""
Anion Phase 8C: Enhanced Long-Term Personal Memory Service

Extends Phase 7 memory with:
  - Usage tracking (usage_count, last_used)
  - Fact decay (confidence * decay_factor over time)
  - Personalization boost computation
  - Enhanced fact derivation rules

D-Bus: org.anion.v1.Memory
"""

import datetime as dt
import json
import os
import sys
from collections import Counter
from typing import Dict, List, Optional

import gi
gi.require_version('GLib', '2.0')
from gi.repository import GLib

from pydbus import SessionBus
from pydbus.generic import signal

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from anion_ct import EventLogger


def _iso_now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# Known fact types (extended for Phase 8C)
FACT_TYPES = (
    "preferred_resume_behavior",
    "common_workspace_files",
    "recurring_intent_pattern",
    "preferred_snapshot_safety_mode",
    "device_workspace_affinity",
    "preference",
    "observation",
    # Phase 8C additions
    "preferred_workspace_patterns",
    "frequent_file_groups",
    "recurring_intent_types",
    "suggestion_response_pattern",
)

# Derivation thresholds
DERIVE_MIN_OCCURRENCE = 3
DERIVE_MIN_CONFIDENCE = 0.4


class MemoryEngine:
    """Core long-term memory: manage structured facts in SQLite with personalization."""

    def __init__(self, logger: EventLogger):
        self.logger = logger

    def list_facts(self, fact_type: Optional[str] = None, limit: int = 50) -> List[Dict]:
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            if fact_type:
                cur.execute(
                    "SELECT * FROM memory_facts WHERE fact_type=? ORDER BY updated_at DESC LIMIT ?",
                    (fact_type, limit)
                )
            else:
                cur.execute(
                    "SELECT * FROM memory_facts ORDER BY updated_at DESC LIMIT ?",
                    (limit,)
                )
            return [dict(r) for r in cur.fetchall()]

    def get_fact(self, fact_id: int) -> Dict:
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute("SELECT * FROM memory_facts WHERE id=?", (fact_id,))
            row = cur.fetchone()
            return dict(row) if row else {}

    def create_fact(self, fact_type: str, key: str, value_json: str,
                    confidence: float = 0.5, source: str = "system") -> Dict:
        """Create or upsert a fact by key."""
        now = _iso_now()
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute("SELECT id, usage_count FROM memory_facts WHERE key=?", (key,))
            existing = cur.fetchone()

            if existing:
                usage = (existing["usage_count"] or 0) + 1 if existing["usage_count"] is not None else 1
                cur.execute(
                    """UPDATE memory_facts SET value_json=?, confidence=?, source=?,
                       updated_at=?, usage_count=?, last_used=?
                       WHERE key=?""",
                    (value_json, confidence, source, now, usage, now, key)
                )
                fact_id = existing["id"]
                self.logger._conn.commit()
                self.logger.log_event("system", "memory.fact_updated", {
                    "fact_id": fact_id, "key": key, "fact_type": fact_type
                })
            else:
                cur.execute(
                    """INSERT INTO memory_facts(fact_type, key, value_json, confidence, source,
                       created_at, updated_at, usage_count, last_used, decay_factor)
                       VALUES (?,?,?,?,?,?,?,?,?,?)""",
                    (fact_type, key, value_json, confidence, source, now, now, 1, now, 0.95)
                )
                fact_id = cur.lastrowid
                self.logger._conn.commit()
                self.logger.log_event("system", "memory.fact_created", {
                    "fact_id": fact_id, "key": key, "fact_type": fact_type
                })

        return self.get_fact(fact_id)

    def update_fact(self, fact_id: int, value_json: str, confidence: Optional[float] = None) -> bool:
        now = _iso_now()
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            if confidence is not None:
                cur.execute(
                    "UPDATE memory_facts SET value_json=?, confidence=?, updated_at=? WHERE id=?",
                    (value_json, confidence, now, fact_id)
                )
            else:
                cur.execute(
                    "UPDATE memory_facts SET value_json=?, updated_at=? WHERE id=?",
                    (value_json, now, fact_id)
                )
            ok = cur.rowcount > 0
            self.logger._conn.commit()
        if ok:
            self.logger.log_event("system", "memory.fact_updated", {"fact_id": fact_id})
        return ok

    def delete_fact(self, fact_id: int) -> bool:
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute("SELECT key FROM memory_facts WHERE id=?", (fact_id,))
            row = cur.fetchone()
            key = row["key"] if row else ""
            cur.execute("DELETE FROM memory_facts WHERE id=?", (fact_id,))
            ok = cur.rowcount > 0
            self.logger._conn.commit()
        if ok:
            self.logger.log_event("system", "memory.fact_deleted", {
                "fact_id": fact_id, "key": key
            })
        return ok

    # ── Phase 8C: Usage Tracking ──

    def touch_fact(self, fact_id: int) -> bool:
        """Increment usage_count and update last_used timestamp."""
        now = _iso_now()
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute(
                """UPDATE memory_facts
                   SET usage_count = COALESCE(usage_count, 0) + 1,
                       last_used = ?,
                       updated_at = ?
                   WHERE id = ?""",
                (now, now, fact_id)
            )
            ok = cur.rowcount > 0
            self.logger._conn.commit()
        return ok

    # ── Phase 8C: Fact Decay ──

    def apply_decay(self, max_age_days: int = 30) -> int:
        """Reduce confidence of facts that haven't been used within max_age_days.
        Returns count of affected facts."""
        cutoff = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=max_age_days)).strftime("%Y-%m-%dT%H:%M:%SZ")
        now = _iso_now()
        affected = 0

        with self.logger._lock:
            cur = self.logger._conn.cursor()
            # Find facts that are stale (last_used or updated_at older than cutoff)
            cur.execute(
                """SELECT id, confidence, decay_factor, key FROM memory_facts
                   WHERE (COALESCE(last_used, '') < ? OR last_used = '' OR last_used IS NULL)
                   AND updated_at < ?
                   AND confidence > 0.05""",
                (cutoff, cutoff)
            )
            rows = cur.fetchall()

            for row in rows:
                fact_id = row["id"]
                current_conf = float(row["confidence"] or 0.5)
                decay = float(row["decay_factor"] or 0.95)
                new_conf = max(0.05, current_conf * decay)

                if new_conf < current_conf:
                    cur.execute(
                        "UPDATE memory_facts SET confidence=?, updated_at=? WHERE id=?",
                        (round(new_conf, 4), now, fact_id)
                    )
                    affected += 1

            self.logger._conn.commit()

        if affected > 0:
            self.logger.log_event("system", "memory.decay_applied", {
                "affected_count": affected,
                "max_age_days": max_age_days,
            })

        return affected

    # ── Phase 8C: Personalization Boost ──

    def get_personalization_boost(self, suggestion_type: str) -> float:
        """Compute a personalization boost score (0.0–0.2) for a suggestion type
        based on relevant memory facts."""
        facts = self.list_facts(limit=30)
        if not facts:
            return 0.0

        boost = 0.0
        for fact in facts:
            ft = fact.get("fact_type", "")
            conf = float(fact.get("confidence", 0))
            usage = int(fact.get("usage_count", 0) or 0)
            key = fact.get("key", "")

            # Usage multiplier: more-used facts have stronger influence
            usage_mult = min(1.5, 1.0 + usage * 0.05)

            if suggestion_type in ("resume_workspace", "idle_workspace_resume"):
                if ft == "preferred_resume_behavior":
                    boost += conf * 0.1 * usage_mult
                if ft == "preferred_workspace_patterns":
                    boost += conf * 0.06 * usage_mult

            elif suggestion_type == "group_files_into_workspace":
                if ft in ("frequent_file_groups", "common_workspace_files"):
                    boost += conf * 0.08 * usage_mult

            elif suggestion_type == "suggest_snapshot":
                if "snapshot" in key.lower():
                    boost += conf * 0.06 * usage_mult

            elif suggestion_type in ("clipboard_available", "remote_workspace_available"):
                if ft == "device_workspace_affinity":
                    boost += conf * 0.05 * usage_mult

            # Generic boost from suggestion response patterns
            if ft == "suggestion_response_pattern":
                try:
                    val = json.loads(fact.get("value_json", "{}"))
                    if suggestion_type in val:
                        accept_rate = val[suggestion_type].get("accept_rate", 0.5)
                        boost += (accept_rate - 0.5) * 0.1  # positive if user accepts often
                except Exception:
                    pass

        return min(0.2, max(0.0, boost))

    # ── Relevance Search ──

    def get_relevant_facts(self, context: str, limit: int = 10) -> List[Dict]:
        """Find facts relevant to the given context keywords."""
        if not context or not context.strip():
            return self.list_facts(limit=limit)

        keywords = context.lower().split()
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute("SELECT * FROM memory_facts ORDER BY updated_at DESC")
            all_facts = [dict(r) for r in cur.fetchall()]

        scored = []
        for fact in all_facts:
            score = 0.0
            searchable = f"{fact.get('key', '')} {fact.get('fact_type', '')} {fact.get('value_json', '')}".lower()
            for kw in keywords:
                if kw in searchable:
                    score += 1.0

            # Boost by usage_count
            usage = int(fact.get("usage_count", 0) or 0)
            score += min(0.5, usage * 0.05)

            if score > 0:
                fact["_relevance"] = score
                scored.append(fact)

        scored.sort(key=lambda f: f.get("_relevance", 0), reverse=True)
        results = scored[:limit]
        for r in results:
            r.pop("_relevance", None)
        return results

    # ── Fact Derivation ──

    def derive_facts(self) -> List[Dict]:
        """Derive structured facts from workspace history, intent logs, events.
        Returns list of newly created/updated facts."""
        derived = []
        derived.extend(self._derive_common_workspace_files())
        derived.extend(self._derive_intent_patterns())
        derived.extend(self._derive_resume_behavior())
        # Phase 8C additions
        derived.extend(self._derive_preferred_workspace_patterns())
        derived.extend(self._derive_frequent_file_groups())
        derived.extend(self._derive_suggestion_response_patterns())
        return derived

    def _derive_common_workspace_files(self) -> List[Dict]:
        results = []
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute(
                """SELECT entity_id, COUNT(*) as cnt, SUM(score) as total_score
                   FROM workspace_entities
                   WHERE entity_type='file'
                   GROUP BY entity_id
                   ORDER BY total_score DESC
                   LIMIT 10"""
            )
            rows = cur.fetchall()

        if rows and len(rows) >= DERIVE_MIN_OCCURRENCE:
            files = [{"path": r["entity_id"], "count": r["cnt"], "score": r["total_score"]} for r in rows]
            confidence = min(0.9, 0.3 + len(files) * 0.06)
            if confidence >= DERIVE_MIN_CONFIDENCE:
                fact = self.create_fact(
                    fact_type="common_workspace_files",
                    key="common_workspace_files",
                    value_json=json.dumps(files),
                    confidence=confidence,
                    source="derive"
                )
                results.append(fact)
        return results

    def _derive_intent_patterns(self) -> List[Dict]:
        results = []
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute(
                """SELECT event, metadata FROM events
                   WHERE event='intent.plan_created'
                   ORDER BY id DESC LIMIT 50"""
            )
            rows = cur.fetchall()

        if rows:
            queries = []
            for r in rows:
                meta = r["metadata"]
                if isinstance(meta, str):
                    try:
                        meta = json.loads(meta)
                    except Exception:
                        meta = {}
                q = meta.get("query", "")
                if q:
                    queries.append(q.lower().strip())

            word_counts = Counter()
            for q in queries:
                for word in q.split():
                    if len(word) > 3:
                        word_counts[word] += 1

            common_words = word_counts.most_common(10)
            if common_words and len(queries) >= DERIVE_MIN_OCCURRENCE:
                confidence = min(0.8, 0.2 + len(queries) * 0.02)
                if confidence >= DERIVE_MIN_CONFIDENCE:
                    fact = self.create_fact(
                        fact_type="recurring_intent_pattern",
                        key="recurring_intent_keywords",
                        value_json=json.dumps(dict(common_words)),
                        confidence=confidence,
                        source="derive"
                    )
                    results.append(fact)

        return results

    def _derive_resume_behavior(self) -> List[Dict]:
        results = []
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute(
                """SELECT COUNT(*) as resume_count FROM workspace_activity
                   WHERE event_type='resume'"""
            )
            row = cur.fetchone()
            resume_count = row["resume_count"] if row else 0

        if resume_count >= DERIVE_MIN_OCCURRENCE:
            confidence = min(0.8, 0.3 + resume_count * 0.05)
            if confidence >= DERIVE_MIN_CONFIDENCE:
                fact = self.create_fact(
                    fact_type="preferred_resume_behavior",
                    key="resume_frequency",
                    value_json=json.dumps({"total_resumes": resume_count}),
                    confidence=confidence,
                    source="derive"
                )
                results.append(fact)

        return results

    # ── Phase 8C: New Derivation Rules ──

    def _derive_preferred_workspace_patterns(self) -> List[Dict]:
        """Derive workspace usage time patterns (e.g., user resumes in morning)."""
        results = []
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute(
                """SELECT ts FROM workspace_activity
                   WHERE event_type IN ('resume', 'switch', 'activate')
                   ORDER BY id DESC LIMIT 100"""
            )
            rows = cur.fetchall()

        if rows and len(rows) >= DERIVE_MIN_OCCURRENCE:
            hour_counts = Counter()
            for r in rows:
                ts = r["ts"] or ""
                try:
                    # Extract hour from ISO timestamp
                    if "T" in ts:
                        hour = int(ts.split("T")[1].split(":")[0])
                        hour_counts[hour] += 1
                except Exception:
                    pass

            if hour_counts:
                peak_hours = hour_counts.most_common(3)
                confidence = min(0.7, 0.2 + len(rows) * 0.005)
                if confidence >= DERIVE_MIN_CONFIDENCE:
                    fact = self.create_fact(
                        fact_type="preferred_workspace_patterns",
                        key="workspace_usage_hours",
                        value_json=json.dumps({
                            "peak_hours": [{"hour": h, "count": c} for h, c in peak_hours],
                            "total_events": len(rows),
                        }),
                        confidence=confidence,
                        source="derive"
                    )
                    results.append(fact)

        return results

    def _derive_frequent_file_groups(self) -> List[Dict]:
        """Derive groups of files that appear together in workspaces."""
        results = []
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            # Find workspaces with multiple file entities
            cur.execute(
                """SELECT workspace_id, GROUP_CONCAT(entity_id) as files
                   FROM workspace_entities
                   WHERE entity_type='file'
                   GROUP BY workspace_id
                   HAVING COUNT(*) >= 2
                   ORDER BY workspace_id DESC LIMIT 20"""
            )
            rows = cur.fetchall()

        if rows and len(rows) >= DERIVE_MIN_OCCURRENCE:
            # Find pairs that co-occur
            pair_counts = Counter()
            for r in rows:
                files = (r["files"] or "").split(",")
                files = sorted(set(f.strip() for f in files if f.strip()))
                for i in range(len(files)):
                    for j in range(i + 1, min(len(files), i + 5)):  # limit pairs
                        pair_counts[(files[i], files[j])] += 1

            frequent_pairs = [(pair, cnt) for pair, cnt in pair_counts.most_common(10) if cnt >= 2]
            if frequent_pairs:
                confidence = min(0.75, 0.3 + len(frequent_pairs) * 0.04)
                if confidence >= DERIVE_MIN_CONFIDENCE:
                    fact = self.create_fact(
                        fact_type="frequent_file_groups",
                        key="file_co_occurrence",
                        value_json=json.dumps([
                            {"files": list(pair), "count": cnt}
                            for pair, cnt in frequent_pairs
                        ]),
                        confidence=confidence,
                        source="derive"
                    )
                    results.append(fact)

        return results

    def _derive_suggestion_response_patterns(self) -> List[Dict]:
        """Derive patterns from user suggestion accept/dismiss behavior."""
        results = []
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute(
                """SELECT suggestion_type, action, COUNT(*) as cnt
                   FROM suggestion_feedback
                   GROUP BY suggestion_type, action"""
            )
            rows = cur.fetchall()

        if rows:
            type_stats: Dict[str, Dict[str, int]] = {}
            for r in rows:
                stype = r["suggestion_type"]
                action = r["action"]
                cnt = r["cnt"]
                if stype not in type_stats:
                    type_stats[stype] = {"accepted": 0, "dismissed": 0, "snoozed": 0}
                type_stats[stype][action] = cnt

            # Compute accept rates
            patterns = {}
            total_responses = 0
            for stype, stats in type_stats.items():
                total = stats["accepted"] + stats["dismissed"] + stats["snoozed"]
                total_responses += total
                if total >= DERIVE_MIN_OCCURRENCE:
                    patterns[stype] = {
                        "accept_rate": round(stats["accepted"] / total, 3),
                        "dismiss_rate": round(stats["dismissed"] / total, 3),
                        "total": total,
                    }

            if patterns and total_responses >= DERIVE_MIN_OCCURRENCE:
                confidence = min(0.8, 0.4 + total_responses * 0.02)
                if confidence >= DERIVE_MIN_CONFIDENCE:
                    fact = self.create_fact(
                        fact_type="suggestion_response_pattern",
                        key="suggestion_accept_rates",
                        value_json=json.dumps(patterns),
                        confidence=confidence,
                        source="derive"
                    )
                    results.append(fact)

        return results

    # ── Phase 9: Merge-Aware Sync ──

    def merge_remote_fact(self, key: str, fact_type: str, remote_value_json: str,
                          remote_confidence: float, remote_usage_count: int,
                          source: str = "sync") -> Dict:
        """Merge a remotely-synced fact with local state.
        - If fact exists: max(usage_count), max(confidence), merge value_json keys
        - If fact doesn't exist: insert as new
        Returns the resulting fact.
        """
        now = _iso_now()
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute("SELECT * FROM memory_facts WHERE key=?", (key,))
            local = cur.fetchone()

            if local:
                local_conf = float(local["confidence"])
                local_usage = int(local["usage_count"] or 0)
                merged_conf = max(local_conf, remote_confidence)
                merged_usage = max(local_usage, remote_usage_count)

                # Merge value_json keys (local takes precedence)
                try:
                    local_val = json.loads(local["value_json"] or "{}")
                    remote_val = json.loads(remote_value_json) if isinstance(remote_value_json, str) else remote_value_json
                    if isinstance(local_val, dict) and isinstance(remote_val, dict):
                        merged_val = {**remote_val, **local_val}
                    else:
                        merged_val = local_val
                except Exception:
                    merged_val = local["value_json"]

                cur.execute(
                    """UPDATE memory_facts SET confidence=?, usage_count=?,
                       value_json=?, updated_at=?, last_used=?
                       WHERE key=?""",
                    (merged_conf, merged_usage, json.dumps(merged_val), now, now, key)
                )
                fact_id = local["id"]
                self.logger._conn.commit()
                self.logger.log_event("system", "memory.fact_merged", {
                    "fact_id": fact_id, "key": key,
                    "local_conf": local_conf, "remote_conf": remote_confidence,
                    "merged_conf": merged_conf,
                })
            else:
                cur.execute(
                    """INSERT INTO memory_facts(fact_type, key, value_json, confidence, source,
                       created_at, updated_at, usage_count, last_used, decay_factor)
                       VALUES (?,?,?,?,?,?,?,?,?,?)""",
                    (fact_type, key, remote_value_json, remote_confidence, source,
                     now, now, remote_usage_count, now, 0.95)
                )
                fact_id = cur.lastrowid
                self.logger._conn.commit()
                self.logger.log_event("system", "memory.fact_created", {
                    "fact_id": fact_id, "key": key, "source": "sync_merge",
                })

        return self.get_fact(fact_id)

    def delete_synced_facts(self, source: str = "sync") -> int:
        """Delete all facts received from remote sync. Returns count deleted."""
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute("DELETE FROM memory_facts WHERE source=?", (source,))
            count = cur.rowcount
            self.logger._conn.commit()

        if count > 0:
            self.logger.log_event("system", "memory.synced_facts_deleted", {
                "source": source, "count": count,
            })
        return count


class AnionMemoryService:
    """
    <node>
      <interface name='org.anion.v1.Memory'>
        <method name='ListFacts'>
          <arg type='s' name='fact_type' direction='in'/>
          <arg type='i' name='limit' direction='in'/>
          <arg type='s' name='result' direction='out'/>
        </method>
        <method name='GetFact'>
          <arg type='i' name='fact_id' direction='in'/>
          <arg type='s' name='result' direction='out'/>
        </method>
        <method name='CreateFact'>
          <arg type='s' name='fact_type' direction='in'/>
          <arg type='s' name='key' direction='in'/>
          <arg type='s' name='value_json' direction='in'/>
          <arg type='d' name='confidence' direction='in'/>
          <arg type='s' name='source' direction='in'/>
          <arg type='s' name='result' direction='out'/>
        </method>
        <method name='UpdateFact'>
          <arg type='i' name='fact_id' direction='in'/>
          <arg type='s' name='value_json' direction='in'/>
          <arg type='d' name='confidence' direction='in'/>
          <arg type='b' name='result' direction='out'/>
        </method>
        <method name='DeleteFact'>
          <arg type='i' name='fact_id' direction='in'/>
          <arg type='b' name='result' direction='out'/>
        </method>
        <method name='GetRelevantFacts'>
          <arg type='s' name='context' direction='in'/>
          <arg type='i' name='limit' direction='in'/>
          <arg type='s' name='result' direction='out'/>
        </method>
        <method name='DeriveFacts'>
          <arg type='s' name='result' direction='out'/>
        </method>
        <method name='TouchFact'>
          <arg type='i' name='fact_id' direction='in'/>
          <arg type='b' name='result' direction='out'/>
        </method>
        <method name='ApplyDecay'>
          <arg type='i' name='max_age_days' direction='in'/>
          <arg type='i' name='result' direction='out'/>
        </method>
        <signal name='FactCreated'>
          <arg type='i' name='fact_id'/>
        </signal>
        <signal name='FactUpdated'>
          <arg type='i' name='fact_id'/>
        </signal>
        <signal name='FactDeleted'>
          <arg type='i' name='fact_id'/>
        </signal>
      </interface>
    </node>
    """
    FactCreated = signal()
    FactUpdated = signal()
    FactDeleted = signal()

    def __init__(self, engine: MemoryEngine):
        self.engine = engine

    def ListFacts(self, fact_type: str, limit: int) -> str:
        ft = fact_type if fact_type else None
        return json.dumps(self.engine.list_facts(fact_type=ft, limit=limit))

    def GetFact(self, fact_id: int) -> str:
        return json.dumps(self.engine.get_fact(fact_id))

    def CreateFact(self, fact_type: str, key: str, value_json: str,
                   confidence: float, source: str) -> str:
        result = self.engine.create_fact(fact_type, key, value_json, confidence, source)
        if result.get("id"):
            GLib.idle_add(self.FactCreated, result["id"])
        return json.dumps(result)

    def UpdateFact(self, fact_id: int, value_json: str, confidence: float) -> bool:
        ok = self.engine.update_fact(fact_id, value_json, confidence)
        if ok:
            GLib.idle_add(self.FactUpdated, fact_id)
        return ok

    def DeleteFact(self, fact_id: int) -> bool:
        ok = self.engine.delete_fact(fact_id)
        if ok:
            GLib.idle_add(self.FactDeleted, fact_id)
        return ok

    def GetRelevantFacts(self, context: str, limit: int) -> str:
        return json.dumps(self.engine.get_relevant_facts(context, limit))

    def DeriveFacts(self) -> str:
        derived = self.engine.derive_facts()
        for f in derived:
            if f.get("id"):
                GLib.idle_add(self.FactCreated, f["id"])
        return json.dumps(derived)

    def TouchFact(self, fact_id: int) -> bool:
        return self.engine.touch_fact(fact_id)

    def ApplyDecay(self, max_age_days: int) -> int:
        return self.engine.apply_decay(max_age_days)


def main():
    print("[anion-memory] Starting (Phase 8C)...")
    sys_path = os.path.dirname(os.path.abspath(__file__))
    if sys_path not in sys.path:
        sys.path.insert(0, sys_path)

    logger = EventLogger()
    engine = MemoryEngine(logger)
    service = AnionMemoryService(engine)

    bus = SessionBus()
    bus.publish("org.anion.v1.Memory", service)

    logger.log_event("system", "memory.started", {"version": "8c"})
    print("[anion-memory] D-Bus service org.anion.v1.Memory started.")

    # Phase 8C: Run decay daily (check every hour)
    def _decay_tick() -> bool:
        try:
            affected = engine.apply_decay(max_age_days=30)
            if affected > 0:
                print(f"[anion-memory] Decay applied to {affected} facts")
        except Exception as e:
            print(f"[anion-memory] Decay error: {e}")
        return True

    GLib.timeout_add(3600_000, _decay_tick)  # every hour

    loop = GLib.MainLoop()
    try:
        loop.run()
    except KeyboardInterrupt:
        print("[anion-memory] Stopping...")


if __name__ == "__main__":
    main()
