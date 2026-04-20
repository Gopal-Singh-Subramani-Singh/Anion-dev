#!/usr/bin/env python3
"""
Anion Phase 8B+8C: Intelligent Suggestion Coordinator

Extends the Phase 6 coordinator with:
  - Scored suggestion model (6-factor scoring)
  - Feedback-aware suggestion filtering
  - Personalization boost from memory_facts
  - Accept / Dismiss / Snooze actions

D-Bus: org.anion.v1.Coordinator
"""

import datetime as dt
import json
import os
import sys
import time
import uuid
from dataclasses import dataclass, field, asdict
from typing import Dict, List, Optional, Tuple

import gi
gi.require_version('GLib', '2.0')
from gi.repository import GLib

from pydbus import SessionBus
from pydbus.generic import signal

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from anion_ct import EventLogger, LocalSummarizer
import threading

try:
    import psutil
    HAS_PSUTIL = True
except ImportError:
    psutil = None
    HAS_PSUTIL = False

# Phase 7 Hardening: Behavior system (fail-safe import)
try:
    from anion_behavior import BehaviorEngine
    HAS_BEHAVIOR = True
except ImportError:
    BehaviorEngine = None
    HAS_BEHAVIOR = False

# Phase 8 Hardening: Resource awareness, circuit breakers, performance (fail-safe imports)
try:
    from anion_resource_monitor import ResourceMonitor
    HAS_RESOURCE_MONITOR = True
except ImportError:
    ResourceMonitor = None
    HAS_RESOURCE_MONITOR = False

try:
    from anion_circuit_breaker import ComponentGuard, SystemHealthRegistry
    HAS_CIRCUIT_BREAKER = True
except ImportError:
    ComponentGuard = None
    SystemHealthRegistry = None
    HAS_CIRCUIT_BREAKER = False

try:
    from anion_perf import PerfTracer
    HAS_PERF = True
except ImportError:
    PerfTracer = None
    HAS_PERF = False

# Phase 11: Automation engine (fail-safe import)
try:
    from anion_automation import AutomationEngine
    HAS_AUTOMATION = True
except ImportError:
    AutomationEngine = None
    HAS_AUTOMATION = False


def _iso_now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ── Suggestion Model ──

SUGGESTION_TYPES = (
    "resume_workspace",
    "open_related_files",
    "group_files_into_workspace",
    "clipboard_available",
    "suggest_snapshot",
    "suggest_cleanup",
    "remote_workspace_available",
    "repeated_switching",
    "idle_workspace_resume",
    # Phase 10: Triage & Maintenance
    "duplicate_cleanup",
    "organize_files",
    "old_file_cleanup",
    "snapshot_before_cleanup",
)


@dataclass
class Suggestion:
    id: str = ""
    type: str = ""
    message: str = ""
    confidence_score: float = 0.0
    source_rule: str = ""
    created_at: str = ""
    metadata: Dict = field(default_factory=dict)

    def to_dict(self) -> Dict:
        d = asdict(self)
        # Flatten common metadata fields for UI compatibility
        d["workspace_id"] = self.metadata.get("workspace_id", 0)
        d["device_id"] = self.metadata.get("device_id", "")
        return d


# ── Suggestion Scorer ──

