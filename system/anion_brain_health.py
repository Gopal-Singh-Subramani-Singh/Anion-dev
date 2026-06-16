#!/usr/bin/env python3
"""
anion_brain_health.py — Phase UX-K+++: Brain Health Backend

Provides real-time system introspection for the Anion Neural Atlas UI.
Aggregates subsystem health, latency, storage stats, event streams,
and dependency graphs into a unified brain snapshot.

APIs:
    get_brain_snapshot() -> full state for the brain UI
    get_nodes()          -> all subsystem nodes with health
    get_edges()          -> dependency connections
    get_events()         -> recent event stream
    check_subsystem(id)  -> detailed subsystem inspection
"""

from __future__ import annotations

import json
import os
import socket
import sqlite3
import time
from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any

from anion_neural_activity import get_engine

_engine = get_engine()
_last_processed_ts = 0.0


# ── Data Types ──

class SubsystemStatus(Enum):
    ACTIVE = "active"
    IDLE = "idle"
    DEGRADED = "degraded"
    DOWN = "down"


@dataclass
class StorageNode:
    """Represents a storage/DB node in the brain atlas."""
    id: str
    label: str
    path: str
    status: str = "healthy"
    rows: int = 0
    size_bytes: int = 0
    wal_enabled: bool = False
    used_by: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class SubsystemNode:
    """Represents a subsystem node in the brain atlas."""
    id: str
    label: str
    region: str  # core, awareness, memory, action, halo
    status: str = "active"
    health_pct: float = 100.0
    latency_ms: float = 0.0
    current_task: str = ""
    last_event: str = ""
    last_event_ago: str = ""
    feeds: list[str] = field(default_factory=list)
    uses_storage: list[str] = field(default_factory=list)
    error_reason: str = ""
    recovery_action: str = ""
    events_per_min: int = 0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class BrainEdge:
    """A dependency connection between two nodes."""
    source: str
    target: str
    edge_type: str = "dependency"  # dependency, data_flow, storage_link

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class BrainEvent:
    """A real system event for pulse rendering."""
    source_node: str
    target_node: str
    pulse_type: str  # assistant, semantic, resource, triage, time_travel
    label: str
    timestamp: float = 0.0
    path: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


# ── Daemon RPC Helper ──

DEFAULT_SOCK = os.path.expanduser(
    os.environ.get("ANIOND_SOCK", "~/.anion/aniond.sock")
)


def _daemon_call(op: str, payload: dict | None = None,
                 timeout: float = 5.0) -> dict[str, Any]:
    """Quick RPC to aniond."""
    req = {"op": op, "payload": payload or {}}
    raw = json.dumps(req, ensure_ascii=False).encode("utf-8")
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        s.connect(DEFAULT_SOCK)
        s.sendall(raw)
        resp = b""
        while True:
            chunk = s.recv(65536)
            if not chunk:
                break
            resp += chunk
        if not resp:
            return {"ok": False, "error": "empty"}
        return json.loads(resp.decode("utf-8", errors="replace"))
    except Exception as e:
        return {"ok": False, "error": str(e)}
    finally:
        try:
            s.close()
        except Exception:
            pass


# ── Storage Introspection ──

ANION_DIR = os.path.expanduser("~/.anion")
CONTEXT_DIR = os.path.join(ANION_DIR, "context")

STORAGE_DEFS = [
    {"id": "db_events", "label": "Event Log DB", "filename": "events.db",
     "dir": "context", "used_by": ["awareness", "core", "triage", "time_travel"]},
    {"id": "db_memory", "label": "Memory Items DB", "filename": "memory_items.db",
     "dir": "", "used_by": ["memory_db", "retrieval", "core"]},
    {"id": "db_aria", "label": "Aria Core DB", "filename": "aria.db",
     "dir": "", "used_by": ["core", "router"]},
    {"id": "db_audit", "label": "Audit DB", "filename": "audit.db",
     "dir": "", "used_by": ["audit", "suggestions", "triage"]},
    {"id": "db_timeline", "label": "Cross-device Timeline", "filename": "cross_device_timeline.db",
     "dir": "", "used_by": ["cross_device"]},
    {"id": "db_feedback", "label": "Feedback DB", "filename": "feedback_state.json",
     "dir": "", "used_by": ["core", "suggestions", "nudges"]},
    {"id": "db_models", "label": "Model Roles Config", "filename": "models_registry.json",
     "dir": "", "used_by": ["model_hub", "core", "prompt"]},
]


