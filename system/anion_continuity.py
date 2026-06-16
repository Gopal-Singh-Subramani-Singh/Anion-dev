#!/usr/bin/env python3
"""
anion_continuity.py — Phase C: Memory & Continuity Engine

Provides cross-session memory by extending existing retrieval layer:
  1. Session Summary Generation (LLM or deterministic fallback)
  2. Session Resume Retrieval
  3. Behavioral Pattern Engine (pure logic, no LLM)
  4. Memory API (list, delete, reset, summary)

Stores all data as memory_items via assistant/retrieval.py.
No separate memory system — extends existing infrastructure.
"""

import json
import logging
import os
import sys
import threading
import time
from collections import Counter
from typing import Any

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from assistant.summary_engine import SummaryEngine

logger = logging.getLogger("anion-continuity")

# ═══════════════════════════════════════════════════════════════════════════
# Constants
# ═══════════════════════════════════════════════════════════════════════════

SESSION_IDLE_THRESHOLD_SEC = 1800   # 30 min idle = session end
SUMMARY_MAX_EVENTS = 100
SUMMARY_MAX_BULLETS = 5
PATTERN_WINDOW_HOURS = 3
PATTERN_MIN_FILE_COUNT = 3
INTENT_TRACK_LIMIT = 50
MEMORY_LIST_DEFAULT_LIMIT = 50


# ═══════════════════════════════════════════════════════════════════════════
# 1. Session Summary Engine
# ═══════════════════════════════════════════════════════════════════════════

def generate_session_summary_deterministic(
    events: list[dict],
    context: dict[str, Any],
) -> str:
    """Generate a deterministic session summary from events and context.

    Produces 3-5 bullet points covering:
      - What was worked on
      - What changed
      - What's unfinished

    No LLM needed — pure logic over structured event data.
    """
    if not events:
        return ""

    # Extract signals from events
    files_touched: Counter = Counter()
    apps_used: Counter = Counter()
    intents: list[str] = []
    errors: list[str] = []
    workspaces: Counter = Counter()

    for ev in events[:SUMMARY_MAX_EVENTS]:
        event_name = ev.get("event", "")
        meta_raw = ev.get("metadata", "{}")
        if isinstance(meta_raw, str):
            try:
                meta = json.loads(meta_raw)
            except Exception:
                meta = {}
        else:
            meta = meta_raw or {}

        # File activity
        if "fs." in event_name or "file" in event_name.lower():
            path = meta.get("path", "")
            if path:
                short = path.rsplit("/", 1)[-1] if "/" in path else path
                files_touched[short] += 1

        # Window focus
        if "window_focus" in event_name or "focus_changed" in event_name:
            app = meta.get("app", "")
            if app:
                apps_used[app] += 1

        # Intents
        if "intent" in event_name:
            query = meta.get("query", "") or meta.get("text", "")
            if query:
                intents.append(query[:80])

        # Errors
        if "error" in event_name.lower() or "stderr" in str(meta_raw).lower():
            err = meta.get("error", "") or meta.get("stderr", "")
            if err:
                errors.append(str(err)[:80])

        # Workspace
        ws = meta.get("workspace", "") or meta.get("workspace_id", "")
        if ws:
            workspaces[ws] += 1

    # Also pull from context
    ctx_workspace = context.get("workspace", "")
    ctx_files = context.get("recent_files", [])
    if ctx_workspace:
        workspaces[ctx_workspace] += 1
    for f in ctx_files[:5]:
        name = f.get("path", f) if isinstance(f, dict) else str(f)
        if name:
            short = name.rsplit("/", 1)[-1] if "/" in name else name
            files_touched[short] += 1

    # Build bullets
    bullets = []

    # Workspace bullet
    if workspaces:
        top_ws = workspaces.most_common(1)[0][0]
        bullets.append(f"Worked in the {top_ws} workspace")

    # Files bullet
    if files_touched:
        top_files = [f for f, _ in files_touched.most_common(3)]
        if len(top_files) == 1:
            bullets.append(f"Focused on `{top_files[0]}`")
        else:
            bullets.append(f"Touched files: {', '.join(f'`{f}`' for f in top_files)}")

    # Apps bullet
    if apps_used:
        top_apps = [a for a, _ in apps_used.most_common(2)]
        bullets.append(f"Used {', '.join(top_apps)}")

    # Intents bullet
    if intents:
        unique_intents = list(dict.fromkeys(intents))[:3]
        bullets.append(f"Requested: {'; '.join(unique_intents)}")

    # Errors / unfinished
    if errors:
        bullets.append(f"Encountered {len(errors)} error(s) during the session")

    # Session duration from context
    session_min = context.get("session_duration_minutes", 0)
    if session_min > 60:
        hours = session_min / 60
        bullets.append(f"Session lasted {hours:.1f} hours")

    if not bullets:
        return ""

    return "\n".join(f"• {b}" for b in bullets[:SUMMARY_MAX_BULLETS])