class SuggestionScorer:
    """
    Six-factor scoring function:
      score = context_relevance + workspace_relevance + recency
              + frequency - dismissal_penalty + personalization_boost
    All factors scaled to sum to ~1.0 max.
    """

    # Factor weight caps
    W_CONTEXT    = 0.25
    W_WORKSPACE  = 0.20
    W_RECENCY    = 0.15
    W_FREQUENCY  = 0.15
    W_DISMISSAL  = 0.30  # penalty cap
    W_PERSONAL   = 0.20

    MIN_SCORE = 0.10  # minimum score to emit

    def __init__(self, logger: EventLogger, bus):
        self.logger = logger
        self.bus = bus

    def score(self, suggestion_type: str, raw_context: Dict,
              state: Dict, memory_facts: List[Dict]) -> float:
        """Compute final score for a suggestion type given current context."""
        cr = self._context_relevance(suggestion_type, raw_context)
        wr = self._workspace_relevance(suggestion_type, state)
        rc = self._recency(raw_context)
        fr = self._frequency(suggestion_type)
        dp = self._dismissal_penalty(suggestion_type)
        pb = self._personalization_boost(suggestion_type, memory_facts)

        total = cr + wr + rc + fr - dp + pb
        return max(0.0, min(1.0, total))

    def _context_relevance(self, stype: str, ctx: Dict) -> float:
        """Score based on how well the suggestion matches recent context."""
        activity = ctx.get("recent_activity_level", 0)
        cpu = ctx.get("cpu_load", 50.0)

        if stype in ("idle_workspace_resume", "resume_workspace"):
            # High relevance when idle
            if activity == 0 and cpu < 10.0:
                return self.W_CONTEXT
            return self.W_CONTEXT * 0.2

        if stype == "group_files_into_workspace":
            focus_changes = ctx.get("focus_change_count", 0)
            return min(self.W_CONTEXT, focus_changes * 0.05)

        if stype == "suggest_snapshot":
            edit_count = ctx.get("recent_edit_count", 0)
            return min(self.W_CONTEXT, edit_count * 0.03)

        if stype == "suggest_cleanup":
            stale_count = ctx.get("stale_workspace_count", 0)
            return min(self.W_CONTEXT, stale_count * 0.08)

        # Default moderate relevance for other types
        return self.W_CONTEXT * 0.5

    def _workspace_relevance(self, stype: str, state: Dict) -> float:
        """Score based on active workspace match."""
        has_active = bool(state.get("active_workspace_id"))
        if stype in ("resume_workspace", "idle_workspace_resume"):
            return self.W_WORKSPACE if has_active else 0.0
        if stype in ("group_files_into_workspace", "suggest_cleanup"):
            return self.W_WORKSPACE * 0.5
        if stype == "open_related_files":
            return self.W_WORKSPACE if has_active else self.W_WORKSPACE * 0.3
        return self.W_WORKSPACE * 0.3

    def _recency(self, ctx: Dict) -> float:
        """Recent actions weighted higher."""
        activity = ctx.get("recent_activity_level", 0)
        if activity > 20:
            return self.W_RECENCY
        if activity > 5:
            return self.W_RECENCY * 0.7
        if activity > 0:
            return self.W_RECENCY * 0.4
        return self.W_RECENCY * 0.2

    def _frequency(self, stype: str) -> float:
        """Repeated patterns increase score."""
        try:
            with self.logger._lock:
                cur = self.logger._conn.cursor()
                cutoff = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=24)).strftime("%Y-%m-%dT%H:%M:%SZ")
                cur.execute(
                    """SELECT COUNT(*) FROM events
                       WHERE event='system.suggestion_generated'
                       AND metadata LIKE ? AND timestamp >= ?""",
                    (f'%"{stype}"%', cutoff)
                )
                count = cur.fetchone()[0]
        except Exception:
            count = 0

        # More occurrences = higher frequency score (capped)
        return min(self.W_FREQUENCY, count * 0.03)

    def _dismissal_penalty(self, stype: str) -> float:
        """Reduce score if user dismissed this type recently."""
        try:
            with self.logger._lock:
                cur = self.logger._conn.cursor()
                cutoff = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=24)).strftime("%Y-%m-%dT%H:%M:%SZ")
                cur.execute(
                    """SELECT COUNT(*) FROM suggestion_feedback
                       WHERE suggestion_type=? AND action='dismissed' AND ts >= ?""",
                    (stype, cutoff)
                )
                count = cur.fetchone()[0]
        except Exception:
            count = 0

        # Each dismissal adds 0.06 penalty, capped at W_DISMISSAL
        return min(self.W_DISMISSAL, count * 0.06)

    def _personalization_boost(self, stype: str, memory_facts: List[Dict]) -> float:
        """Boost from matching memory_facts."""
        if not memory_facts:
            return 0.0

        boost = 0.0
        for fact in memory_facts:
            ft = fact.get("fact_type", "")
            conf = float(fact.get("confidence", 0))
            key = fact.get("key", "")

            # Boost resume suggestions if user has resume preference
            if stype in ("resume_workspace", "idle_workspace_resume") and ft == "preferred_resume_behavior":
                boost += conf * 0.1

            # Boost file grouping if user has file group patterns
            if stype == "group_files_into_workspace" and ft in ("frequent_file_groups", "common_workspace_files"):
                boost += conf * 0.08

            # Boost snapshot suggestions if user creates snapshots often
            if stype == "suggest_snapshot" and "snapshot" in key.lower():
                boost += conf * 0.06

            # Generic preference boost
            if ft == "preferred_workspace_patterns":
                boost += conf * 0.04

        return min(self.W_PERSONAL, boost)


