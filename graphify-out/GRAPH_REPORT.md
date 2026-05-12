# Graph Report - /home/aniondev/anion  (2026-05-02)

## Corpus Check
- 168 files · ~708,671 words
- Verdict: corpus is large enough that graph structure adds value.

## Summary
- 6918 nodes · 25831 edges · 91 communities detected
- Extraction: 37% EXTRACTED · 63% INFERRED · 0% AMBIGUOUS · INFERRED: 16376 edges (avg confidence: 0.61)
- Token cost: 0 input · 0 output

## Community Hubs (Navigation)
- [[_COMMUNITY_Community 0|Community 0]]
- [[_COMMUNITY_Community 1|Community 1]]
- [[_COMMUNITY_Community 2|Community 2]]
- [[_COMMUNITY_Community 3|Community 3]]
- [[_COMMUNITY_Community 4|Community 4]]
- [[_COMMUNITY_Community 5|Community 5]]
- [[_COMMUNITY_Community 6|Community 6]]
- [[_COMMUNITY_Community 7|Community 7]]
- [[_COMMUNITY_Community 8|Community 8]]
- [[_COMMUNITY_Community 9|Community 9]]
- [[_COMMUNITY_Community 10|Community 10]]
- [[_COMMUNITY_Community 11|Community 11]]
- [[_COMMUNITY_Community 12|Community 12]]
- [[_COMMUNITY_Community 13|Community 13]]
- [[_COMMUNITY_Community 14|Community 14]]
- [[_COMMUNITY_Community 15|Community 15]]
- [[_COMMUNITY_Community 16|Community 16]]
- [[_COMMUNITY_Community 17|Community 17]]
- [[_COMMUNITY_Community 18|Community 18]]
- [[_COMMUNITY_Community 19|Community 19]]
- [[_COMMUNITY_Community 20|Community 20]]
- [[_COMMUNITY_Community 21|Community 21]]
- [[_COMMUNITY_Community 22|Community 22]]
- [[_COMMUNITY_Community 23|Community 23]]
- [[_COMMUNITY_Community 24|Community 24]]
- [[_COMMUNITY_Community 25|Community 25]]
- [[_COMMUNITY_Community 26|Community 26]]
- [[_COMMUNITY_Community 27|Community 27]]
- [[_COMMUNITY_Community 28|Community 28]]
- [[_COMMUNITY_Community 29|Community 29]]
- [[_COMMUNITY_Community 30|Community 30]]
- [[_COMMUNITY_Community 31|Community 31]]
- [[_COMMUNITY_Community 32|Community 32]]
- [[_COMMUNITY_Community 33|Community 33]]
- [[_COMMUNITY_Community 34|Community 34]]
- [[_COMMUNITY_Community 35|Community 35]]
- [[_COMMUNITY_Community 36|Community 36]]
- [[_COMMUNITY_Community 37|Community 37]]
- [[_COMMUNITY_Community 38|Community 38]]
- [[_COMMUNITY_Community 39|Community 39]]
- [[_COMMUNITY_Community 40|Community 40]]
- [[_COMMUNITY_Community 41|Community 41]]
- [[_COMMUNITY_Community 42|Community 42]]
- [[_COMMUNITY_Community 43|Community 43]]
- [[_COMMUNITY_Community 44|Community 44]]
- [[_COMMUNITY_Community 45|Community 45]]
- [[_COMMUNITY_Community 46|Community 46]]
- [[_COMMUNITY_Community 47|Community 47]]
- [[_COMMUNITY_Community 48|Community 48]]
- [[_COMMUNITY_Community 49|Community 49]]
- [[_COMMUNITY_Community 50|Community 50]]
- [[_COMMUNITY_Community 51|Community 51]]
- [[_COMMUNITY_Community 52|Community 52]]
- [[_COMMUNITY_Community 53|Community 53]]
- [[_COMMUNITY_Community 54|Community 54]]
- [[_COMMUNITY_Community 55|Community 55]]
- [[_COMMUNITY_Community 56|Community 56]]
- [[_COMMUNITY_Community 57|Community 57]]
- [[_COMMUNITY_Community 58|Community 58]]
- [[_COMMUNITY_Community 59|Community 59]]
- [[_COMMUNITY_Community 60|Community 60]]
- [[_COMMUNITY_Community 61|Community 61]]
- [[_COMMUNITY_Community 62|Community 62]]
- [[_COMMUNITY_Community 63|Community 63]]
- [[_COMMUNITY_Community 64|Community 64]]
- [[_COMMUNITY_Community 65|Community 65]]
- [[_COMMUNITY_Community 66|Community 66]]
- [[_COMMUNITY_Community 67|Community 67]]
- [[_COMMUNITY_Community 68|Community 68]]
- [[_COMMUNITY_Community 69|Community 69]]
- [[_COMMUNITY_Community 70|Community 70]]
- [[_COMMUNITY_Community 71|Community 71]]
- [[_COMMUNITY_Community 72|Community 72]]
- [[_COMMUNITY_Community 73|Community 73]]
- [[_COMMUNITY_Community 74|Community 74]]
- [[_COMMUNITY_Community 75|Community 75]]
- [[_COMMUNITY_Community 76|Community 76]]
- [[_COMMUNITY_Community 77|Community 77]]
- [[_COMMUNITY_Community 78|Community 78]]
- [[_COMMUNITY_Community 79|Community 79]]
- [[_COMMUNITY_Community 80|Community 80]]
- [[_COMMUNITY_Community 81|Community 81]]
- [[_COMMUNITY_Community 82|Community 82]]
- [[_COMMUNITY_Community 83|Community 83]]
- [[_COMMUNITY_Community 84|Community 84]]
- [[_COMMUNITY_Community 85|Community 85]]
- [[_COMMUNITY_Community 86|Community 86]]
- [[_COMMUNITY_Community 87|Community 87]]
- [[_COMMUNITY_Community 88|Community 88]]
- [[_COMMUNITY_Community 89|Community 89]]
- [[_COMMUNITY_Community 90|Community 90]]