def validate_summary(text: str) -> bool:
    """Phase R: Validate that a summary is actually a summary, not leaked prompt.

    Returns False if the text looks like prompt leakage, instructions,
    or is too short/empty to be useful.
    """
    if not text or len(text.strip()) < 10:
        return False

    # Detect prompt leakage patterns
    leakage_markers = [
        "you are a concise",
        "you summarize",
        "summarize the session",
        "produce exactly",
        "format: one bullet",
        "be specific about files",
        "include: what was",
        "rules:",
        "no instructions",
        "no raw logs",
        "no repetition",
    ]
    text_lower = text.lower()
    for marker in leakage_markers:
        if marker in text_lower:
            return False

    # Must have at least one bullet or meaningful content
    has_bullets = "•" in text or "- " in text or "* " in text
    has_sentences = len(text.split()) >= 5
    if not has_bullets and not has_sentences:
        return False

    return True


def fallback_summary(events: list[dict], context: dict[str, Any]) -> str:
    """Phase R: Generate a minimal fallback summary from raw event signals.

    Used when LLM output fails validation. Extracts files and apps directly.
    """
    files = set()
    apps = set()

    for ev in events[:50]:
        meta_raw = ev.get("metadata", "{}")
        if isinstance(meta_raw, str):
            try:
                meta = json.loads(meta_raw)
            except Exception:
                meta = {}
        else:
            meta = meta_raw or {}

        path = meta.get("path", "")
        if path:
            short = path.rsplit("/", 1)[-1] if "/" in path else path
            files.add(short)

        app = meta.get("app", "")
        if app:
            apps.add(app)

    # Also from context
    for f in (context.get("recent_files") or [])[:5]:
        name = f.get("path", f) if isinstance(f, dict) else str(f)
        if name:
            short = name.rsplit("/", 1)[-1] if "/" in name else name
            files.add(short)

    bullets = []
    if files:
        bullets.append(f"Touched files: {', '.join(list(files)[:5])}")
    if apps:
        bullets.append(f"Used apps: {', '.join(list(apps)[:5])}")

    workspace = context.get("workspace", "")
    if workspace:
        bullets.append(f"Workspace: {workspace}")

    session_min = context.get("session_duration_minutes", 0)
    if session_min > 0:
        bullets.append(f"Session length: {int(session_min)} min")

    if not bullets:
        return ""

    return "\n".join(f"• {b}" for b in bullets)