class CoordinatorEngine:
    """Core coordinator logic — state aggregation, scored suggestions, feedback."""

    DEFAULT_COOLDOWNS = {
        "idle_workspace_resume": 300,
        "resume_workspace": 300,
        "group_files_into_workspace": 600,
        "repeated_switching": 120,
        "clipboard_available": 60,
        "suggest_snapshot": 900,
        "suggest_cleanup": 3600,
        "open_related_files": 600,
        "remote_workspace_available": 300,
        # Phase 10: Triage & Maintenance
        "duplicate_cleanup": 7200,
        "organize_files": 7200,
        "old_file_cleanup": 7200,
        "snapshot_before_cleanup": 3600,
    }

    def __init__(self, logger: EventLogger, bus, max_visible: int = 8):
        self.logger = logger
        self.bus = bus
        self._last_state: Dict = {}
        self._suggestion_cooldowns: Dict[str, float] = {}
        self._max_visible = max_visible
        self._scorer = SuggestionScorer(logger, bus)
        self._active_suggestions: Dict[str, Suggestion] = {}  # id -> Suggestion
        self._llm = LocalSummarizer(model="qwen2.5-coder:3b")
        self._ai_candidates: List[Suggestion] = []
        self._ai_lock = threading.Lock()
        self._ai_thread_running = True
        self._ai_thread = threading.Thread(target=self._ai_evaluation_loop, daemon=True)
        self._ai_thread.start()

        # Phase 7 Hardening: Behavior engine (fail-safe init)
        self._behavior: Optional[Any] = None
        if HAS_BEHAVIOR:
            try:
                self._behavior = BehaviorEngine(logger)
            except Exception:
                self._behavior = None

        # Phase 8 Hardening: Resource monitor (fail-safe init)
        self._resource_monitor = None
        if HAS_RESOURCE_MONITOR:
            try:
                self._resource_monitor = ResourceMonitor(logger)
            except Exception:
                self._resource_monitor = None

        # Phase 8 Hardening: Circuit breakers for key subsystems (fail-safe init)
        self._guards: Dict[str, Any] = {}
        if HAS_CIRCUIT_BREAKER:
            try:
                for name in ("dbus_workspace", "dbus_context", "dbus_memory", "llm_suggestions"):
                    guard = ComponentGuard(name, logger, failure_threshold=5, recovery_timeout_sec=60.0)
                    self._guards[name] = guard
                    SystemHealthRegistry().register(guard)
            except Exception:
                pass

        # Phase 8 Hardening: Performance tracer (fail-safe init)
        self._perf_tracer = None
        if HAS_PERF:
            try:
                self._perf_tracer = PerfTracer(logger)
            except Exception:
                self._perf_tracer = None

        # Phase 11: Automation engine (fail-safe init)
        self._automation_engine = None
        if HAS_AUTOMATION:
            try:
                self._automation_engine = AutomationEngine(event_logger=logger, bus=bus)
            except Exception:
                self._automation_engine = None

    # ── State Aggregation ──

    def aggregate_state(self) -> Dict:
        """Collect current system state from all available sources."""
        state = {
            "ts": _iso_now(),
            "active_workspace_id": None,
            "active_workspace_name": "",
            "active_app": "",
            "cpu_load": 0.0,
            "memory_usage": 0.0,
            "recent_activity_level": 0,
            "focus_change_count": 0,
            "recent_edit_count": 0,
            "stale_workspace_count": 0,
        }

        # 1. Active workspace
        try:
            ws_srv = self.bus.get("org.anion.v1.Workspace")
            ws_json = ws_srv.GetActiveWorkspace()
            if ws_json and ws_json != "{}":
                ws = json.loads(ws_json)
                state["active_workspace_id"] = ws.get("id")
                state["active_workspace_name"] = ws.get("name", "")
        except Exception:
            pass

        # 2. System load
        cpu, mem = self._read_system_load()
        state["cpu_load"] = cpu
        state["memory_usage"] = mem

        # 3. Recent activity level
        state["recent_activity_level"] = self._count_recent_events(minutes=5)

        # 4. Active app from context service
        try:
            ctx_srv = self.bus.get("org.anion.v1.Context")
            recent_json = ctx_srv.GetRecentContexts(1, "")
            recent = json.loads(recent_json)
            if recent:
                state["active_app"] = recent[0].get("active_app", "")
        except Exception:
            pass

        # 5. Focus change count (for file switching detection)
        state["focus_change_count"] = self._count_focus_changes(minutes=2)

        # 6. Recent edit events (for snapshot suggestion)
        state["recent_edit_count"] = self._count_edit_events(minutes=30)

        # 7. Stale workspace count (for cleanup suggestion)
        state["stale_workspace_count"] = self._count_stale_workspaces(hours=72)

        self._last_state = state
        return state

    def store_state(self, state: Dict):
        """Persist a state snapshot to the coordinator_state table."""
        try:
            with self.logger._lock:
                cur = self.logger._conn.cursor()
                cur.execute(
                    """INSERT INTO coordinator_state
                       (ts, active_workspace_id, active_app, cpu_load, memory_usage,
                        recent_activity_level, metadata)
                       VALUES (?,?,?,?,?,?,?)""",
                    (state["ts"],
                     state.get("active_workspace_id"),
                     state.get("active_app", ""),
                     state.get("cpu_load", 0.0),
                     state.get("memory_usage", 0.0),
                     state.get("recent_activity_level", 0),
                     json.dumps({
                         "workspace_name": state.get("active_workspace_name", ""),
                         "focus_changes": state.get("focus_change_count", 0),
                         "edit_count": state.get("recent_edit_count", 0),
                     }))
                )
                self.logger._conn.commit()
        except Exception as e:
            # Drop the transient error rather than crashing the tick
            pass

    def get_latest_state(self) -> Dict:
        """Read the most recent state from DB."""
        try:
            with self.logger._lock:
                cur = self.logger._conn.cursor()
                cur.execute("SELECT * FROM coordinator_state ORDER BY id DESC LIMIT 1")
                row = cur.fetchone()
                if row:
                    return dict(row)
        except Exception:
            pass
        return self._last_state or {}

    # ── Memory Facts Fetch ──

    def _fetch_memory_facts(self) -> List[Dict]:
        """Fetch relevant memory facts for personalization."""
        try:
            mem_srv = self.bus.get("org.anion.v1.Memory")
            facts_json = mem_srv.ListFacts("", 20)
            facts = json.loads(facts_json) if facts_json else []
            return facts if isinstance(facts, list) else []
        except Exception:
            return []

    # ── Scored Suggestion Rules ──

    def _ai_evaluation_loop(self):
        """Background thread invoking the LocalSummarizer organically every 60s."""
        while self._ai_thread_running:
            time.sleep(60) # async polling interval to avoid system lag
            
            try:
                state = self.aggregate_state()
                memory_facts = self._fetch_memory_facts()
                
                # Format prompt for the generic LLM
                prompt = (
                    "You are the Anion OS suggestion engine. You run in the background and suggest actions to the user based on their context.\n"
                    f"System State: {json.dumps(state)}\n"
                    f"Memory/Habits: {json.dumps(memory_facts)}\n"
                    "Provide a JSON list of strictly 0 to 3 suggestion objects. Each object MUST have these keys: 'type' (short string ID), 'message' (context-aware text), 'confidence' (float 0.1-0.9), 'action_id' (a unique string mapped to standard OS actions like resume_workspace or custom ones). Reply ONLY with the JSON array, nothing else."
                )
                
                response_str = self._llm.generate(prompt)
                
                # Try to parse the strictly defined JSON output
                # LLM wrappers may include markdown ticks
                raw_json = response_str.strip()
                if raw_json.startswith("```json"): raw_json = raw_json[7:]
                if raw_json.startswith("```"): raw_json = raw_json[3:]
                if raw_json.endswith("```"): raw_json = raw_json[:-3]
                
                data = json.loads(raw_json.strip())
                new_candidates = []
                
                for item in data:
                    if not isinstance(item, dict): continue
                    stype = item.get("type", "generic_suggestion")
                    conf = float(item.get("confidence", 0.5))
                    new_candidates.append(Suggestion(
                        id=str(uuid.uuid4()),
                        type=stype,
                        message=item.get("message", "System suggestion"),
                        confidence_score=conf,
                        source_rule="llm_generated",
                        created_at=_iso_now(),
                        metadata={"action_id": item.get("action_id", stype)}
                    ))
                
                with self._ai_lock:
                    self._ai_candidates = new_candidates
                    
            except Exception as e:
                # Log the actual parsing or LLM error
                print(f"[anion-coordinator] LLM background loop error: {e}")
                pass

    def evaluate_scored_suggestions(self, state: Dict) -> List[Suggestion]:
        """Run AI + deterministic cross-device rules, score, filter, and return sorted."""
        candidates: List[Suggestion] = []
        memory_facts = self._fetch_memory_facts()

        with self._ai_lock:
            candidates = list(self._ai_candidates)
            self._ai_candidates.clear()

        # ── Phase 9: Deterministic cross-device suggestion rules ──
        cross_device = self._generate_cross_device_suggestions(state)
        candidates.extend(cross_device)

        # ── Phase 10: Triage & maintenance suggestions ──
        triage_suggestions = self._generate_triage_suggestions(state)
        candidates.extend(triage_suggestions)

        # ── Score all candidates ──
        for s in candidates:
            s.confidence_score = self._scorer.score(
                s.type, state, state, memory_facts
            )

        # ── Filter: min score, cooldown, dedup ──
        filtered = self._filter_suggestions(candidates)

        # ── Sort by confidence descending ──
        filtered.sort(key=lambda s: s.confidence_score, reverse=True)

        # ── Max visible ──
        result = filtered[:self._max_visible]

        # ── Cache active suggestions ──
        for s in result:
            self._active_suggestions[s.id] = s

        # ── Emit events ──
        for s in result:
            try:
                self.logger.log_event("system", "system.suggestion_generated", {
                    "suggestion_id": s.id,
                    "type": s.type,
                    "confidence": round(s.confidence_score, 3),
                    "source_rule": s.source_rule,
                    "message": s.message[:200],
                })
            except Exception:
                pass

        return result

    def _generate_cross_device_suggestions(self, state: Dict) -> List[Suggestion]:
        """Phase 9: Deterministic cross-device suggestions.
        These always run alongside LLM to ensure critical sync events are surfaced.
        """
        suggestions = []

        # 1. Remote workspace available
        remote_ws = self._check_remote_workspaces()
        if remote_ws:
            device_name = remote_ws.get("device_name", remote_ws.get("device_id", "unknown"))
            ws_name = remote_ws.get("name", "workspace")
            suggestions.append(Suggestion(
                id=str(uuid.uuid4()),
                type="remote_workspace_available",
                message=f"Resume workspace \"{ws_name}\" from {device_name}",
                confidence_score=0.6,
                source_rule="cross_device_workspace",
                created_at=_iso_now(),
                metadata={
                    "workspace_id": remote_ws.get("id", 0),
                    "device_id": remote_ws.get("device_id", ""),
                    "device_name": device_name,
                    "action_id": "resume_workspace",
                },
            ))

        # 2. Clipboard available from another device
        remote_clip = self._check_remote_clipboard()
        if remote_clip:
            device_name = remote_clip.get("device_name", "unknown")
            content_type = remote_clip.get("content_type", "text")
            suggestions.append(Suggestion(
                id=str(uuid.uuid4()),
                type="clipboard_available",
                message=f"Clipboard ({content_type}) available from {device_name}",
                confidence_score=0.5,
                source_rule="cross_device_clipboard",
                created_at=_iso_now(),
                metadata={
                    "device_id": remote_clip.get("device_id", ""),
                    "device_name": device_name,
                    "content_type": content_type,
                    "action_id": "clipboard_available",
                },
            ))

        # 3. Recent activity on another device
        recent_device = self._check_recent_device_activity()
        if recent_device:
            device_name = recent_device.get("device_name", "unknown")
            suggestions.append(Suggestion(
                id=str(uuid.uuid4()),
                type="remote_workspace_available",
                message=f"Recent activity on {device_name}",
                confidence_score=0.35,
                source_rule="cross_device_activity",
                created_at=_iso_now(),
                metadata={
                    "device_id": recent_device.get("device_id", ""),
                    "device_name": device_name,
                    "action_id": "remote_workspace_available",
                },
            ))

        return suggestions

    def _check_recent_device_activity(self) -> Optional[Dict]:
        """Check if any trusted device was recently active (last 30 min)."""
        try:
            cutoff = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
            with self.logger._lock:
                cur = self.logger._conn.cursor()
                cur.execute(
                    """SELECT d.device_id, d.device_name, d.last_seen
                       FROM devices d
                       WHERE d.trust_level >= 1 AND d.last_seen >= ?
                       ORDER BY d.last_seen DESC LIMIT 1""",
                    (cutoff,)
                )
                row = cur.fetchone()
                if row:
                    return dict(row)
        except Exception:
            pass
        return None

    def _generate_triage_suggestions(self, state: Dict) -> List[Suggestion]:
        """Phase 10: Generate triage-based suggestions by querying the Triage service."""
        suggestions = []
        try:
            triage_srv = self.bus.get("org.anion.v1.Triage")
            raw = triage_srv.GetCleanupSuggestions("[]")
            triage_data = json.loads(raw) if raw else []
            for item in triage_data:
                if not isinstance(item, dict):
                    continue
                stype = item.get("type", "organize_files")
                msg = item.get("message", "Triage suggestion")
                suggestions.append(Suggestion(
                    id=str(uuid.uuid4()),
                    type=stype,
                    message=msg,
                    confidence_score=0.5,
                    source_rule="triage_engine",
                    created_at=_iso_now(),
                    metadata=item.get("data", {}),
                ))

                # If duplicates found, also suggest snapshot
                if stype == "duplicate_cleanup":
                    suggestions.append(Suggestion(
                        id=str(uuid.uuid4()),
                        type="snapshot_before_cleanup",
                        message="Create a snapshot before cleaning up duplicates",
                        confidence_score=0.4,
                        source_rule="triage_safety",
                        created_at=_iso_now(),
                        metadata={"reason": "pre_cleanup_safety"},
                    ))
        except Exception:
            # Triage service not available — silently skip
            pass
        return suggestions

    def _filter_suggestions(self, candidates: List[Suggestion]) -> List[Suggestion]:
        """Apply cooldown, dedup, and min-score filter."""
        now = time.time()
        result = []
        seen_types: Dict[str, bool] = {}

        for s in candidates:
            # Min score filter
            if s.confidence_score < self._scorer.MIN_SCORE:
                continue

            # Cooldown filter
            stype = s.type
            last = self._suggestion_cooldowns.get(stype, 0)
            cooldown = self.DEFAULT_COOLDOWNS.get(stype, 300)
            if now - last < cooldown:
                continue

            # Dedup: only one per type per evaluation cycle
            dedup_key = f"{stype}:{s.metadata.get('workspace_id', '')}:{s.metadata.get('device_id', '')}"
            if dedup_key in seen_types:
                continue
            seen_types[dedup_key] = True

            self._suggestion_cooldowns[stype] = now
            result.append(s)

        return result

    # ── Legacy evaluate_suggestions (for backward compat) ──

    def evaluate_suggestions(self, state: Dict) -> List[Dict]:
        """Backward-compatible: returns list of dicts."""
        scored = self.evaluate_scored_suggestions(state)
        return [s.to_dict() for s in scored]

    # ── Feedback Loop ──

    def record_feedback(self, suggestion_id: str, suggestion_type: str,
                        action: str, source_rule: str = "",
                        confidence_score: float = 0.0) -> bool:
        """Record user feedback on a suggestion."""
        if action not in ("accepted", "dismissed", "snoozed"):
            return False

        now = _iso_now()
        try:
            with self.logger._lock:
                cur = self.logger._conn.cursor()
                cur.execute(
                    """INSERT INTO suggestion_feedback
                       (suggestion_type, suggestion_id, action, source_rule, confidence_score, ts)
                       VALUES (?,?,?,?,?,?)""",
                    (suggestion_type, suggestion_id, action, source_rule, confidence_score, now)
                )
                self.logger._conn.commit()

            # Log event for observability
            event_name = f"suggestion.{action}"
            self.logger.log_event("system", event_name, {
                "suggestion_id": suggestion_id,
                "suggestion_type": suggestion_type,
                "action": action,
                "source_rule": source_rule,
                "confidence": confidence_score,
            })

            # Remove from active suggestions
            self._active_suggestions.pop(suggestion_id, None)
            return True
        except Exception:
            return False

    def get_dismissal_count(self, suggestion_type: str, window_hours: int = 24) -> int:
        """Get count of dismissals for a suggestion type within window."""
        try:
            cutoff = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=window_hours)).strftime("%Y-%m-%dT%H:%M:%SZ")
            with self.logger._lock:
                cur = self.logger._conn.cursor()
                cur.execute(
                    """SELECT COUNT(*) FROM suggestion_feedback
                       WHERE suggestion_type=? AND action='dismissed' AND ts >= ?""",
                    (suggestion_type, cutoff)
                )
                return cur.fetchone()[0]
        except Exception:
            return 0

    # ── Periodic Tick ──

    def tick(self) -> Dict:
        """Single coordinator tick: aggregate → store → suggest → behavior filter → emit."""
        # Phase 8 Hardening: Instrument tick latency
        _tick_t0 = time.time()

        state = self.aggregate_state()
        self.store_state(state)

        # Phase 8 Hardening: Resource-aware deferral (fail-safe)
        resource_state = None
        if self._resource_monitor:
            try:
                resource_state = self._resource_monitor.sample()
                load_level = resource_state.get("load_level", "nominal")
                state["load_level"] = load_level
                if load_level == "critical":
                    # Skip suggestion generation under critical load
                    suggestions = []
                else:
                    suggestions = self.evaluate_suggestions(state)
            except Exception:
                suggestions = self.evaluate_suggestions(state)
        else:
            suggestions = self.evaluate_suggestions(state)

        # Phase 7 Hardening: behavior-aware filtering (fail-safe)
        behavior_state = None
        if self._behavior:
            try:
                behavior_result = self._behavior.tick(suggestions)
                suggestions = behavior_result.get("visible", suggestions)
                behavior_state = {
                    "focus_state": behavior_result.get("focus_state", "active"),
                    "suppressed_count": behavior_result.get("suppressed_count", 0),
                    "queue_size": behavior_result.get("queue_size", 0),
                    "released_count": len(behavior_result.get("released", [])),
                }
            except Exception:
                pass  # fail-safe: suggestions unchanged

        try:
            log_meta = {
                "cpu_load": state["cpu_load"],
                "memory_usage": state["memory_usage"],
                "activity_level": state["recent_activity_level"],
            }
            if behavior_state:
                log_meta["behavior"] = behavior_state
            if resource_state:
                log_meta["load_level"] = resource_state.get("load_level", "nominal")
            self.logger.log_event("system", "system.state_updated", log_meta)
        except Exception:
            pass

        # Phase 11: Automation trigger evaluation (fail-safe)
        if self._automation_engine:
            try:
                self._automation_engine.evaluate_triggers(state, behavior_state)
            except Exception:
                pass  # fail-safe: never crash tick

        # Phase 8 Hardening: Record tick latency
        if self._perf_tracer:
            try:
                tick_ms = (time.time() - _tick_t0) * 1000.0
                self._perf_tracer.record("coordinator.tick", tick_ms)
            except Exception:
                pass

        result = {"state": state, "suggestions": suggestions}
        if behavior_state:
            result["behavior"] = behavior_state
        if resource_state:
            result["resource"] = {
                "load_level": resource_state.get("load_level", "nominal"),
                "cpu_percent": resource_state.get("cpu_percent", 0.0),
                "memory_percent": resource_state.get("memory_percent", 0.0),
            }
        return result

    def get_recent_suggestions(self, limit: int = 10) -> List[Dict]:
        """Read recent suggestions from the events table."""
        try:
            with self.logger._lock:
                cur = self.logger._conn.cursor()
                cur.execute(
                    "SELECT timestamp, metadata FROM events WHERE event='system.suggestion_generated' ORDER BY id DESC LIMIT ?",
                    (limit,))
                rows = cur.fetchall()
                results = []
                for row in rows:
                    meta = row["metadata"] if isinstance(row["metadata"], dict) else json.loads(row["metadata"] or "{}")
                    meta["ts"] = row["timestamp"]
                    results.append(meta)
                return results
        except Exception:
            return []

    def get_scored_suggestions(self, limit: int = 10) -> List[Dict]:
        """Get current scored suggestions (fresh evaluation)."""
        state = self.aggregate_state()
        scored = self.evaluate_scored_suggestions(state)
        return [s.to_dict() for s in scored[:limit]]

    # ── Helpers ──

    def _read_system_load(self) -> tuple:
        if HAS_PSUTIL:
            try:
                cpu = psutil.cpu_percent(interval=None)
                mem = psutil.virtual_memory().percent
                return (cpu, mem)
            except Exception:
                pass
        try:
            with open("/proc/loadavg", "r") as f:
                load1 = float(f.read().split()[0])
                cpu_count = os.cpu_count() or 1
                cpu_pct = min(100.0, (load1 / cpu_count) * 100.0)
            with open("/proc/meminfo", "r") as f:
                lines = f.readlines()
                mem_total = mem_avail = 0
                for line in lines:
                    if line.startswith("MemTotal:"):
                        mem_total = int(line.split()[1])
                    elif line.startswith("MemAvailable:"):
                        mem_avail = int(line.split()[1])
                mem_pct = ((mem_total - mem_avail) / max(mem_total, 1)) * 100.0 if mem_total else 0.0
            return (round(cpu_pct, 1), round(mem_pct, 1))
        except Exception:
            return (0.0, 0.0)

    def _count_recent_events(self, minutes: int = 5) -> int:
        cutoff = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")
        try:
            with self.logger._lock:
                cur = self.logger._conn.cursor()
                cur.execute("SELECT COUNT(*) FROM events WHERE timestamp >= ?", (cutoff,))
                return cur.fetchone()[0]
        except Exception:
            return 0

    def _count_focus_changes(self, minutes: int = 2) -> int:
        cutoff = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")
        try:
            with self.logger._lock:
                cur = self.logger._conn.cursor()
                cur.execute(
                    "SELECT COUNT(*) FROM events WHERE event='ctx.focus_changed' AND timestamp >= ?",
                    (cutoff,))
                return cur.fetchone()[0]
        except Exception:
            return 0

    def _count_edit_events(self, minutes: int = 30) -> int:
        """Count file edit/save events in the last N minutes."""
        cutoff = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")
        try:
            with self.logger._lock:
                cur = self.logger._conn.cursor()
                cur.execute(
                    """SELECT COUNT(*) FROM events
                       WHERE (event LIKE '%file_changed%' OR event LIKE '%file_saved%'
                              OR event LIKE '%modified%')
                       AND timestamp >= ?""",
                    (cutoff,))
                return cur.fetchone()[0]
        except Exception:
            return 0

    def _count_stale_workspaces(self, hours: int = 72) -> int:
        """Count workspaces inactive for N+ hours."""
        cutoff = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")
        try:
            with self.logger._lock:
                cur = self.logger._conn.cursor()
                cur.execute(
                    """SELECT COUNT(*) FROM workspaces
                       WHERE status='active' AND last_active_ts < ?""",
                    (cutoff,))
                return cur.fetchone()[0]
        except Exception:
            return 0

    def _check_remote_workspaces(self) -> Optional[Dict]:
        try:
            with self.logger._lock:
                cur = self.logger._conn.cursor()
                cur.execute(
                    """SELECT s.device_id, s.data_json, d.device_name
                       FROM sync_state s
                       LEFT JOIN devices d ON s.device_id = d.device_id
                       WHERE s.category='workspace_metadata' AND s.direction='incoming' AND s.status='completed'
                       ORDER BY s.ts DESC LIMIT 1"""
                )
                row = cur.fetchone()
                if row:
                    data = json.loads(row["data_json"]) if isinstance(row["data_json"], str) else row["data_json"]
                    if isinstance(data, list) and data:
                        ws = data[0]
                        ws["device_id"] = row["device_id"]
                        ws["device_name"] = row["device_name"] or row["device_id"]
                        return ws
        except Exception:
            pass
        return None

    def _check_remote_clipboard(self) -> Optional[Dict]:
        try:
            with self.logger._lock:
                cur = self.logger._conn.cursor()
                cur.execute(
                    """SELECT c.device_id, c.content_type, c.ts, d.device_name
                       FROM clipboard_state c
                       LEFT JOIN devices d ON c.device_id = d.device_id
                       ORDER BY c.ts DESC LIMIT 1"""
                )
                row = cur.fetchone()
                if row:
                    return {
                        "device_id": row["device_id"],
                        "device_name": row["device_name"] or row["device_id"],
                        "content_type": row["content_type"],
                        "ts": row["ts"],
                    }
        except Exception:
            pass
        return None


