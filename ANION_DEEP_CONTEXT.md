# 🪐 Anion OS — Deep Architectural Context

This document provides a technical deep-dive into the internals of Anion OS. It is designed to give AI assistants a machine-level understanding of the system's schemas, interfaces, and logical flows.

---

## 🏛️ Conceptual Model: The Intelligence Loop

Anion operates as a **State-Inference-Action** loop:

1.  **Observation (Events)**: Filesystem changes, process starts, and user inputs are logged to the `events` table.
2.  **Inference (Context & Semantic)**: Background processes (`anion_coordinator`, `anion_semantic`) analyze events to create **Goal** records, **Semantic Edges**, and **Memory Facts**.
3.  **Awareness (Nudges)**: The system emits `nudges` (suggestions) when patterns (e.g., "Frequent open without commit") are detected.
4.  **Action (Intent)**: The user interacts via Natural Language. The `Intent Engine` decomposes queries into `Plans` (JSON), which are approved and executed via `Tools`.

---

## 🗄️ Database Schemas (v1.x)

The central database is `~/.anion/context/events.db`.

### 1. Events (The Primary Log)
```sql
CREATE TABLE events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  timestamp TEXT NOT NULL,
  source TEXT NOT NULL, -- terminal, app, ai, system
  event TEXT NOT NULL,
  metadata TEXT NOT NULL DEFAULT '{}',
  cpu REAL, mem REAL, net_in INTEGER, net_out INTEGER
);
```

### 2. Semantic File Metadata
```sql
CREATE TABLE semantic_file_metadata (
  file_id TEXT PRIMARY KEY,
  canonical_path TEXT NOT NULL UNIQUE,
  tags TEXT NOT NULL DEFAULT '[]',
  summary TEXT NOT NULL DEFAULT '',
  content_hash TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active','inactive')),
  linked_workspace_ids TEXT NOT NULL DEFAULT '[]',
  last_modified REAL NOT NULL,
  updated_at REAL NOT NULL
);
```

### 3. Semantic Relationships (The Graph)
```sql
CREATE TABLE semantic_relationships (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  src_file_id TEXT NOT NULL,
  src_type TEXT NOT NULL,
  dst_file_id TEXT NOT NULL,
  dst_type TEXT NOT NULL,
  relation_type TEXT NOT NULL CHECK(relation_type IN (
    'semantic_similarity', 'co_usage', 'workspace_membership', 'action_dependency'
  )),
  weight REAL NOT NULL DEFAULT 0.5,
  last_updated REAL NOT NULL
);
```

### 4. Triage & Actions
- `triage_scans`: Tracks directory maintenance runs.
- `triage_actions`: **Undo Log** for all automated file movements.
```sql
CREATE TABLE triage_actions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  action_type TEXT NOT NULL, -- move_to_trash, restore, delete
  source_path TEXT NOT NULL,
  dest_path TEXT,
  reason TEXT,
  status TEXT DEFAULT 'completed',
  created_at REAL NOT NULL
);
```

---

## 📡 D-Bus Interface Registry

Services are exposed on the **Session Bus** under `org.anion.v1.*`.

### `org.anion.v1.Search`
- `Search(query, limit) -> JSON`: Hybrid semantic/keyword search.
- `Similar(file_path, limit) -> JSON`: Pivot search for related files.

### `org.anion.v1.Intent`
- `CreatePlan(query) -> JSON`: Returns a multi-step task decomposition.
- `ApprovePlan(plan_id) -> Bool`: Marks plan for execution.
- `ExecutePlan(plan_id) -> Bool`: Starts background execution.

### `org.anion.v1.Workspace`
- `ListWorkspaces() -> JSON`: Current and historical file groups.
- `ResumeWorkspace(ws_id) -> JSON`: Restores environment state.
- `DetectWorkspaces() -> JSON`: Uses graph edges to suggest new clusters.

### `org.anion.v1.Sync` & `org.anion.v1.Devices`
- **Trust Tiers**: 0 (Blocked), 1 (Limited Metadata), 2 (Full Data).
- **Reliability**: Uses `sync_cursor` for incremental updates and exponential backoff for retries.

---

## 🐍 Usage Patterns for AI

### Log an Event (Compliant)
```python
from pydbus import SessionBus
import json, time

bus = SessionBus()
logger = bus.get("org.anion.v1.Context")
logger.LogEvent("terminal", "tool_executed", json.dumps({
    "tool": "graphify",
    "cwd": os.getcwd(),
    "status": "success"
}))
```

### Query the Graph
```python
graph = bus.get("org.anion.v1.Graph")
related = json.loads(graph.QueryRelated("/path/to/file.py", "file", 5))
# Returns list of dicts with {src_id, dst_id, relation_type, weight}
```

---

## 🛡️ Hardening & Safety Logic

- **Deterministic Fallback**: In `anion_memory_engine.py`, if the LLM embedder is offline, the system falls back to a deterministic `n-gram/hash` embedding to maintain index consistency.
- **Trash Protocol**: All deletions go to `~/.anion/trash/` with a corresponding entry in `triage_actions`.
- **Snapshots**: Before executing any `Intent` plan tagged as "destructive", the system attempts a filesystem snapshot via `org.anion.v1.Snapshots`.