def generate_session_summary_llm(
    events: list[dict],
    context: dict[str, Any],
    gateway=None,
) -> str | None:
    """Generate a session summary using the LLM. Returns None on failure."""
    if not gateway:
        return None

    # Phase R: Build CLEAN input — filter noisy/system spam
    filtered = [
        e for e in events[:50]
        if e.get("event", "") and e.get("event") not in ("aniond_rpc",)
    ]

    # Build a compact event digest for the prompt
    digest_lines = []
    for ev in filtered[:30]:
        event_name = ev.get("event", "")
        meta_raw = ev.get("metadata", "{}")
        if isinstance(meta_raw, str):
            try:
                meta = json.loads(meta_raw)
            except Exception:
                meta = {}
        else:
            meta = meta_raw or {}

        path = meta.get("path", "")
        app = meta.get("app", "")
        query = meta.get("query", "") or meta.get("text", "")
        line = event_name
        if path:
            line += f" ({path.rsplit('/', 1)[-1] if '/' in path else path})"
        if app:
            line += f" [{app}]"
        if query:
            line += f" \"{query[:60]}\""
        digest_lines.append(line)

    workspace = context.get("workspace", "unknown")
    digest = "\n".join(digest_lines[:25])

    # Phase R: STRICT PROMPT — no leak possible
    prompt = (
        f"Summarize this work session in the '{workspace}' workspace.\n"
        f"Events:\n{digest}\n\n"
        "Produce exactly 3-5 bullet points. Be specific about files and actions.\n"
        "Include: what was worked on, what changed, what's unfinished.\n"
        "Format: one bullet per line starting with '•'.\n"
        "Only output bullet points. No instructions. No raw logs."
    )

    try:
        result = gateway.generate(
            prompt=prompt,
            system_prompt="You summarize developer work sessions concisely.",
            options={"temperature": 0.2, "num_predict": 200},
            timeout=10.0,
        )
        if result.ok and result.output:
            output = result.output.strip()
            # Phase R: VALIDATE OUTPUT — never trust LLM blindly
            if validate_summary(output):
                return output
            else:
                logger.warning("LLM summary failed validation, using fallback")
    except Exception as e:
        logger.warning(f"LLM summary failed: {e}")

    return None


def generate_session_summary(
    events: list[dict],
    context: dict[str, Any],
    gateway=None,
) -> str:
    """Generate session summary with Phase R validation pipeline.

    Pipeline:
      1. Try LLM summary
      2. Validate LLM output (reject prompt leakage)
      3. If invalid → try deterministic summary
      4. If deterministic is empty → use fallback_summary
    """
    # Step 1+2: LLM with validation
    if gateway:
        llm_result = generate_session_summary_llm(events, context, gateway)
        if llm_result:
            return llm_result

    # Step 3: Deterministic summary
    det_result = generate_session_summary_deterministic(events, context)
    if det_result and validate_summary(det_result):
        return det_result

    # Step 4: Fallback
    return fallback_summary(events, context)


# ═══════════════════════════════════════════════════════════════════════════
# 2. Behavioral Pattern Engine (Pure Logic)
# ═══════════════════════════════════════════════════════════════════════════

