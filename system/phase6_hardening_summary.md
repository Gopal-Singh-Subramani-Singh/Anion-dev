# Phase 6 Hardening: Semantic File Layer — Summary

## Overview

Phase 6 Hardening adds semantic meaning and relationships on top of existing Anion files.
It does **not** redesign the filesystem, replace the Linux file model, or introduce any
external services. All operations are local-only, deterministic, and performance-bounded.

## Architecture

```
┌──────────────────────────────────────────────────────────┐
│                  Semantic System Orchestrator              │
│  (SemanticSystem in anion_semantic.py)                     │
├──────┬────────────┬───────────────┬──────────────────────┤
│      │            │               │                      │
│  FileMetadata  Relationship   Embeddings    QueryEngine  │
│  Store         Graph          Integration                │
│      │            │               │              │       │
│  ┌───┴───┐   ┌───┴───┐    ┌─────┴─────┐   ┌────┴────┐  │
│  │ SQLite │   │ SQLite │    │ Phase 3   │   │ Hybrid  │  │
│  │ meta   │   │ edges  │    │ Memory    │   │ Scoring │  │
│  └───┬───┘   └───┬───┘    └─────┬─────┘   └─────────┘  │
│      │            │               │                      │
└──────┴────────────┴───────────────┴──────────────────────┘
               ▼                        ▼
        anion_ct.py (SQLite)     anion_memory_engine.py
```

## Components

### 1. File Identity (`FileIdentity`)
- **Stable ID**: SHA-256 of canonical absolute path
- **Path normalization**: resolves symlinks, removes redundant segments
- **Content hash**: SHA-256 of first 64KB for change detection
- **Security**: sensitive path filtering (SSH keys, .env, .key, .pem)

### 2. File Metadata Store (`FileMetadataStore`)
- Per-file metadata: file_id, canonical_path, tags, summary, workspace links
- Status tracking: active/inactive (soft-delete on removal)
- Idempotent: re-tracking same file with same content is a no-op
- Schema: `semantic_file_metadata` table

### 3. Semantic Relationship Graph (`SemanticRelationshipGraph`)
- **Relationship types**: semantic_similarity, co_usage, workspace_membership, action_dependency
- **Weights**: 0.0–1.0, clamped
- **Upsert**: adding same edge updates weight
- **Decay**: stale edges (>7 days) lose weight; below threshold removed
- **Caps**: max 200 edges/node, max 50,000 total edges
- **Schema**: `semantic_relationships` table with unique constraint

### 4. Semantic File Embeddings (`SemanticFileEmbeddings`)
- Reuses Phase 3 `SemanticMemory` — no duplicate storage
- File-level embedding via first 500-word chunk
- Graceful degradation if Phase 3 unavailable

### 5. Semantic Query Engine (`SemanticQueryEngine`)
Three query types:
- **Semantic search**: text query → vector similarity against file embeddings
- **Pivot search**: "files similar to this file" (excludes source)
- **Contextual search**: "files related to this workspace"

**Scoring formula**:
```
final_score = 0.50 × semantic_similarity
            + 0.30 × recency_score (exp decay, 30-day half-life)
            + 0.20 × graph_weight (avg relationship weight)
```

**Deterministic ranking**: `score DESC → last_modified DESC → file_id ASC`

### 6. Graph Engine Enhancements (`anion_graph.py`)
- `remove_edge()`: cleanup individual edges
- `remove_edges_for()`: cleanup all edges for an entity
- `decay_edges()`: reduce weights globally, remove sub-threshold
- `count_edges()`: monitoring
- Extended `EventIngester.TRACKED_EVENTS` with semantic + filesystem events

### 7. UI Integration (`backend.py`)
- `semanticRelatedFiles()`: files related to a given file
- `semanticContextFiles()`: files related to active workspace
- `semanticSearch()`: text-based semantic file search
- All methods use try/except → return empty JSON on any failure
- **No hard dependency** on semantic module — UI never breaks

### 7. Consistency Verification (`verify_consistency()`)
- Checks active metadata entries still point to real files on disk
- Detects and cleans orphaned relationships (references to inactive/missing entities)
- Idempotent: running twice produces the same result
- Returns detailed report with `checked_files`, `orphaned_metadata`, `orphaned_relationships`, `fixed` counts

### 8. Background Event Handler (`SemanticEventHandler`)
- Daemon thread that polls the event bus for fs/context/workspace events
- Triggers file tracking, deletion handling, and co-usage recording automatically
- Runs periodic consistency checks (every 5 minutes)
- Bounded: max 50 updates per cycle, never crashes the background thread
- Handles: `fs.modified`, `fs.created`, `fs.deleted`, `ctx.focus_changed`, `workspace.entity_added/removed`

### 9. Workspace & Action Relationship Methods
- `link_workspace_event()`: creates workspace ↔ event edges
- `link_file_action()`: creates file ↔ action edges
- All five entity type combinations supported: file↔file, file↔workspace, file↔event, file↔action, workspace↔event

## Performance Safeguards

| Safeguard | Value |
|-----------|-------|
| Max edges per node | 200 |
| Max total edges | 50,000 |
| Max updates per cycle | 50 |
| Query timeout | 5 seconds |
| Content hash cap | 64KB |
| Max chunks per file | 20 |
| Default result count | 10 |
| Max result count | 100 |

## Security

- Sensitive path filtering (SSH keys, .env, .key, .pem files)
- Path traversal prevention via canonical resolution
- No network calls (verified by test)
- Local-only SQLite storage

## Event Observability

All semantic operations emit events via the central event bus:
- `semantic.file_tracked` — new file registered
- `semantic.file_updated` — file metadata updated
- `semantic.file_removed` — file marked inactive
- `semantic.link_created` — new relationship edge
- `semantic.link_updated` — relationship weight changed
- `semantic.link_removed` — relationship removed
- `semantic.links_decayed` — batch decay/cleanup
- `semantic.query_executed` — search with latency and result count

## Test Coverage

86 tests across 11 categories:
- File Identity: path normalization, determinism, content hash, sensitivity
- Metadata Store: CRUD, idempotent tracking, workspace linking, reactivation
- Relationship Graph: edges, weights, decay, caps, event emission
- Query Engine: semantic/pivot/contextual search, determinism, bounds
- System Orchestrator: tracking, change handling, deletion, co-usage
- Performance: node edge cap, query timeout, update budget
- Security: sensitive paths, traversal prevention, local-only
- Graph Enhancement: remove_edge, decay_edges, count_edges
- Consistency Verification: clean state, orphaned metadata, orphaned relationships, idempotency
- Background Event Handler: fs events, focus co-usage, workspace events, start/stop, security filtering
- Workspace & Action Links: workspace↔event, file↔action, cross-entity combinations

## Known Limitations (v1)

1. File-level embedding uses first chunk only (not full mean pooling)
2. Contextual search requires workspace_membership edges to exist
3. No automatic co-usage tracking (must be triggered by event ingester)
4. Semantic similarity edges must be explicitly created
