# 🪐 Anion OS — Project Context

**Anion OS** is a local-first, AI-native operating system abstraction layer built on Linux. It transforms the standard OS experience into a coordinated intelligence loop where every file, action, and event is observable and semantically indexed.

---

## 🏗️ Core Architecture

Anion follows a **Service-Oriented Architecture** (SOA) where independent Python/Rust services communicate over a central D-Bus bridge.

### 1. Communication & Persistence
- **D-Bus (`pydbus`)**: All services publish interfaces under `org.anion.v1.*`.
- **Central Context Engine (`anion_ct.py`)**: A unified event logger and data store using SQLite (`events.db`).
- **D-Bus Bridge (`anion_dbus_bridge.py`)**: A proxy layer that makes all services accessible to the UI and external clients.

### 2. Intelligence Loop
- **Intent Engine (`anion_intent.py`)**: Interprets natural language into structured plans using local LLMs (Ollama).
- **Coordinator (`anion_coordinator.py`)**: An observe-only background loop that emits pattern-based suggestions (e.g., "Resume workspace?").
- **Planner (`anion_planner.py`)**: Handles complex multi-step task decomposition.

### 3. Semantic & Relationship Layer
- **Semantic File Layer (`anion_semantic.py`)**: Assigns stable identities to files and tracks metadata/tags.
- **Relationship Graph (`anion_graph.py`)**: Maintains a weighted graph of co-usage, similarity, and workspace membership.
- **Graphify Tool**: CLI for visualizing these relationships in the terminal.

---

## 🛠️ Key Components (Service Map)

| Service | Interface | Role |
|:---|:---|:---|
| **Memory** | `org.anion.v1.Memory` | Key-value store for facts, habits, and long-term state. |
| **Workspace** | `org.anion.v1.Workspace` | Logical grouping of files and session state for tasks. |
| **Triage** | `org.anion.v1.Triage` | Automated filesystem maintenance (dedup, organization). |
| **Sync** | `org.anion.v1.Sync` | P2P cross-device synchronization (idempotent, trusted). |
| **Snapshots** | `org.anion.v1.Snapshots` | Btrfs/standard file snapshots for "Time Travel" recovery. |
| **Execution** | `org.anion.v1.Exec` | Safe tool/command execution with path validation & undo support. |
| **Continuity** | `org.anion.v1.Devices` | Peer trust management (3-tier trust system). |

---

## 📜 Phase Log (Project Evolution)

Anion has been built in 10 hardening phases:
- **Phase 1-3**: Foundations (Feedback, Execution Safety, Memory Subsystem).
- **Phase 4**: AI Inference Layer hardening (Ollama integration, deterministic fallback).
- **Phase 5**: UI Layer & Qt Integration (Spotlight-style search, Qt backend).
- **Phase 6**: Semantic Layer (Graph intelligence, relationship tracking).
- **Phase 7**: Cross-Device Identity (Device pairing, sync architecture).
- **Phase 8-9**: Fleet Hardening (Idempotent sync, trust levels, conflict resolution).
- **Phase 10**: Automated Maintenance (Triage, deduplication, reversible actions).

---

## 🛡️ Developer Guidelines & Patterns

### 1. Local-Only & Privacy
- **Strict Rule**: No network calls except to local services (Ollama) or trusted p2p peers.
- **Data Privacy**: No data is sent to external clouds.

### 2. Safety & Reversibility
- **Undo Log**: All triage and destructive actions must be recorded in `triage_actions` or similar logs for full undo-ability.
- **Trash Protocol**: Never delete files directly; move them to `~/.anion/trash/`.
- **Snapshots**: Trigger a snapshot before high-risk system modifications.

### 3. Observability
- Every action MUST be logged as an event in the `EventLogger`.
- Events follow the `source.event` nomenclature (e.g., `fs.modified`, `intent.plan_created`).

### 4. Testing Convention
- Every phase includes a dedicated test suite (`test_phaseX.py`).
- Use `pytest` for verification.
- Hardening tests focus on edge cases, resource limits, and deterministic behavior.

---

## 📂 Directory Layout
- `system/`: Core services, CLI tools, and background daemons.
- `ui/`: Qt/TK based user interface components.
- `terminal/`: AI-enhanced shell wrappers and terminal tools.
- `core/`: (Optional) Base abstractions and shared utilities.
- `.anion_plugins/`: User-defined plugin extensions.
