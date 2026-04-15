# Phase 10: Trusted Automation & System Maintenance — Summary

Phase 10 adds safe, reversible, user-controlled filesystem maintenance
intelligence to Anion OS.

## What's New

### Triage Engine (`anion_triage.py`)
- **Incremental scanning** of ~/Downloads, ~/Documents, ~/Desktop
- **SHA-256 deduplication** with hash caching in triage_file_cache
- **Perceptual hashing** for image near-duplicates (Pillow, optional)
- **Filename+size similarity** for document near-duplicates
- **Old file detection** (configurable threshold, default 90 days)
- **Temp file detection** (.tmp, .bak, .swp, ~, .pyc)
- **Unorganized file detection** (loose files not in subdirectories)

### Deduplication System
- Exact duplicate groups by SHA-256
- Near-duplicate groups by perceptual hash + document similarity
- Preview mode: see what would happen before any action
- Three strategies: keep_newest, keep_largest, manual

### Safety & Reversibility
- **No automatic deletion** — all removals go to ~/.anion/trash/
- **Full undo system** — every action is recorded and reversible
- **System path protection** — /etc, /usr, /var, /boot etc. are never touched
- **Intent engine integration** — cleanup plans require user approval
- **Pre-cleanup snapshots** — suggested before any destructive action

### Automation Levels
- **Level 0** (default): Suggestions only, no automatic actions
- **Level 1**: Safe metadata operations only (tagging, grouping)

## Integration Points

| System | Integration |
|--------|------------|
| **D-Bus** | `org.anion.v1.Triage` — 14 methods, 2 signals |
| **Coordinator** | 4 new suggestion types: duplicate_cleanup, organize_files, old_file_cleanup, snapshot_before_cleanup |
| **Intent Engine** | Triage intent routes + 5 new tools in system prompt |
| **Exec Engine** | 5 new triage tools with path validation |
| **D-Bus Bridge** | 10 proxy methods for UI integration |
| **UI Backend** | TriageItemModel + 4 slots (scan, refresh, resolve, undo) |

## Files Modified/Created

| File | Change |
|------|--------|
| `anion_triage.py` | **NEW** — Core service (909 lines) |
| `anion_ct.py` | DB schema: 3 new tables |
| `anion_coordinator.py` | 4 suggestion types + triage suggestion generator |
| `anion_exec.py` | 5 triage tools |
| `anion_intent.py` | Triage intent routes + tools in system prompt |
| `anion_dbus_bridge.py` | Triage service + 10 proxy methods |
| `anion_ui_qt/backend.py` | TriageItemModel + 4 slots |
| `test_phase10.py` | **NEW** — 58 tests |

## Database Tables

- **triage_scans** — Scan tracking (path, status, file counts)
- **triage_file_cache** — File metadata cache (SHA-256, phash, mtime, atime, type)
- **triage_actions** — Full undo log (action_type, source/dest, status, timestamps)

## Test Results

```
58 passed in 4.49s
```

Coverage: schema, file classification, safety guards, scanning (incremental,
excludes, types), exact duplicates, near duplicates, cleanup (temp, unorganized,
suggestions, plans), trash (move/list/restore), undo (record/undo/can_undo/list/
double-undo), configuration, hashing, event emission, scan records, and full
integration workflow.

## Configuration

Stored in `~/.anion/triage_config.json`:
```json
{
  "triage_enabled": true,
  "triage_paths": ["~/Downloads", "~/Documents", "~/Desktop"],
  "triage_scan_interval": 3600,
  "cleanup_auto_level": 0,
  "cleanup_retention_days": 30,
  "old_file_threshold_days": 90
}
```

## Running the Service

```bash
.venv/bin/python anion_triage.py
```

Verify D-Bus registration:
```bash
busctl --user list | grep Triage
```