def _inspect_db(path: str) -> dict[str, Any]:
    """Get stats for a SQLite database file."""
    result = {"exists": False, "rows": 0, "size_bytes": 0, "wal_enabled": False, "status": "down"}
    if not os.path.exists(path):
        return result
    result["exists"] = True
    result["size_bytes"] = os.path.getsize(path)
    result["status"] = "healthy"

    if path.endswith(".db"):
        try:
            conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=2)
            conn.execute("PRAGMA journal_mode")
            jm = conn.execute("PRAGMA journal_mode").fetchone()
            result["wal_enabled"] = jm and jm[0] == "wal"

            tables = conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
            total = 0
            for (tbl,) in tables:
                try:
                    cnt = conn.execute(f"SELECT COUNT(*) FROM [{tbl}]").fetchone()
                    total += cnt[0] if cnt else 0
                except Exception:
                    pass
            result["rows"] = total
            conn.close()
        except Exception:
            result["status"] = "degraded"
    elif path.endswith(".json"):
        try:
            with open(path) as f:
                data = json.load(f)
            result["rows"] = len(data) if isinstance(data, (list, dict)) else 1
        except Exception:
            result["status"] = "degraded"

    return result


def get_storage_nodes() -> list[StorageNode]:
    """Inspect all known storage locations."""
    nodes = []
    for sdef in STORAGE_DEFS:
        if sdef["dir"]:
            path = os.path.join(ANION_DIR, sdef["dir"], sdef["filename"])
        else:
            path = os.path.join(ANION_DIR, sdef["filename"])

        info = _inspect_db(path)
        nodes.append(StorageNode(
            id=sdef["id"],
            label=sdef["label"],
            path=path,
            status=info["status"],
            rows=info["rows"],
            size_bytes=info["size_bytes"],
            wal_enabled=info.get("wal_enabled", False),
            used_by=sdef["used_by"],
        ))
    return nodes


# ── Subsystem Health Checks ──

def _check_daemon_alive() -> bool:
    """Check if aniond is responding."""
    resp = _daemon_call("ping", timeout=2)
    return resp.get("ok", False)


def _check_ollama_alive() -> bool:
    """Check if Ollama inference server is reachable."""
    try:
        import urllib.request
        req = urllib.request.Request("http://127.0.0.1:11434/api/tags", method="GET")
        resp = urllib.request.urlopen(req, timeout=2)
        return resp.status == 200
    except Exception:
        return False


def _time_ago(ts: float) -> str:
    """Human-readable time ago string."""
    if ts <= 0:
        return "never"
    diff = time.time() - ts
    if diff < 60:
        return f"{int(diff)}s ago"
    elif diff < 3600:
        return f"{int(diff / 60)}m ago"
    elif diff < 86400:
        return f"{int(diff / 3600)}h ago"
    return f"{int(diff / 86400)}d ago"