## God Nodes (most connected - your core abstractions)
1. `EventLogger` - 1006 edges
2. `NudgeEngine` - 411 edges
3. `SuggestionEngine` - 318 edges
4. `PresenceEngine` - 295 edges
5. `DBusBridge` - 266 edges
6. `PresenceState` - 265 edges
7. `NudgeEvent` - 247 edges
8. `GraphEngine` - 242 edges
9. `SemanticMemory` - 231 edges
10. `AnionBackend` - 209 edges

## Surprising Connections (you probably didn't know these)
- `ModelHub` --uses--> `Test curated model registry.`  [INFERRED]
  /home/aniondev/anion/system/model_hub.py → /home/aniondev/anion/system/test_phase_model_hub.py
- `ModelHub` --uses--> `Test hardware-aware model classification.`  [INFERRED]
  /home/aniondev/anion/system/model_hub.py → /home/aniondev/anion/system/test_phase_model_hub.py
- `ModelHub` --uses--> `Test role definitions completeness.`  [INFERRED]
  /home/aniondev/anion/system/model_hub.py → /home/aniondev/anion/system/test_phase_model_hub.py
- `ModelHub` --uses--> `Test ModelHub class logic.`  [INFERRED]
  /home/aniondev/anion/system/model_hub.py → /home/aniondev/anion/system/test_phase_model_hub.py
- `ModelHub` --uses--> `Test hardware detection.`  [INFERRED]
  /home/aniondev/anion/system/model_hub.py → /home/aniondev/anion/system/test_phase_model_hub.py

## Communities

### Community 0 - "Community 0"
Cohesion: 0.01
Nodes (525): agent_tick(), AgentControlServer, _detect_module_not_found(), _detect_repeated_nonzero(), _emit_nudge(), _events_tail(), _execute_active_plans(), _hash_short() (+517 more)

