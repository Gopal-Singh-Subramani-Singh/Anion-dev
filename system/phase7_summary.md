# Phase 7: Cross-Device Continuity & Long-Term Personal Memory

## Overview

Phase 7 extends Anion with local-first, privacy-first device identity,
structured sync, durable memory, and clipboard continuity.

All data remains local. Sync is peer-to-peer over trusted networks.
No cloud dependencies.

## New Components

### D-Bus Services

| Service | Bus Name | Purpose |
|---------|----------|---------|
| `anion_devices.py` | `org.anion.v1.Devices` | Device registry, trust levels, roles |
| `anion_sync.py` | `org.anion.v1.Sync` | Category-based state sync (LWW / append) |
| `anion_memory.py` | `org.anion.v1.Memory` | Durable facts, keyword relevance, auto-derivation |
| `anion_clipboard_sync.py` | `org.anion.v1.ClipboardSync` | Clipboard sync (opt-in, 64 KB cap, trust-gated) |

### Schema (anion_ct.py)

| Table | Purpose |
|-------|---------|
| `devices` | Device registry with trust_level, sync_enabled |
| `memory_facts` | Structured facts (type, key, value_json, confidence) |
| `sync_state` | Sync log (direction, category, status) |
| `clipboard_state` | Clipboard entries by device |

### Service Extensions

- **anion_workspace.py**: `ListRemoteWorkspaces`, `GetRemoteWorkspace`, `ResumeRemoteWorkspace`
- **anion_coordinator.py**: Rules for remote workspace + clipboard suggestions
- **anion_intent.py**: Memory facts injected into LLM planning context

### CLI Tools

| CLI | Commands |
|-----|----------|
| `anion_device_cli.py` | list, register, trust, untrust, role |
| `anion_memory_cli.py` | list, get, delete, derive |
| `anion_sync_cli.py` | status, log, enable, disable |
| `anion_workspace_cli.py` | +remote, +resume-remote |

## Verification

### Automated Tests

`test_phase7.py`: 37 tests, 112 assertions, all passing.

Categories tested: schema, devices, memory facts, sync, clipboard,
workspace extensions, coordinator integration, event observability.

### Manual D-Bus Testing (2026-03-28)

All 4 services tested live via `dbus-send`:

#### Devices (`org.anion.v1.Devices`)

| Test | Result |
|------|--------|
| `ListDevices` (initial) | `[]` → 2 devices after register |
| `RegisterDevice("anion-desktop", "desktop")` | ✅ id=1, `69d1543d...` |
| `RegisterDevice("anion-laptop", "laptop")` | ✅ id=2, `e5df9e0b...` |
| `RegisterDevice("my-phone", "laptop")` | ✅ id=3, `88762dcf...` |
| `TrustDevice` (desktop + laptop) | ✅ `true` |
| `SetDeviceRole → server` | ✅ `true` |
| `UntrustDevice → TrustDevice` cycle | ✅ `true` / `true` |
| `GetDevice` (trusted) | ✅ trust=1, sync=1 |
| Trust guard (unknown device) | ✅ `false` — rejected |

#### Memory (`org.anion.v1.Memory`)

| Test | Result |
|------|--------|
| `CreateFact("preference", "editor_theme", gruvbox)` | ✅ id=1, conf=0.95 |
| `CreateFact("observation", "primary_language", python)` | ✅ id=2, conf=0.8 |
| `CreateFact("habit", "work_hours", 09-17 UTC)` | ✅ id=3, conf=0.7 |
| `CreateFact("preference", "favorite_editor", vim)` | ✅ id=6, conf=0.9 |
| `ListFacts("")` | ✅ 6 facts returned |
| `ListFacts("preference")` | ✅ 2 preferences only |
| `GetRelevantFacts("python editor")` | ✅ Matched 3 facts by keyword |
| `GetFact(1)` | ✅ Returns editor_theme |
| `UpdateFact(1, neovim, 0.99)` | ✅ `true` |
| `DeleteFact(1)` | ✅ `true` |
| `DeriveFacts` | ✅ Derived `common_workspace_files` + `recurring_intent_keywords` |

#### Sync (`org.anion.v1.Sync`)

| Test | Result |
|------|--------|
| `GetSyncStatus` | ✅ 7 categories listed |
| `SetCategoryEnabled("workspace_metadata", true)` | ✅ `true` |
| `SetCategoryEnabled("clipboard", true/false)` | ✅ `true` |
| `SetGlobalEnabled(true)` | ✅ `true` |
| `ReceiveSync` (trusted laptop) | ✅ `ok: true, status: completed` |
| `ReceiveSync` (unknown device) | ✅ `"Device is not trusted"` — rejected |
| `GetSyncLog(10)` | ✅ 1 entry, direction=incoming |
| `SyncCategory("workspace_metadata")` | ✅ Exported 9 real workspaces |

#### Clipboard (`org.anion.v1.ClipboardSync`)

| Test | Result |
|------|--------|
| `IsEnabled` | ✅ `true` |
| `SetEnabled(true)` | ✅ `true` |
| `ReceiveClipboard` (trusted laptop) | ✅ `ok: true, clip_id: 1` |
| `ReceiveClipboard` (unknown device) | ✅ `"Device is not trusted"` — rejected |
| `GetRemoteClipboard` | ✅ `"Hello from my laptop!"` |
| `GetCurrentClipboard` | ✅ Returns local clipboard |
| `SyncClipboard` (empty clipboard) | ✅ `"Clipboard is empty"` — correct |
