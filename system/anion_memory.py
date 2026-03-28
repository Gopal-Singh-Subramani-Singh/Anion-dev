#!/usr/bin/env python3
"""
Anion Phase 7: Long-Term Personal Memory Service

Stores durable structured patterns about user behavior.
All facts are inspectable and deletable.

D-Bus: org.anion.v1.Memory
"""

import datetime as dt
import json
import os
import sys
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


# Known fact types
FACT_TYPES = (
    "preferred_resume_behavior",
    "common_workspace_files",
    "recurring_intent_pattern",
    "preferred_snapshot_safety_mode",
    "device_workspace_affinity",
    "preference",
    "observation",
)


class MemoryEngine:
    """Core long-term memory: manage structured facts in SQLite."""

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
            # Upsert: if key exists, update value and confidence
            cur.execute("SELECT id FROM memory_facts WHERE key=?", (key,))
            existing = cur.fetchone()

            if existing:
                cur.execute(
                    """UPDATE memory_facts SET value_json=?, confidence=?, source=?, updated_at=?
                       WHERE key=?""",
                    (value_json, confidence, source, now, key)
                )
                fact_id = existing["id"]
                self.logger._conn.commit()
                self.logger.log_event("system", "memory.fact_updated", {
                    "fact_id": fact_id, "key": key, "fact_type": fact_type
                })
            else:
                cur.execute(
                    """INSERT INTO memory_facts(fact_type, key, value_json, confidence, source, created_at, updated_at)
                       VALUES (?,?,?,?,?,?,?)""",
                    (fact_type, key, value_json, confidence, source, now, now)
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

    def get_relevant_facts(self, context: str, limit: int = 10) -> List[Dict]:
        """Find facts relevant to the given context keywords."""
        if not context or not context.strip():
            return self.list_facts(limit=limit)

        keywords = context.lower().split()
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute("SELECT * FROM memory_facts ORDER BY updated_at DESC")
            all_facts = [dict(r) for r in cur.fetchall()]

        # Simple keyword relevance scoring
        scored = []
        for fact in all_facts:
            score = 0.0
            searchable = f"{fact.get('key', '')} {fact.get('fact_type', '')} {fact.get('value_json', '')}".lower()
            for kw in keywords:
                if kw in searchable:
                    score += 1.0
            if score > 0:
                fact["_relevance"] = score
                scored.append(fact)

        scored.sort(key=lambda f: f.get("_relevance", 0), reverse=True)
        results = scored[:limit]
        for r in results:
            r.pop("_relevance", None)
        return results

    def derive_facts(self) -> List[Dict]:
        """Derive structured facts from workspace history, intent logs, events.
        Returns list of newly created/updated facts."""
        derived = []

        # 1. Common workspace files
        derived.extend(self._derive_common_workspace_files())

        # 2. Recurring intent patterns
        derived.extend(self._derive_intent_patterns())

        # 3. Workspace resume behavior
        derived.extend(self._derive_resume_behavior())

        return derived

    def _derive_common_workspace_files(self) -> List[Dict]:
        """Find most frequently appearing files across workspaces."""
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

        if rows:
            files = [{"path": r["entity_id"], "count": r["cnt"], "score": r["total_score"]} for r in rows]
            fact = self.create_fact(
                fact_type="common_workspace_files",
                key="common_workspace_files",
                value_json=json.dumps(files),
                confidence=min(0.9, 0.3 + len(files) * 0.06),
                source="derive"
            )
            results.append(fact)
        return results

    def _derive_intent_patterns(self) -> List[Dict]:
        """Find recurring intent patterns from plan history."""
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

            # Simple frequency analysis
            from collections import Counter
            word_counts = Counter()
            for q in queries:
                for word in q.split():
                    if len(word) > 3:
                        word_counts[word] += 1

            common_words = word_counts.most_common(10)
            if common_words:
                fact = self.create_fact(
                    fact_type="recurring_intent_pattern",
                    key="recurring_intent_keywords",
                    value_json=json.dumps(dict(common_words)),
                    confidence=min(0.8, 0.2 + len(queries) * 0.02),
                    source="derive"
                )
                results.append(fact)

        return results

    def _derive_resume_behavior(self) -> List[Dict]:
        """Derive preferred resume behavior from workspace activity."""
        results = []
        with self.logger._lock:
            cur = self.logger._conn.cursor()
            cur.execute(
                """SELECT COUNT(*) as resume_count FROM workspace_activity
                   WHERE event_type='resume'"""
            )
            row = cur.fetchone()
            resume_count = row["resume_count"] if row else 0

        if resume_count > 0:
            fact = self.create_fact(
                fact_type="preferred_resume_behavior",
                key="resume_frequency",
                value_json=json.dumps({"total_resumes": resume_count}),
                confidence=min(0.8, 0.3 + resume_count * 0.05),
                source="derive"
            )
            results.append(fact)

        return results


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


def main():
    print("[anion-memory] Starting...")
    sys_path = os.path.dirname(os.path.abspath(__file__))
    if sys_path not in sys.path:
        sys.path.insert(0, sys_path)

    logger = EventLogger()
    engine = MemoryEngine(logger)
    service = AnionMemoryService(engine)

    bus = SessionBus()
    bus.publish("org.anion.v1.Memory", service)

    logger.log_event("system", "memory.started", {})
    print("[anion-memory] D-Bus service org.anion.v1.Memory started.")

    loop = GLib.MainLoop()
    try:
        loop.run()
    except KeyboardInterrupt:
        print("[anion-memory] Stopping...")


if __name__ == "__main__":
    main()