def get_subsystem_nodes() -> list[SubsystemNode]:
    """Build the full set of subsystem nodes with real health data."""

    daemon_alive = _check_daemon_alive()
    ollama_alive = _check_ollama_alive()

    # Try to get real context data
    ctx = {}
    if daemon_alive:
        resp = _daemon_call("awareness_context")
        if resp.get("ok"):
            ctx = resp.get("data", {})

    # Try to get recent events for activity tracking
    recent_events = []
    if daemon_alive:
        resp = _daemon_call("events_tail", {"n": 20})
        if resp.get("ok"):
            data = resp.get("data", [])
            if isinstance(data, dict) and "rows" in data:
                recent_events = data["rows"]
            elif isinstance(data, list):
                recent_events = data

    def _last_event_for(source_key: str) -> tuple[str, str]:
        """Find last event matching a source."""
        for ev in recent_events:
            src = ev.get("source", "")
            if source_key in src.lower():
                ts = ev.get("timestamp", 0)
                return ev.get("action", "")[:40], _time_ago(ts)
        return "", "no recent activity"

    # Build nodes with real data
    nodes = []

    # CORE
    core_status = "active" if daemon_alive else "down"
    core_err = "" if daemon_alive else "Daemon not responding"
    core_recovery = "" if daemon_alive else "Run: systemctl --user restart aniond"

    nodes.append(SubsystemNode(
        id="core", label="Assistant Core", region="core",
        status=core_status, health_pct=100 if daemon_alive else 0,
        latency_ms=0, current_task=ctx.get("active_window_title", "")[:30],
        feeds=["triage", "memory_db", "prompt"],
        uses_storage=["db_events", "db_memory"],
        error_reason=core_err, recovery_action=core_recovery,
    ))
    nodes.append(SubsystemNode(
        id="router", label="Request Router", region="core",
        status=core_status, health_pct=100 if daemon_alive else 0,
        feeds=["core", "intent"],
        uses_storage=["db_events"],
    ))

    model_status = "active" if ollama_alive else "degraded"
    model_err = "" if ollama_alive else "Ollama unavailable"
    model_recovery = "" if ollama_alive else "Run: ollama serve"
    nodes.append(SubsystemNode(
        id="prompt", label="Prompt Builder", region="core",
        status=model_status, health_pct=100 if ollama_alive else 30,
        feeds=["model_hub"],
        uses_storage=["db_models"],
        error_reason=model_err, recovery_action=model_recovery,
    ))
    nodes.append(SubsystemNode(
        id="intent", label="Intent Engine", region="core",
        status=core_status, health_pct=100 if daemon_alive else 0,
        feeds=["core"],
    ))

    # AWARENESS
    ev_label, ev_ago = _last_event_for("awareness")
    nodes.append(SubsystemNode(
        id="awareness", label="Awareness Engine", region="awareness",
        status="active" if ctx else "idle",
        health_pct=95 if ctx else 50,
        current_task=ctx.get("active_app", "")[:25],
        last_event=ev_label, last_event_ago=ev_ago,
        feeds=["router", "context"],
        uses_storage=["db_events"],
    ))
    nodes.append(SubsystemNode(
        id="context", label="Deep Context", region="awareness",
        status="active" if daemon_alive else "idle",
        feeds=["prompt", "core"],
        uses_storage=["db_events"],
    ))
    nodes.append(SubsystemNode(
        id="window", label="Window Awareness", region="awareness",
        status="active" if ctx.get("active_window_title") else "idle",
        health_pct=100 if ctx.get("active_window_title") else 60,
        current_task=ctx.get("active_window_title", "")[:30],
        feeds=["awareness"],
    ))
    ev_label, ev_ago = _last_event_for("resource")
    nodes.append(SubsystemNode(
        id="res_monitor", label="Resource Monitor", region="awareness",
        status="active",
        last_event=ev_label, last_event_ago=ev_ago,
        feeds=["awareness", "res_control"],
    ))

    # MEMORY
    nodes.append(SubsystemNode(
        id="memory_db", label="Memory DB", region="memory",
        status="active" if daemon_alive else "idle",
        feeds=["core", "retrieval"],
        uses_storage=["db_memory"],
    ))
    fuse_alive = os.path.ismount(os.path.expanduser("~/semantic"))
    # Fallback: check if the fuse process is at least running
    if not fuse_alive:
        try:
            import subprocess
            result = subprocess.run(["pgrep", "-f", "anion_fuse.py"], capture_output=True, timeout=2)
            fuse_alive = result.returncode == 0
        except Exception:
            pass
    nodes.append(SubsystemNode(
        id="semantic_fs", label="Semantic FS", region="memory",
        status="active" if fuse_alive else "idle",
        health_pct=100 if fuse_alive else 50,
        error_reason="" if fuse_alive else "FUSE not mounted (optional)",
        recovery_action="",
        feeds=["threads"],
        uses_storage=[],
    ))
    ev_label, ev_ago = _last_event_for("thread")
    nodes.append(SubsystemNode(
        id="threads", label="Semantic Threads", region="memory",
        status="active" if daemon_alive else "idle",
        last_event=ev_label, last_event_ago=ev_ago,
        feeds=["memory_db", "suggestions"],
        uses_storage=["db_events"],
    ))
    nodes.append(SubsystemNode(
        id="retrieval", label="Retrieval", region="memory",
        status="active" if daemon_alive else "idle",
        feeds=["core"],
        uses_storage=["db_memory", "db_events"],
    ))
    nodes.append(SubsystemNode(
        id="audit", label="Thread Audit", region="memory",
        status="active" if daemon_alive else "idle",
        feeds=["threads"],
        uses_storage=["db_audit"],
    ))

    # ACTION
    ev_label, ev_ago = _last_event_for("triage")
    nodes.append(SubsystemNode(
        id="triage", label="Triage", region="action",
        status="active" if daemon_alive else "idle",
        last_event=ev_label, last_event_ago=ev_ago,
        feeds=["desktop", "res_control", "time_travel"],
        uses_storage=["db_events"],
    ))
    ev_label, ev_ago = _last_event_for("desktop")
    nodes.append(SubsystemNode(
        id="desktop", label="Desktop Control", region="action",
        status="active" if ctx.get("active_app") else "idle",
        last_event=ev_label, last_event_ago=ev_ago,
        feeds=[],
    ))
    nodes.append(SubsystemNode(
        id="time_travel", label="Time Travel", region="action",
        status="active" if daemon_alive else "idle",
        feeds=[],
        uses_storage=["db_events"],
    ))
    nodes.append(SubsystemNode(
        id="res_control", label="Resource Control", region="action",
        status="active",
        feeds=[],
    ))

    # HALO / PRODUCT LAYER
    nodes.append(SubsystemNode(
        id="suggestions", label="Suggestions", region="halo",
        status="active" if daemon_alive else "idle",
        feeds=["nudges"],
    ))
    nodes.append(SubsystemNode(
        id="anticipation", label="Anticipation", region="halo",
        status="active" if daemon_alive else "idle",
        feeds=["intent"],
    ))
    sync_alive = os.path.exists(os.path.expanduser("~/.anion/sync"))
    # Also check if the cross-device timeline DB exists as a secondary signal
    if not sync_alive:
        sync_alive = os.path.exists(os.path.expanduser("~/.anion/cross_device_timeline.db"))
    nodes.append(SubsystemNode(
        id="cross_device", label="Cross-device", region="halo",
        status="active" if sync_alive else "idle",
        health_pct=100 if sync_alive else 50,
        error_reason="",
        recovery_action="",
        feeds=["desktop"],
        uses_storage=["db_timeline"],
    ))
    nodes.append(SubsystemNode(
        id="nudges", label="Nudges", region="halo",
        status="active" if daemon_alive else "idle",
        feeds=[],
    ))
    nodes.append(SubsystemNode(
        id="goals", label="Goals", region="halo",
        status="active" if daemon_alive else "idle",
        feeds=["router"],
    ))
    nodes.append(SubsystemNode(
        id="model_hub", label="Model Hub", region="halo",
        status=model_status,
        health_pct=100 if ollama_alive else 20,
        feeds=["core"],
        uses_storage=["db_models"],
        error_reason=model_err, recovery_action=model_recovery,
    ))

    # Apply real activity from engine
    for node in nodes:
        act = _engine.get_node_activity(node.id)
        if act:
            node.events_per_min = act.events_per_min
            if act.current_task:
                node.current_task = act.current_task
            if act.last_activity > 0:
                node.last_event_ago = _time_ago(act.last_activity)

    return nodes