class AnionCoordinatorService:
    """
    <node>
      <interface name='org.anion.v1.Coordinator'>
        <method name='GetSystemState'>
          <arg type='s' name='result' direction='out'/>
        </method>
        <method name='GetSuggestions'>
          <arg type='i' name='limit' direction='in'/>
          <arg type='s' name='result' direction='out'/>
        </method>
        <method name='GetScoredSuggestions'>
          <arg type='i' name='limit' direction='in'/>
          <arg type='s' name='result' direction='out'/>
        </method>
        <method name='DismissSuggestion'>
          <arg type='s' name='suggestion_id' direction='in'/>
          <arg type='s' name='suggestion_type' direction='in'/>
          <arg type='s' name='action' direction='in'/>
          <arg type='b' name='result' direction='out'/>
        </method>
        <method name='AcceptSuggestion'>
          <arg type='s' name='suggestion_id' direction='in'/>
          <arg type='s' name='suggestion_type' direction='in'/>
          <arg type='b' name='result' direction='out'/>
        </method>
        <method name='Tick'>
          <arg type='s' name='result' direction='out'/>
        </method>
        <method name='GetBehaviorState'>
          <arg type='s' name='result' direction='out'/>
        </method>
        <method name='GetSystemHealth'>
          <arg type='s' name='result' direction='out'/>
        </method>
        <method name='GetPerfReport'>
          <arg type='s' name='result' direction='out'/>
        </method>
        <signal name='StateUpdated'>
          <arg type='s' name='ts'/>
        </signal>
        <signal name='SuggestionGenerated'>
          <arg type='s' name='suggestion_json'/>
        </signal>
      </interface>
    </node>
    """
    StateUpdated = signal()
    SuggestionGenerated = signal()

    def __init__(self, engine: CoordinatorEngine):
        self.engine = engine

    def GetSystemState(self) -> str:
        state = self.engine.get_latest_state()
        return json.dumps(state)

    def GetSuggestions(self, limit: int) -> str:
        return json.dumps(self.engine.get_recent_suggestions(limit))

    def GetScoredSuggestions(self, limit: int) -> str:
        return json.dumps(self.engine.get_scored_suggestions(limit))

    def DismissSuggestion(self, suggestion_id: str, suggestion_type: str, action: str) -> bool:
        return self.engine.record_feedback(suggestion_id, suggestion_type, action)

    def AcceptSuggestion(self, suggestion_id: str, suggestion_type: str) -> bool:
        return self.engine.record_feedback(suggestion_id, suggestion_type, "accepted")

    def Tick(self) -> str:
        result = self.engine.tick()
        ts = result["state"].get("ts", "")
        GLib.idle_add(self.StateUpdated, ts)
        for s in result.get("suggestions", []):
            GLib.idle_add(self.SuggestionGenerated, json.dumps(s))
        return json.dumps(result)

    def GetBehaviorState(self) -> str:
        """Return current behavior state (focus, suppressed count, patterns)."""
        if self.engine._behavior:
            try:
                return json.dumps(self.engine._behavior.get_behavior_state())
            except Exception:
                pass
        return json.dumps({"focus_state": "active", "suppressed_count": 0, "pattern_count": 0})

    def GetSystemHealth(self) -> str:
        """Phase 8: Return aggregated system health from circuit breakers."""
        if HAS_CIRCUIT_BREAKER:
            try:
                return json.dumps(SystemHealthRegistry().get_system_health())
            except Exception:
                pass
        return json.dumps({"overall_healthy": True, "components": {}})

    def GetPerfReport(self) -> str:
        """Phase 8: Return performance instrumentation report."""
        if self.engine._perf_tracer:
            try:
                return json.dumps(self.engine._perf_tracer.get_perf_report())
            except Exception:
                pass
        return json.dumps({"histograms": {}, "bottlenecks": [], "trace_count": 0})