class BehavioralPatternEngine:
    """Detects behavioral patterns from event log using pure logic (no LLM).

    Patterns:
      1. Repeated files — files accessed many times in a window
      2. Frequent workspace by time — workspace usage correlated with hour
      3. Recent intents — grouped similar intent queries
    """

    def __init__(self, event_logger=None):
        self._logger = event_logger

    def get_top_repeated_files(self, window_hours: int = PATTERN_WINDOW_HOURS) -> list[dict]:
        """Get files accessed most frequently in the last N hours."""
        if not self._logger:
            return []

        try:
            events = self._logger.events_tail(
                n=200, source="system", contains="fs.", exclude_telemetry=True
            )
        except Exception:
            return []

        file_counts: Counter = Counter()
        for ev in events:
            meta_raw = ev.get("metadata", "{}")
            if isinstance(meta_raw, str):
                try:
                    meta = json.loads(meta_raw)
                except Exception:
                    continue
            else:
                meta = meta_raw or {}
            path = meta.get("path", "")
            if path:
                file_counts[path] += 1

        results = []
        for path, count in file_counts.most_common(10):
            if count >= PATTERN_MIN_FILE_COUNT:
                short = path.rsplit("/", 1)[-1] if "/" in path else path
                results.append({
                    "path": path,
                    "name": short,
                    "count": count,
                })
        return results

    def get_frequent_workspace_by_time(self, hour: int | None = None) -> list[dict]:
        """Get workspaces most used around the given hour."""
        if not self._logger:
            return []

        import datetime as dt
        if hour is None:
            hour = dt.datetime.now().hour

        try:
            events = self._logger.events_tail(
                n=500, source="system", exclude_telemetry=True
            )
        except Exception:
            return []

        ws_hour_counts: Counter = Counter()
        for ev in events:
            meta_raw = ev.get("metadata", "{}")
            if isinstance(meta_raw, str):
                try:
                    meta = json.loads(meta_raw)
                except Exception:
                    continue
            else:
                meta = meta_raw or {}
            ws = meta.get("workspace", "") or meta.get("workspace_id", "")
            ts = ev.get("timestamp", "")
            if ws and ts and "T" in ts:
                try:
                    ev_hour = int(ts.split("T")[1].split(":")[0])
                    # Within ±2 hours of target
                    if abs(ev_hour - hour) <= 2 or abs(ev_hour - hour) >= 22:
                        ws_hour_counts[ws] += 1
                except Exception:
                    pass

        results = []
        for ws, count in ws_hour_counts.most_common(5):
            if count >= 3:
                results.append({"workspace": ws, "count": count, "hour": hour})
        return results

    def get_recent_intents(self, limit: int = INTENT_TRACK_LIMIT) -> list[dict]:
        """Track last N intents, group similar ones, count repetitions."""
        if not self._logger:
            return []

        try:
            events = self._logger.events_tail(
                n=200, contains="intent", exclude_telemetry=True
            )
        except Exception:
            return []

        intent_counts: Counter = Counter()
        for ev in events:
            meta_raw = ev.get("metadata", "{}")
            if isinstance(meta_raw, str):
                try:
                    meta = json.loads(meta_raw)
                except Exception:
                    continue
            else:
                meta = meta_raw or {}
            query = meta.get("query", "") or meta.get("text", "")
            if query:
                # Normalize: lowercase, first 3 words as group key
                words = query.lower().split()[:3]
                group_key = " ".join(words) if words else ""
                if group_key:
                    intent_counts[group_key] += 1

        results = []
        for intent, count in intent_counts.most_common(10):
            results.append({"intent": intent, "count": count})
        return results

    def get_all_patterns(self) -> dict[str, Any]:
        """Collect all behavioral patterns into a single dict."""
        return {
            "repeated_files": self.get_top_repeated_files(),
            "frequent_workspaces": self.get_frequent_workspace_by_time(),
            "recent_intents": self.get_recent_intents(),
        }

    def get_pattern_summaries(self) -> list[str]:
        """Get human-readable pattern summaries for prompt injection."""
        summaries = []
        patterns = self.get_all_patterns()

        for f in patterns.get("repeated_files", [])[:3]:
            summaries.append(
                f"User frequently edits `{f['name']}` ({f['count']} accesses)"
            )
        for ws in patterns.get("frequent_workspaces", [])[:2]:
            summaries.append(
                f"User often works in {ws['workspace']} around hour {ws['hour']}"
            )
        for intent in patterns.get("recent_intents", [])[:2]:
            if intent["count"] >= 3:
                summaries.append(
                    f"Recurring request: \"{intent['intent']}\" ({intent['count']}x)"
                )
        return summaries


# ═══════════════════════════════════════════════════════════════════════════
# 3. Continuity Engine (Orchestrator)
# ═══════════════════════════════════════════════════════════════════════════