def get_edges() -> list[BrainEdge]:
    """Return the full dependency graph."""
    return [
        BrainEdge("window", "awareness"),
        BrainEdge("res_monitor", "awareness"),
        BrainEdge("awareness", "router"),
        BrainEdge("context", "prompt"),
        BrainEdge("router", "core"),
        BrainEdge("intent", "core"),
        BrainEdge("prompt", "model_hub"),
        BrainEdge("model_hub", "core"),
        BrainEdge("core", "memory_db"),
        BrainEdge("memory_db", "retrieval"),
        BrainEdge("retrieval", "core"),
        BrainEdge("semantic_fs", "threads"),
        BrainEdge("threads", "memory_db"),
        BrainEdge("audit", "threads"),
        BrainEdge("core", "triage"),
        BrainEdge("triage", "desktop"),
        BrainEdge("triage", "res_control"),
        BrainEdge("triage", "time_travel"),
        BrainEdge("res_monitor", "res_control"),
        BrainEdge("threads", "suggestions"),
        BrainEdge("anticipation", "intent"),
        BrainEdge("suggestions", "nudges"),
        BrainEdge("goals", "router"),
        BrainEdge("cross_device", "desktop"),
    ]


def get_storage_edges(storage_nodes: list[StorageNode]) -> list[BrainEdge]:
    """Build edges from subsystems to their storage nodes."""
    edges = []
    for sn in storage_nodes:
        for user_id in sn.used_by:
            edges.append(BrainEdge(user_id, sn.id, edge_type="storage_link"))
    return edges


