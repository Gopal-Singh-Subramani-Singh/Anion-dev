# Anion Phase 9: Cross-Device Continuity — Refinement & Reliability

## Summary

Phase 9 makes Anion's cross-device sync predictable, transparent, safe, and consistent.
It builds on Phase 7's foundation (device identity, sync, memory, clipboard) without
redesigning the architecture or introducing cloud dependencies.

## What Changed

### 1. Sync Reliability & Idempotency (`anion_sync.py`)
- **Payload deduplication**: SHA256 hash of `(device_id, category, data_json)` prevents
  repeated syncs from duplicating state. 5-minute dedup window.
- **Sync cursor**: Per-device tracking via `sync_cursor` table. Each device has
  `last_synced_event_id`, `last_sync_ts`, success/failure counts.
- **Retry with backoff**: Failed syncs are enqueued in `sync_retry_queue` with
  exponential backoff (1s → 2s → 4s ... max 5 retries). Permanent failures logged.
- **4 new D-Bus methods**: `GetSyncDebug`, `GetConflictLog`, `GetSyncCursor`, `ForceResync`.

### 2. Conflict Resolution (Real)
Previously, `_apply_lww` and `_apply_append` were stubs. Now:
- **LWW (Last-Writer-Wins)**: Compares ISO timestamps. Newer remote data overwrites;
  older remote data is rejected. Every decision logged in `sync_conflicts`.
- **Merge** (memory_facts): `max(confidence)`, `max(usage_count)`, merge `value_json`
  keys with local taking precedence.
- **Append**: Deduplicates by content hash before appending.
- All conflicts recorded in `sync_conflicts` table with resolution details.

### 3. Device Trust — 3-Tier System (`anion_devices.py`)
- **Level 0 (Blocked)**: No sync, no communication.
- **Level 1 (Limited)**: Metadata-only categories (workspace_metadata, workspace_pointer,
  pinned_workspace, snapshot_metadata).
- **Level 2 (Full)**: All categories including clipboard and memory_facts.
- **Per-category controls**: `sync_categories` column on devices table. Each device can
  have specific categories enabled/disabled independently.
- New D-Bus methods: `LimitDevice`, `SetTrustLevel`, `SetDeviceSyncCategories`,
  `GetDeviceSyncCategories`.

### 4. Clipboard Continuity (`anion_clipboard_sync.py`)
- **History**: Last 20 entries per device (configurable). Automatic trimming.
- **Deduplication**: SHA256 content hash, 60-second dedup window per device.
- **Sanitization**: Null bytes stripped, UTF-8 validated.
- **Configurable limits**: `SetMaxSize` (1KB–1MB range), `max_history_per_device`.
- New D-Bus methods: `GetClipboardHistory`, `GetAllClipboardHistory`, `SetMaxSize`.

### 5. Memory Merge for Sync (`anion_memory.py`)
- `merge_remote_fact()`: If local fact exists → `max(confidence)`, `max(usage_count)`,
  merge value_json keys. If new → insert.
- `delete_synced_facts()`: Clean up all remotely-synced facts by source.
- Events: `memory.fact_merged`, `memory.synced_facts_deleted`.

### 6. Workspace Stability (`anion_workspace.py`)
- Remote workspace listing now includes device role, last_seen, trust_level.
- Resume returns structured summary: `{files_available, files_missing, total_files}`.
- Unresolved files include reason (`not_found`, `permission_denied`).
- `workspace_exists_locally()`: Prevents duplicate workspace creation during sync
  by checking name match and entity overlap (50% threshold).

### 7. Coordinator Integration (`anion_coordinator.py`)
- Deterministic cross-device suggestion rules run alongside LLM background loop:
  - "Resume workspace from &lt;device&gt;" when remote workspace has recent activity.
  - "Clipboard available from &lt;device&gt;" when remote clipboard is new.
  - "Recent activity on &lt;device&gt;" when a trusted device was active recently.

### 8. D-Bus Bridge (`anion_dbus_bridge.py`)
- 10 new proxy methods for UI access to sync debug, conflict log, clipboard history,
  device trust controls, and sync cursor state.

## Database Schema Additions

| Table | Purpose |
|-------|---------|
| `sync_cursor` | Per-device incremental sync tracking |
| `sync_conflicts` | Conflict resolution log |
| `sync_retry_queue` | Failed sync retry queue with backoff |

Migration: `devices.sync_categories` column added for per-device category controls.

## Test Coverage

50 test functions in `test_phase9.py`:
- Schema (5), Idempotency (3), Sync Cursor (3), Retry Logic (3)
- Conflict Resolution (5), Clipboard History (7), Device Trust (5)
- Workspace Stability (3), Memory Merge (3), Observability (4)
- Sync Status (3), Integration (3), Event Logging (4)

## Files Modified

| File | Change |
|------|--------|
| `anion_ct.py` | +3 tables, +1 column migration |
| `anion_sync.py` | Full rewrite with reliability features |
| `anion_devices.py` | 3-tier trust, per-category controls |
| `anion_clipboard_sync.py` | History, dedup, sanitization |
| `anion_memory.py` | Merge-aware sync methods |
| `anion_workspace.py` | Enhanced remote awareness, stability |
| `anion_coordinator.py` | Deterministic cross-device suggestions |
| `anion_dbus_bridge.py` | 10 new proxy methods |
| `test_phase9.py` | **NEW** — 50 test functions |
| `phase9_summary.md` | **NEW** — This document |