### Community 1 - "Community 1"
Cohesion: 0.01
Nodes (464): AssistantSessionMemory, build_grounded_response(), BehavioralPatternEngine, ContinuityEngine, Detects behavioral patterns from event log using pure logic (no LLM).      Patte, Get files accessed most frequently in the last N hours., Get workspaces most used around the given hour., Track last N intents, group similar ones, count repetitions. (+456 more)

### Community 2 - "Community 2"
Cohesion: 0.01
Nodes (462): BehaviorEngine, FocusDetector, FocusSignals, InterruptionController, _iso_now(), ProceduralAdapter, Get complete behavior state (for D-Bus / UI)., Full behavior tick: detect → adapt → filter → release.          Called by Coordi (+454 more)

### Community 3 - "Community 3"
Cohesion: 0.01
Nodes (324): Activation, ActivationEngine, A feature activation decision., Feature Activation Engine — makes features surface at the right moment., Validate an action. Returns (valid: bool, error: str)., Get active threads as virtual directory entries., Get files for a specific thread as virtual entries., Get files for a temporal view. (+316 more)

### Community 4 - "Community 4"
Cohesion: 0.01
Nodes (241): _el_rotate_jsonl(), AnionSemanticFS, main(), GraphEngine, Remove a specific edge by ID. Returns True if removed., Remove all edges involving an entity. Returns count removed., Decay all edge weights by factor. Remove edges below min_weight.         Returns, Get total number of graph edges. (+233 more)

### Community 5 - "Community 5"
Cohesion: 0.01
Nodes (177): _ensure_parent_dir(), _safe_unlink(), classify_message(), Starts the file watcher and the initial crawl in background threads., start_file_watcher(), start_rules_thread(), main(), tool_summary() (+169 more)

### Community 6 - "Community 6"
Cohesion: 0.02
Nodes (214): IndexTask, Filters events based on configured globs and directories., Handles file system events and puts tasks in the queue., Filters events based on configured globs and directories., WatcherEventHandler, compute_content_hash(), _cosine_sim(), HardenedMemorySystem (+206 more)

### Community 7 - "Community 7"
Cohesion: 0.02
Nodes (160): AnionAssistantService, AssistantSuggestion, main(), <node>       <interface name='org.anion.v1.Assistant'>         <method name='Cha, Fetch data from Memory, Context, Workspace, and Search., Classify message as 'command', 'query', or 'hybrid'., Process a chat message — Phase F canonical pipeline.          All requests route, Phase F: Common response finalization — history, logging, timing. (+152 more)

### Community 8 - "Community 8"
Cohesion: 0.02
Nodes (208): ActionRecord, ActionValidator, build_focus_mode_plan(), build_focus_plan(), build_move_plan(), EnvironmentPlan, Validates desktop actions before execution., Create an environment action plan (requires approval). (+200 more)

### Community 9 - "Community 9"
Cohesion: 0.01
Nodes (145): Remove cached proxy to force reconnect on next call., Parse a JSON string, returning empty dict/list on failure., Check if a specific service is reachable., Return a list of service keys that are currently reachable., Get or create a proxy for the given service key., AnionGraphService, EventIngester, _iso_now() (+137 more)

### Community 10 - "Community 10"
Cohesion: 0.03
Nodes (144): Event, assert_not_root(), check_dangerous_command(), classify_action_risk(), compute_confidence(), ConfidenceRouter, ExecutionEngine, ExecutionResult (+136 more)

### Community 11 - "Community 11"
Cohesion: 0.02
Nodes (84): Clear the suppression queue. Returns count of cleared items., AnionContextService, _cleanup_listeners(), extract_file_path_from_title(), get_app_name(), get_window_title(), _handle_text_event(), main() (+76 more)

### Community 12 - "Community 12"
Cohesion: 0.02
Nodes (85): Handle open for virtual files like __summary__., load_sync_config(), Load sync config from disk (which categories are enabled)., save_sync_config(), AnionTriageService, _classify_file(), CleanupPlanner, DeduplicationEngine (+77 more)

