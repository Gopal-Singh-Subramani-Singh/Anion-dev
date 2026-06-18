# Local Memory Engine

The Memory Engine (`system/anion_memory_engine.py`) is what transforms Anion from a stateless chatbot into an intelligent operating system that understands your workflow over months and years.

## Architecture

The system utilizes a dual-tier memory hierarchy:

### Tier 1: Working Memory (Context Window)
- **Implementation**: Ephemeral JSON objects and RAM.
- **Scope**: What you are doing *right now*. This includes the active browser tab, the files you have open in your IDE, your current working directory, and the last 15 messages in the ARIA conversation.
- **Lifecycle**: Cleared or summarized when the session ends or context limits are reached.

### Tier 2: Episodic Memory (SQLite WAL)
- **Implementation**: SQLite (in WAL mode) driven by `anion_memory_engine.py` and `anion_semantic.py`.
- **Scope**: Long-term facts, project architecture, user preferences, and historical terminal sessions.
- **Data Flow**: Powered by an in-process pub/sub event bus (`anion_message_bus.py`) and crash resilience checkpoints (`anion_recovery.py`). It continuously captures filesystem events (`anion_fs.py`, FUSE) and system observability without manual SQLite polling.

## The FUSE Semantic Filesystem

Anion exposes a virtual filesystem mounted at `~/semantic`. This is driven by `libfuse`.

Instead of navigating rigid directory trees, you can interact with virtual directories created dynamically by natural language.

### Example Usage
If you `cd` into `~/semantic/"Receipts from last month"`, the FUSE daemon queries the semantic SQLite index, locates conceptually related files, and projects them as symlinks.

Under the hood, the actual files remain safely in their original raw directories. The Semantic Filesystem is purely a projection layer that reads your intentions.

## Background Indexing

The indexing daemon runs via `inotify`. When a file is created or modified in monitored directories, Anion schedules a low-priority background task to read the file, extract entities, generate a semantic summary via a local LLM, and update the embedding database. This ensures search is always instant and accurate without slowing down your active work.