def _coordinator_tick(engine: CoordinatorEngine, service: AnionCoordinatorService) -> bool:
    """GLib timer callback."""
    try:
        result = engine.tick()
        ts = result["state"].get("ts", "")
        GLib.idle_add(service.StateUpdated, ts)
        for s in result.get("suggestions", []):
            GLib.idle_add(service.SuggestionGenerated, json.dumps(s))
    except Exception as e:
        print(f"[anion-coordinator] Tick error: {e}")
    return True


def main():
    print("[anion-coordinator] Starting (Phase 8B+8C)...")
    sys_path = os.path.dirname(os.path.abspath(__file__))
    if sys_path not in sys.path:
        sys.path.insert(0, sys_path)

    bus = SessionBus()
    logger = EventLogger()
    engine = CoordinatorEngine(logger, bus)
    service = AnionCoordinatorService(engine)
    bus.publish("org.anion.v1.Coordinator", service)

    logger.log_event("system", "coordinator.started", {"version": "8bc"})
    print("[anion-coordinator] D-Bus service org.anion.v1.Coordinator started.")

    # Run coordinator tick every 30 seconds
    GLib.timeout_add(30_000, _coordinator_tick, engine, service)

    loop = GLib.MainLoop()
    try:
        loop.run()
    except KeyboardInterrupt:
        print("[anion-coordinator] Stopping...")


if __name__ == "__main__":
    main()