### Community 13 - "Community 13"
Cohesion: 0.03
Nodes (62): AwarenessEngine, AwarenessSnapshot, _get_active_window_xdotool(), _get_cpu_ram(), _get_idle_time_proc(), _get_idle_time_xprintidle(), _iso_now(), main() (+54 more)

### Community 14 - "Community 14"
Cohesion: 0.04
Nodes (86): AnionShell, append_history(), build_grounded_fs_prompt(), _cache_files_search_results(), _confirm_for_risk(), _dedupe_repeat_blocks(), _dedupe_repeated_blocks(), deterministic_nl_files_search() (+78 more)

### Community 15 - "Community 15"
Cohesion: 0.02
Nodes (53): Verify typography scale tokens., Each major view should use at most ~4 distinct font sizes (heading excluded)., Verify Main.qml uses design tokens instead of hardcoded values., Main.qml must reference DesignTokens., T alias for DesignTokens should be defined., Window should use tokens.radiusWindow instead of hardcoded 14., Should reference tokens.space* tokens., Should reference tokens.accentPrimary, tokens.textPrimary etc. (+45 more)

### Community 16 - "Community 16"
Cohesion: 0.02
Nodes (28): format_anion_status(), format_focus_context(), format_insight_preview(), format_nudge_preview(), format_session_duration(), format_status_emoji(), format_workspace_label(), Format nudge text into a one-line preview for the ambient bar.      Strips newli (+20 more)

### Community 17 - "Community 17"
Cohesion: 0.05
Nodes (47): Phase Cx: Cross-device continuity activation.          Covers all four triggers:, build_cross_device_suggestion(), CrossDeviceEngine, detect_cross_device_conflict(), detect_cross_device_resume(), _format_compare(), _format_time_ago(), get_device_id() (+39 more)

### Community 18 - "Community 18"
Cohesion: 0.06
Nodes (17): classify_model_for_hardware(), get_system_hardware(), Classify model suitability: 'recommended', 'usable', or 'heavy'., Return the curated model registry., Return current role -> model_id mapping., Assign a model to a role. Returns status dict., Get current system hardware info for recommendations., Find a registry entry by model ID. (+9 more)

### Community 19 - "Community 19"
Cohesion: 0.13
Nodes (7): AnionUI, human_ts(), Clear nudges & attached actions (cooldowns) to re-trigger rules immediately., Enable/disable toolbar buttons while work is running., Adapter that uses the module-level run_bg() but gives your handler a uniform, Run fn() in a thread. Deliver result to on_done(res) in main thread., run_bg()

### Community 20 - "Community 20"
Cohesion: 0.17
Nodes (7): _open_file_externally(), Gets the path from the currently selected table row., Cross-platform file open., Cross-platform reveal in folder., _reveal_in_folder(), SpotlightTUI, App

### Community 21 - "Community 21"
Cohesion: 0.22
Nodes (0): 

### Community 22 - "Community 22"
Cohesion: 1.0
Nodes (2): call_agent(), main()

### Community 23 - "Community 23"
Cohesion: 1.0
Nodes (0): 

### Community 24 - "Community 24"
Cohesion: 1.0
Nodes (0): 

### Community 25 - "Community 25"
Cohesion: 1.0
Nodes (0): 

### Community 26 - "Community 26"
Cohesion: 1.0
Nodes (0): 

### Community 27 - "Community 27"
Cohesion: 1.0
Nodes (0): 

### Community 28 - "Community 28"
Cohesion: 1.0
Nodes (0): 

### Community 29 - "Community 29"
Cohesion: 1.0
Nodes (1): Fetch model list from Ollama library. Uses 24h cache.

### Community 30 - "Community 30"
Cohesion: 1.0
Nodes (1): Fetch available tags (variants) for a model.

### Community 31 - "Community 31"
Cohesion: 1.0
Nodes (1): Convert library models to registry-compatible entries.          Expands each mod

### Community 32 - "Community 32"
Cohesion: 1.0
Nodes (1): Normalize a string to a valid PresenceState, defaulting to IDLE.

### Community 33 - "Community 33"
Cohesion: 1.0
Nodes (1): Count of events suppressed in the current focus session.

