# Graph Report - /home/aniondev/anion  (2026-04-19)

## Corpus Check
- 81 files · ~167,981 words
- Verdict: corpus is large enough that graph structure adds value.

## Summary
- 3977 nodes · 14420 edges · 22 communities detected
- Extraction: 43% EXTRACTED · 57% INFERRED · 0% AMBIGUOUS · INFERRED: 8280 edges (avg confidence: 0.6)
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

## God Nodes (most connected - your core abstractions)
1. `EventLogger` - 874 edges
2. `GraphEngine` - 237 edges
3. `CoordinatorEngine` - 184 edges
4. `DBusBridge` - 184 edges
5. `SemanticMemory` - 173 edges
6. `ExecutionEngine` - 159 edges
7. `WorkspaceEngine` - 152 edges
8. `FileMetadataStore` - 133 edges
9. `SemanticSystem` - 132 edges
10. `PerfTracer` - 130 edges

## Surprising Connections (you probably didn't know these)
- `Apply privacy redaction regexes to captured text.` --uses--> `EventLogger`  [INFERRED]
  /home/aniondev/anion/system/anion_ctx.py → /home/aniondev/anion/system/anion_ct.py
- `Try to extract a file path from a window title.` --uses--> `EventLogger`  [INFERRED]
  /home/aniondev/anion/system/anion_ctx.py → /home/aniondev/anion/system/anion_ct.py
- `Look up a file path in the files table and return its id.` --uses--> `EventLogger`  [INFERRED]
  /home/aniondev/anion/system/anion_ctx.py → /home/aniondev/anion/system/anion_ct.py
- `<node>       <interface name='org.anion.v1.Context'>         <method name='GetRe` --uses--> `EventLogger`  [INFERRED]
  /home/aniondev/anion/system/anion_ctx.py → /home/aniondev/anion/system/anion_ct.py
- `Debounced entry point — coalesces rapid AT-SPI events per app.` --uses--> `EventLogger`  [INFERRED]
  /home/aniondev/anion/system/anion_ctx.py → /home/aniondev/anion/system/anion_ct.py

## Communities

### Community 0 - "Community 0"
Cohesion: 0.01
Nodes (330): Reset the singleton (for testing only)., EventLogger, AnionGraphService, EventIngester, GraphEngine, _iso_now(), main(), _poll_tick() (+322 more)

### Community 1 - "Community 1"
Cohesion: 0.02
Nodes (227): AnionClipboardSyncService, ClipboardSyncEngine, _content_hash(), enabled(), _iso_now(), load_clipboard_config(), main(), Read current clipboard content from X11/Wayland. (+219 more)

### Community 2 - "Community 2"
Cohesion: 0.02
Nodes (165): CircuitBreaker, CircuitOpenError, ComponentGuard, _iso_now(), Record a successful call., Record a failed call., Manually reset the circuit breaker to closed state., Return circuit breaker statistics. (+157 more)

### Community 3 - "Community 3"
Cohesion: 0.01
Nodes (153): acceptSuggestion(), ActivityModel, ActivityRow, addGoal(), addMemory(), AnionBackend, approvePlan(), askAI() (+145 more)

### Community 4 - "Community 4"
Cohesion: 0.03
Nodes (169): Event, assert_not_root(), check_dangerous_command(), classify_action_risk(), compute_confidence(), ConfidenceRouter, ExecutionEngine, ExecutionResult (+161 more)

### Community 5 - "Community 5"
Cohesion: 0.02
Nodes (149): compute_content_hash(), _cosine_sim(), deterministic_fallback_embed(), HardenedMemorySystem, is_sensitive_path(), MemoryCache, ProceduralMemory, SHA-256 hash for deduplication. (+141 more)

### Community 6 - "Community 6"
Cohesion: 0.03
Nodes (186): _assert_localhost(), deterministic_fallback_embed(), deterministic_fallback_generate(), get_gateway(), InferenceResult, ModelInfo, ModelManager, ModelState (+178 more)

### Community 7 - "Community 7"
Cohesion: 0.02
Nodes (136): _el_rotate_jsonl(), DBusBridge, Remove cached proxy to force reconnect on next call., Parse a JSON string, returning empty dict/list on failure., Thread-safe D-Bus proxy cache with lazy connect and auto-reconnect.      Usage:, Check if a specific service is reachable., Return a list of service keys that are currently reachable., Get or create a proxy for the given service key. (+128 more)

### Community 8 - "Community 8"
Cohesion: 0.01
Nodes (131): Apply exponential decay to all patterns.          Should be called periodically, _clean_summary_output(), _cosine(), _el_run_summarizer(), _el_schedule_summarizer(), _el_store_summary(), Embedder, _extract_file_text() (+123 more)

### Community 9 - "Community 9"
Cohesion: 0.02
Nodes (116): Set local clipboard content., _coordinator_tick(), CoordinatorEngine, _iso_now(), main(), Suggestion, SuggestionScorer, AnionQoSService (+108 more)

### Community 10 - "Community 10"
Cohesion: 0.04
Nodes (168): BehaviorEngine, FocusDetector, FocusSignals, InterruptionController, _iso_now(), ProceduralAdapter, Get complete behavior state (for D-Bus / UI)., Full behavior tick: detect → adapt → filter → release.          Called by Coordi (+160 more)