class ContinuityEngine:
    """Orchestrates session memory, behavioral patterns, and memory API.

    Integrates with:
      - assistant/retrieval.py (MemoryRetrieval) for storage
      - anion_awareness.py (AwarenessEngine) for session signals
      - EventLogger for event history

    Usage:
        engine = ContinuityEngine(event_logger, retrieval, awareness)
        engine.on_session_end()          # Generate + store summary
        memories = engine.on_session_start()  # Retrieve last session
        engine.get_memory_summary()      # Memory API
    """

    def __init__(self, event_logger=None, retrieval=None, awareness=None,
                 gateway=None):
        self._logger = event_logger
        self._retrieval = retrieval
        self._awareness = awareness
        self._gateway = gateway
        self._patterns = BehavioralPatternEngine(event_logger)
        self._summary_engine = SummaryEngine()
        self._lock = threading.RLock()
        self._last_summary_time: float = 0.0
        self._summary_cooldown: float = 300.0  # 5 min between summaries

    # ── Session Lifecycle ──

    def on_session_end(self, reason: str = "idle") -> str | None:
        """Generate and store a session summary. Called on idle/shutdown."""
        now = time.time()
        with self._lock:
            if (now - self._last_summary_time) < self._summary_cooldown:
                return None
            self._last_summary_time = now

        # Gather events
        events = []
        if self._logger:
            try:
                events = self._logger.events_tail(
                    n=SUMMARY_MAX_EVENTS, exclude_telemetry=True
                )
            except Exception:
                pass

        # Gather context
        context = {}
        if self._awareness:
            try:
                context = self._awareness.get_context_dict()
            except Exception:
                pass

        if not events and not context:
            return None

        # Generate summary
        summary = generate_session_summary(events, context, self._gateway)
        if not summary:
            return None

        # Filter out redundant summaries
        workspace = context.get("workspace", "") or context.get("workspace_name", "")
        thread_id = context.get("active_thread", workspace)
        summary = self._summary_engine.process_summary(thread_id, summary)
        if not summary:
            return None

        # Store as memory item
        if self._retrieval:
            try:
                self._retrieval.store_memory_item(
                    kind="session_summary",
                    text=summary,
                    workspace=workspace or None,
                    metadata={
                        "reason": reason,
                        "event_count": len(events),
                        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                    },
                )
            except Exception as e:
                logger.error(f"Failed to store session summary: {e}")

        # Store behavioral patterns as memory items
        self._store_pattern_snapshots(workspace)

        # Log event
        if self._logger:
            try:
                self._logger.log_event("system", "continuity.session_summary", {
                    "reason": reason,
                    "summary_length": len(summary),
                    "workspace": workspace,
                })
            except Exception:
                pass

        return summary

    def on_session_start(self) -> dict[str, Any]:
        """Retrieve relevant memories for session resume.

        Returns dict with:
          - last_summary: str
          - patterns: list of pattern summaries
          - memories: list of retrieved memory items
        """
        result = {
            "last_summary": "",
            "patterns": [],
            "memories": [],
        }

        if not self._retrieval:
            return result

        # Retrieve last session summary
        try:
            workspace = ""
            if self._awareness:
                ctx = self._awareness.get_context_dict()
                workspace = ctx.get("workspace", "")

            memories = self._retrieval.retrieve_relevant_memories(
                query_text="last session summary",
                workspace=workspace or None,
                limit=3,
            )
            result["memories"] = memories

            # Find the most recent session_summary
            for m in memories:
                if m.get("kind") == "session_summary":
                    result["last_summary"] = m.get("text", "")
                    break
        except Exception as e:
            logger.warning(f"Failed to retrieve session memories: {e}")

        # Get behavioral patterns
        try:
            result["patterns"] = self._patterns.get_pattern_summaries()
        except Exception:
            pass

        return result

    def _store_pattern_snapshots(self, workspace: str = "") -> None:
        """Store current behavioral patterns as memory items."""
        if not self._retrieval:
            return

        patterns = self._patterns.get_all_patterns()

        # Store repeated files pattern
        repeated = patterns.get("repeated_files", [])
        if repeated:
            text = "Frequently edited files: " + ", ".join(
                f"{f['name']} ({f['count']}x)" for f in repeated[:5]
            )
            try:
                self._retrieval.store_memory_item(
                    kind="pattern",
                    text=text,
                    workspace=workspace or None,
                )
            except Exception:
                pass

        # Store workspace pattern
        ws_patterns = patterns.get("frequent_workspaces", [])
        if ws_patterns:
            text = "Workspace usage patterns: " + ", ".join(
                f"{ws['workspace']} around hour {ws['hour']}" for ws in ws_patterns[:3]
            )
            try:
                self._retrieval.store_memory_item(
                    kind="pattern",
                    text=text,
                    workspace=workspace or None,
                )
            except Exception:
                pass

    # ── Memory API ──

    def get_memory_summary(self) -> dict[str, Any]:
        """Get a summary of stored memory."""
        if not self._retrieval:
            return {"total_items": 0, "kinds": {}, "patterns": []}

        try:
            with self._retrieval._lock:
                conn = self._retrieval._get_conn()
                cur = conn.cursor()
                cur.execute("SELECT kind, COUNT(*) as cnt FROM memory_items GROUP BY kind")
                rows = cur.fetchall()
                kinds = {r["kind"]: r["cnt"] for r in rows}
                cur.execute("SELECT COUNT(*) FROM memory_items")
                total = cur.fetchone()[0]
        except Exception:
            return {"total_items": 0, "kinds": {}, "patterns": []}

        patterns = self._patterns.get_pattern_summaries()
        return {
            "total_items": total,
            "kinds": kinds,
            "patterns": patterns,
        }

    def list_memory_items(self, limit: int = MEMORY_LIST_DEFAULT_LIMIT) -> list[dict]:
        """List stored memory items."""
        if not self._retrieval:
            return []

        limit = max(1, min(limit, 200))
        try:
            with self._retrieval._lock:
                conn = self._retrieval._get_conn()
                cur = conn.cursor()
                cur.execute(
                    "SELECT id, kind, workspace, timestamp, text, metadata_json "
                    "FROM memory_items ORDER BY timestamp DESC LIMIT ?",
                    (limit,)
                )
                return [dict(r) for r in cur.fetchall()]
        except Exception:
            return []

    def delete_memory_item(self, item_id: str) -> bool:
        """Delete a specific memory item by ID."""
        if not self._retrieval:
            return False

        try:
            with self._retrieval._lock:
                conn = self._retrieval._get_conn()
                cur = conn.cursor()
                cur.execute("DELETE FROM memory_items WHERE id = ?", (item_id,))
                deleted = cur.rowcount > 0
                conn.commit()

            if deleted and self._logger:
                self._logger.log_event("system", "continuity.memory_deleted", {
                    "item_id": item_id,
                })
            return deleted
        except Exception:
            return False

    def reset_memory(self) -> int:
        """Delete all memory items. Returns count deleted."""
        if not self._retrieval:
            return 0

        try:
            with self._retrieval._lock:
                conn = self._retrieval._get_conn()
                cur = conn.cursor()
                cur.execute("SELECT COUNT(*) FROM memory_items")
                count = cur.fetchone()[0]
                cur.execute("DELETE FROM memory_items")
                conn.commit()

            if self._logger:
                self._logger.log_event("system", "continuity.memory_reset", {
                    "deleted_count": count,
                })
            return count
        except Exception:
            return 0

    # ── Pattern Access ──

    @property
    def patterns(self) -> BehavioralPatternEngine:
        return self._patterns

    def get_continuity_context(self) -> dict[str, Any]:
        """Get memory + patterns for prompt builder integration."""
        resume = self.on_session_start()
        return {
            "last_session_summary": resume.get("last_summary", ""),
            "relevant_memories": resume.get("memories", []),
            "patterns": resume.get("patterns", []),
        }