### Community 34 - "Community 34"
Cohesion: 1.0
Nodes (1): Access the model manager for state queries.

### Community 35 - "Community 35"
Cohesion: 1.0
Nodes (0): 

### Community 36 - "Community 36"
Cohesion: 1.0
Nodes (0): 

### Community 37 - "Community 37"
Cohesion: 1.0
Nodes (1): Create deterministic cache key.

### Community 38 - "Community 38"
Cohesion: 1.0
Nodes (1): Build a lightweight fingerprint from current context for cache keying.         C

### Community 39 - "Community 39"
Cohesion: 1.0
Nodes (1): Combined score: confidence × surprise weight.

### Community 40 - "Community 40"
Cohesion: 1.0
Nodes (0): 

### Community 41 - "Community 41"
Cohesion: 1.0
Nodes (1): Format seconds into human-readable relative time.

### Community 42 - "Community 42"
Cohesion: 1.0
Nodes (1): Format a file comparison view for conflict display.

### Community 43 - "Community 43"
Cohesion: 1.0
Nodes (0): 

### Community 44 - "Community 44"
Cohesion: 1.0
Nodes (0): 

### Community 45 - "Community 45"
Cohesion: 1.0
Nodes (0): 

### Community 46 - "Community 46"
Cohesion: 1.0
Nodes (0): 

### Community 47 - "Community 47"
Cohesion: 1.0
Nodes (0): 

### Community 48 - "Community 48"
Cohesion: 1.0
Nodes (0): 

### Community 49 - "Community 49"
Cohesion: 1.0
Nodes (1): Create a new agent goal.         Returns the full row as a dict.

### Community 50 - "Community 50"
Cohesion: 1.0
Nodes (1): Update a goal's status and/or notes.         Automatically sets completed_at whe

### Community 51 - "Community 51"
Cohesion: 1.0
Nodes (1): Return goals ordered by priority ASC, created_at DESC.         Optionally filter

### Community 52 - "Community 52"
Cohesion: 1.0
Nodes (1): Upsert a memory key. Last write always wins.         Returns the stored row as a

### Community 53 - "Community 53"
Cohesion: 1.0
Nodes (1): Read memory entries.         - key: exact match (returns 0 or 1 row)         - c

### Community 54 - "Community 54"
Cohesion: 1.0
Nodes (1): Delete a memory key. Returns True if the key existed and was deleted.

### Community 55 - "Community 55"
Cohesion: 1.0
Nodes (1): Record user feedback on an event.          Validates:           - event_id refer

### Community 56 - "Community 56"
Cohesion: 1.0
Nodes (1): Bulk-insert a list of step dicts for a goal (idempotent on step_index).

### Community 57 - "Community 57"
Cohesion: 1.0
Nodes (1): Update the status and result of a single step.         Also touches the parent g

### Community 58 - "Community 58"
Cohesion: 1.0
Nodes (1): Return all steps for a goal, ordered by step_index ASC.

### Community 59 - "Community 59"
Cohesion: 1.0
Nodes (1): Pure embedding search on events: compute query embedding, score against event_ve

### Community 60 - "Community 60"
Cohesion: 1.0
Nodes (1): Combine keyword (LIKE) and embedding scores.         - Pull kw hits from recent

### Community 61 - "Community 61"
Cohesion: 1.0
Nodes (1): Return (text, sha256, size, mtime). Truncates to max_bytes. Skips probable binar

### Community 62 - "Community 62"
Cohesion: 1.0
Nodes (1): Embedding search against file_vecs (top-k).

### Community 63 - "Community 63"
Cohesion: 1.0
Nodes (1): Expand one or more glob patterns and index each matching file.         Returns t