### Community 11 - "Community 11"
Cohesion: 0.03
Nodes (80): AnionTriageService, _classify_file(), CleanupPlanner, DeduplicationEngine, _file_sha256(), _hamming_distance(), _is_safe_path(), _is_temp_file() (+72 more)

### Community 12 - "Community 12"
Cohesion: 0.03
Nodes (67): cmd_clear(), cmd_get(), cmd_list(), cmd_prune(), cmd_search(), AnionContextService, _cleanup_listeners(), extract_file_path_from_title() (+59 more)

### Community 13 - "Community 13"
Cohesion: 0.09
Nodes (10): AnionUI, Displays a custom, scrollable popup window with smart formatting., Render latest summaries into the Text widget., Clear nudges & attached actions (cooldowns) to re-trigger rules immediately., Enable/disable toolbar buttons while work is running., Adapter that uses the module-level run_bg() but gives your handler a uniform, Run fn() in a thread. Deliver result to on_done(res) in main thread., Run 'ollama pull' in a non-blocking thread. (+2 more)

### Community 14 - "Community 14"
Cohesion: 0.18
Nodes (18): agent_tick(), AgentControlServer, _detect_module_not_found(), _detect_repeated_nonzero(), _emit_nudge(), _ensure_parent_dir(), _events_tail(), _execute_active_plans() (+10 more)

### Community 15 - "Community 15"
Cohesion: 0.14
Nodes (7): _open_file_externally(), Gets the path from the currently selected table row., Cross-platform file open., Cross-platform reveal in folder., _reveal_in_folder(), SpotlightTUI, App

### Community 16 - "Community 16"
Cohesion: 0.4
Nodes (4): ask_vision_api(), capture_screen_base64(), Captures the screen and asks the ollamafreeapi to analyze it., Captures the primary monitor and returns it as a base64 encoded JPEG string.

### Community 17 - "Community 17"
Cohesion: 1.0
Nodes (2): call_agent(), main()

### Community 18 - "Community 18"
Cohesion: 1.0
Nodes (0): 

### Community 19 - "Community 19"
Cohesion: 1.0
Nodes (0): 

### Community 20 - "Community 20"
Cohesion: 1.0
Nodes (0): 

### Community 21 - "Community 21"
Cohesion: 1.0
Nodes (1): Access the model manager for state queries.

## Knowledge Gaps
- **237 isolated node(s):** `Simple UNIX-socket RPC call.      Designed to match your aniond.py server:`, `Convenience wrapper around call(). Uses the daemon's {"ok":...,"data":...} contr`, `Drop-in replacement for EventLogger that routes calls to AnionD.      Adapter su`, `Thin wrapper for the memory-layer RPC ops.     Can be used standalone or mixed i`, `Create a new goal. Returns the goal dict or None on failure.` (+232 more)
  These have ≤1 connection - possible missing edges or undocumented components.
- **Thin community `Community 18`** (2 nodes): `trigger_test_suggestions.py`, `trigger()`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Community 19`** (2 nodes): `test_daemon_contract.py`, `must()`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Community 20`** (1 nodes): `scratch_test.py`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.
- **Thin community `Community 21`** (1 nodes): `Access the model manager for state queries.`
  Too small to be a meaningful cluster - may be noise or needs more connections extracted.

## Suggested Questions
_Questions this graph is uniquely positioned to answer:_

- **Why does `EventLogger` connect `Community 0` to `Community 1`, `Community 2`, `Community 4`, `Community 7`, `Community 8`, `Community 9`, `Community 10`, `Community 11`, `Community 12`, `Community 13`, `Community 15`?**
  _High betweenness centrality (0.443) - this node is a cross-community bridge._
- **Why does `DBusBridge` connect `Community 7` to `Community 0`, `Community 1`, `Community 3`, `Community 4`, `Community 8`?**
  _High betweenness centrality (0.063) - this node is a cross-community bridge._
- **Why does `SemanticMemory` connect `Community 5` to `Community 0`, `Community 8`, `Community 2`?**
  _High betweenness centrality (0.042) - this node is a cross-community bridge._
- **Are the 805 inferred relationships involving `EventLogger` (e.g. with `FakeSignal` and `TestATSPI`) actually correct?**
  _`EventLogger` has 805 INFERRED edges - model-reasoned connections that need verification._
- **Are the 225 inferred relationships involving `GraphEngine` (e.g. with `EventLogger` and `Returns an EventLogger using a temporary DB.`) actually correct?**
  _`GraphEngine` has 225 INFERRED edges - model-reasoned connections that need verification._
- **Are the 157 inferred relationships involving `CoordinatorEngine` (e.g. with `Create an EventLogger with a temp database.` and `Initial state should be 'active'.`) actually correct?**
  _`CoordinatorEngine` has 157 INFERRED edges - model-reasoned connections that need verification._
- **Are the 118 inferred relationships involving `DBusBridge` (e.g. with `Allowed roots for reading files.      Priority:     1) ANION_FS_ROOTS (colon-sep` and `Safe, bounded snippet open.     Returns: {"ok": bool, "data": {...}} or {"ok": F`) actually correct?**
  _`DBusBridge` has 118 INFERRED edges - model-reasoned connections that need verification._