def get_recent_events(n: int = 10) -> list[BrainEvent]:
    """Convert real daemon events into pulse-ready BrainEvents."""
    global _last_processed_ts
    events = []
    resp = _daemon_call("events_tail", {"n": max(n, 50)})
    if not resp.get("ok"):
        return events

    raw = resp.get("data", [])
    if isinstance(raw, dict) and "rows" in raw:
        raw = raw["rows"]

    # Map source categories to node pairs and event_types
    SOURCE_MAP = {
        "desktop": ("awareness", "desktop", "assistant", "action_plan"),
        "fs_watch": ("semantic_fs", "threads", "semantic", "semantic_query"),
        "semantic_fs": ("semantic_fs", "threads", "semantic", "semantic_query"),
        "resource": ("res_monitor", "res_control", "resource", "resource_alert"),
        "triage": ("triage", "core", "triage", "action_plan"),
        "ai": ("core", "memory_db", "assistant", "assistant_request"),
        "intent": ("intent", "core", "assistant", "assistant_request"),
        "thread": ("threads", "memory_db", "semantic", "semantic_query"),
        "awareness": ("awareness", "router", "assistant", "assistant_request"),
        "time_travel": ("time_travel", "triage", "time_travel", "triage_snapshot"),
        "snapshot": ("time_travel", "core", "time_travel", "triage_snapshot"),
    }

    # Sort raw events chronologically
    try:
        raw = sorted(raw, key=lambda x: float(x.get("timestamp", 0)))
    except ValueError:
        pass

    new_events = []
    for ev in raw:
        try:
            ts = float(ev.get("timestamp", 0))
        except ValueError:
            ts = 0.0

        if ts <= _last_processed_ts:
            continue

        src = ev.get("source", "")
        action = ev.get("action", "")

        mapping = SOURCE_MAP.get(src)
        if mapping:
            src_node, tgt_node, pulse_type, eng_type = mapping
        else:
            src_node, tgt_node, pulse_type, eng_type = "core", "awareness", "assistant", "assistant_request"

        _engine.emit_event(eng_type, src_node, tgt_node, {"task": action[:30]})
        _last_processed_ts = ts

    # Get recent pulses from engine
    _engine.decay_activity()
    pulses = _engine.get_recent_pulses(limit=n)

    for p in pulses:
        # map back to BrainEvent
        events.append(BrainEvent(
            source_node=p["path"][0]["source"] if p["path"] else "core",
            target_node=p["path"][-1]["target"] if p["path"] else "awareness",
            pulse_type=p["event_type"].split("_")[0], # approximate pulse type mapping
            label=p["event_type"],
            timestamp=p["started_at"],
            path=p["path"]
        ))

    return events


def check_subsystem(subsystem_id: str) -> dict[str, Any] | None:
    """Deep inspection of a single subsystem."""
    nodes = get_subsystem_nodes()
    node = None
    for n in nodes:
        if n.id == subsystem_id:
            node = n
            break

    if not node:
        return None

    result = node.to_dict()

    # Add storage details
    storage_nodes = get_storage_nodes()
    result["storage_details"] = []
    for sn in storage_nodes:
        if subsystem_id in sn.used_by:
            result["storage_details"].append(sn.to_dict())

    # Add recent events for this subsystem
    all_events = get_recent_events(20)
    result["recent_events"] = [
        e.to_dict() for e in all_events
        if e.source_node == subsystem_id or e.target_node == subsystem_id
    ][:5]

    return result


def get_brain_snapshot() -> dict[str, Any]:
    """
    Complete brain snapshot for the Neural Atlas UI.
    This is the primary API called by the frontend.
    """
    t0 = time.time()

    subsystem_nodes = get_subsystem_nodes()
    storage_nodes = get_storage_nodes()
    dep_edges = get_edges()
    storage_edges = get_storage_edges(storage_nodes)
    events = get_recent_events(10)

    # Health summary
    active = sum(1 for n in subsystem_nodes if n.status == "active")
    degraded = sum(1 for n in subsystem_nodes if n.status == "degraded")
    down = sum(1 for n in subsystem_nodes if n.status == "down")
    idle = sum(1 for n in subsystem_nodes if n.status == "idle")
    total = len(subsystem_nodes)

    if down > 0:
        overall = "critical"
    elif degraded > 0:
        overall = "degraded"
    elif idle > total * 0.5:
        overall = "idle"
    else:
        overall = "healthy"

    # Current activity
    current_activity = "idle"
    if events:
        current_activity = events[0].label

    latency = round((time.time() - t0) * 1000, 1)

    return {
        "nodes": [n.to_dict() for n in subsystem_nodes],
        "storage": [s.to_dict() for s in storage_nodes],
        "edges": [e.to_dict() for e in dep_edges],
        "storage_edges": [e.to_dict() for e in storage_edges],
        "events": [e.to_dict() for e in events],
        "health": {
            "total": total,
            "active": active,
            "degraded": degraded,
            "down": down,
            "idle": idle,
            "overall": overall,
        },
        "current_activity": current_activity,
        "snapshot_latency_ms": latency,
        "timestamp": time.time(),
    }


# ── CLI Test ──

if __name__ == "__main__":
    import pprint
    snapshot = get_brain_snapshot()
    pprint.pprint(snapshot)