### Community 64 - "Community 64"
Cohesion: 1.0
Nodes (1): Two-lane file indexing:           - file_meta: always upsert (path/mtime/size/ex

### Community 65 - "Community 65"
Cohesion: 1.0
Nodes (1): Phase 4 semantic FS: Generate AI summaries for indexed files missing them.

### Community 66 - "Community 66"
Cohesion: 1.0
Nodes (1): Attach actions to the most recently inserted nudge; return action ids.

### Community 67 - "Community 67"
Cohesion: 1.0
Nodes (1): Run one action by id with safety checks. Returns execution record.

### Community 68 - "Community 68"
Cohesion: 1.0
Nodes (1): Scan last N events' metadata for file paths (keys like 'path', 'file', 'filepath

### Community 69 - "Community 69"
Cohesion: 1.0
Nodes (1): Retrieve top-k hybrid results from events, plus recent summaries if available,

### Community 70 - "Community 70"
Cohesion: 1.0
Nodes (1): Get recent events (default 20). Optionally filter by source types.

### Community 71 - "Community 71"
Cohesion: 1.0
Nodes (1): Summarize events for today (offset by N days) using the local summarizer.

### Community 72 - "Community 72"
Cohesion: 1.0
Nodes (1): Option A logger:           - `source` is strict: app/terminal/ai/system

### Community 73 - "Community 73"
Cohesion: 1.0
Nodes (1): Local LLM wrapper using OllamaGateway (Phase 4 hardened); otherwise a heuristic

### Community 74 - "Community 74"
Cohesion: 1.0
Nodes (1): Embedding client using OllamaGateway (Phase 4 hardened) with CLI fallback.

### Community 75 - "Community 75"
Cohesion: 1.0
Nodes (1): Phase 4: Route through centralized OllamaGateway.

### Community 76 - "Community 76"
Cohesion: 1.0
Nodes (1): A simple dataclass to pass tasks to the indexer thread.

### Community 77 - "Community 77"
Cohesion: 1.0
Nodes (1): Handles file system events and puts tasks in the queue.

### Community 78 - "Community 78"
Cohesion: 1.0
Nodes (1): A worker thread that processes file index tasks.

### Community 79 - "Community 79"
Cohesion: 1.0
Nodes (1): Starts the file watcher and the initial crawl in background threads.

### Community 80 - "Community 80"
Cohesion: 1.0
Nodes (1): Helper to extract text from PDFs using multiple methods.

### Community 81 - "Community 81"
Cohesion: 1.0
Nodes (1): Extracts text, handling PDFs and large files.

### Community 82 - "Community 82"
Cohesion: 1.0
Nodes (1): Strip any echoed context/prefaces and ensure bullet formatting.

### Community 83 - "Community 83"
Cohesion: 1.0
Nodes (1): Returns (enabled, cooldown_seconds). Supports prefix match for repeat-open:*.

### Community 84 - "Community 84"
Cohesion: 1.0
Nodes (1): One safe agent pass: read recent activity and emit nudges (no shell execution).

### Community 85 - "Community 85"
Cohesion: 1.0
Nodes (1): Thread-safe D-Bus proxy cache with lazy connect and auto-reconnect.      Usage:

### Community 86 - "Community 86"
Cohesion: 1.0
Nodes (1): Get or create a proxy for the given service key.

### Community 87 - "Community 87"
Cohesion: 1.0
Nodes (1): Remove cached proxy to force reconnect on next call.

### Community 88 - "Community 88"
Cohesion: 1.0
Nodes (1): Parse a JSON string, returning empty dict/list on failure.

### Community 89 - "Community 89"
Cohesion: 1.0
Nodes (1): Check if a specific service is reachable.

### Community 90 - "Community 90"
Cohesion: 1.0
Nodes (1): Return a list of service keys that are currently reachable.

## Knowledge Gaps
- **789 isolated node(s):** `Simple UNIX-socket RPC call.      Designed to match your aniond.py server:`, `Convenience wrapper around call(). Uses the daemon's {"ok":...,"data":...} contr`, `Drop-in replacement for EventLogger that routes calls to AnionD.      Adapter su`, `Thin wrapper for the memory-layer RPC ops.     Can be used standalone or mixed i`, `Create a new goal. Returns the goal dict or None on failure.` (+784 more)
  These have ≤1 connection - possible missing edges or undocumented components.
- **Thin community `Community 23`** (2 nodes): `test_daemon_contract.py`, `must()`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Community 24`** (2 nodes): `useAmbientState.ts`, `useAmbientState()`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Community 25`** (2 nodes): `useFirstExperience.ts`, `useFirstExperience()`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Community 26`** (2 nodes): `useAnticipation.ts`, `useAnticipation()`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Community 27`** (2 nodes): `main()`, `build.rs`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Community 28`** (1 nodes): `scratch_test.py`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Community 29`** (1 nodes): `Fetch model list from Ollama library. Uses 24h cache.`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Community 30`** (1 nodes): `Fetch available tags (variants) for a model.`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Community 31`** (1 nodes): `Convert library models to registry-compatible entries.          Expands each mod`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Community 32`** (1 nodes): `Normalize a string to a valid PresenceState, defaulting to IDLE.`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Community 33`** (1 nodes): `Count of events suppressed in the current focus session.`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Community 34`** (1 nodes): `Access the model manager for state queries.`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Community 35`** (1 nodes): `transform.py`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Community 36`** (1 nodes): `personality.py`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Community 37`** (1 nodes): `Create deterministic cache key.`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Community 38`** (1 nodes): `Build a lightweight fingerprint from current context for cache keying.         C`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Community 39`** (1 nodes): `Combined score: confidence × surprise weight.`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Community 40`** (1 nodes): `__init__.py`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Community 41`** (1 nodes): `Format seconds into human-readable relative time.`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Community 42`** (1 nodes): `Format a file comparison view for conflict display.`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Community 43`** (1 nodes): `vite.config.ts`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Community 44`** (1 nodes): `main.tsx`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Community 45`** (1 nodes): `App.tsx`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Community 46`** (1 nodes): `types.ts`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Community 47`** (1 nodes): `PresenceAvatar.tsx`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Community 48`** (1 nodes): `AmbientBar.tsx`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Community 49`** (1 nodes): `Create a new agent goal.         Returns the full row as a dict.`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Community 50`** (1 nodes): `Update a goal's status and/or notes.         Automatically sets completed_at whe`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Community 51`** (1 nodes): `Return goals ordered by priority ASC, created_at DESC.         Optionally filter`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Community 52`** (1 nodes): `Upsert a memory key. Last write always wins.         Returns the stored row as a`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Community 53`** (1 nodes): `Read memory entries.         - key: exact match (returns 0 or 1 row)         - c`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Community 54`** (1 nodes): `Delete a memory key. Returns True if the key existed and was deleted.`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Community 55`** (1 nodes): `Record user feedback on an event.          Validates:           - event_id refer`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Community 56`** (1 nodes): `Bulk-insert a list of step dicts for a goal (idempotent on step_index).`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Community 57`** (1 nodes): `Update the status and result of a single step.         Also touches the parent g`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Community 58`** (1 nodes): `Return all steps for a goal, ordered by step_index ASC.`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Community 59`** (1 nodes): `Pure embedding search on events: compute query embedding, score against event_ve`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Community 60`** (1 nodes): `Combine keyword (LIKE) and embedding scores.         - Pull kw hits from recent`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Community 61`** (1 nodes): `Return (text, sha256, size, mtime). Truncates to max_bytes. Skips probable binar`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Community 62`** (1 nodes): `Embedding search against file_vecs (top-k).`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Community 63`** (1 nodes): `Expand one or more glob patterns and index each matching file.         Returns t`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Community 64`** (1 nodes): `Two-lane file indexing:           - file_meta: always upsert (path/mtime/size/ex`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Community 65`** (1 nodes): `Phase 4 semantic FS: Generate AI summaries for indexed files missing them.`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Community 66`** (1 nodes): `Attach actions to the most recently inserted nudge; return action ids.`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Community 67`** (1 nodes): `Run one action by id with safety checks. Returns execution record.`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Community 68`** (1 nodes): `Scan last N events' metadata for file paths (keys like 'path', 'file', 'filepath`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Community 69`** (1 nodes): `Retrieve top-k hybrid results from events, plus recent summaries if available,`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Community 70`** (1 nodes): `Get recent events (default 20). Optionally filter by source types.`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Community 71`** (1 nodes): `Summarize events for today (offset by N days) using the local summarizer.`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Community 72`** (1 nodes): `Option A logger:           - `source` is strict: app/terminal/ai/system`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Community 73`** (1 nodes): `Local LLM wrapper using OllamaGateway (Phase 4 hardened); otherwise a heuristic`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Community 74`** (1 nodes): `Embedding client using OllamaGateway (Phase 4 hardened) with CLI fallback.`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Community 75`** (1 nodes): `Phase 4: Route through centralized OllamaGateway.`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Community 76`** (1 nodes): `A simple dataclass to pass tasks to the indexer thread.`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Community 77`** (1 nodes): `Handles file system events and puts tasks in the queue.`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Community 78`** (1 nodes): `A worker thread that processes file index tasks.`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Community 79`** (1 nodes): `Starts the file watcher and the initial crawl in background threads.`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Community 80`** (1 nodes): `Helper to extract text from PDFs using multiple methods.`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Community 81`** (1 nodes): `Extracts text, handling PDFs and large files.`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Community 82`** (1 nodes): `Strip any echoed context/prefaces and ensure bullet formatting.`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Community 83`** (1 nodes): `Returns (enabled, cooldown_seconds). Supports prefix match for repeat-open:*.`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Community 84`** (1 nodes): `One safe agent pass: read recent activity and emit nudges (no shell execution).`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Community 85`** (1 nodes): `Thread-safe D-Bus proxy cache with lazy connect and auto-reconnect.      Usage:`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Community 86`** (1 nodes): `Get or create a proxy for the given service key.`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Community 87`** (1 nodes): `Remove cached proxy to force reconnect on next call.`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Community 88`** (1 nodes): `Parse a JSON string, returning empty dict/list on failure.`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Community 89`** (1 nodes): `Check if a specific service is reachable.`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Community 90`** (1 nodes): `Return a list of service keys that are currently reachable.`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.

## Suggested Questions
_Questions this graph is uniquely positioned to answer:_

- **Why does `EventLogger` connect `Community 2` to `Community 0`, `Community 1`, `Community 3`, `Community 4`, `Community 5`, `Community 7`, `Community 9`, `Community 10`, `Community 11`, `Community 12`, `Community 13`, `Community 14`, `Community 19`, `Community 20`?**
  _High betweenness centrality (0.331) - this node is a cross-community bridge._
- **Why does `NudgeEngine` connect `Community 1` to `Community 3`, `Community 5`, `Community 7`, `Community 13`, `Community 16`?**
  _High betweenness centrality (0.040) - this node is a cross-community bridge._
- **Why does `SemanticThreadEngine` connect `Community 4` to `Community 0`, `Community 1`, `Community 3`, `Community 5`, `Community 6`, `Community 12`, `Community 17`?**
  _High betweenness centrality (0.039) - this node is a cross-community bridge._
- **Are the 937 inferred relationships involving `EventLogger` (e.g. with `BridgeState` and `BridgeHandler`) actually correct?**
  _`EventLogger` has 937 INFERRED edges - model-reasoned connections that need verification._
- **Are the 393 inferred relationships involving `NudgeEngine` (e.g. with `TestHackerPersona` and `TestCuriousEngineerPersona`) actually correct?**
  _`NudgeEngine` has 393 INFERRED edges - model-reasoned connections that need verification._
- **Are the 297 inferred relationships involving `SuggestionEngine` (e.g. with `BridgeState` and `BridgeHandler`) actually correct?**
  _`SuggestionEngine` has 297 INFERRED edges - model-reasoned connections that need verification._
- **Are the 273 inferred relationships involving `PresenceEngine` (e.g. with `BridgeState` and `BridgeHandler`) actually correct?**
  _`PresenceEngine` has 273 INFERRED edges - model-reasoned connections that need verification._