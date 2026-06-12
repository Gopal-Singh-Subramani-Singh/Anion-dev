# ARIA / Anion — Session Change Report

**Date:** 2026-06-02
**Scope:** Single working session bringing ARIA closer to JARVIS-level, with
backend-only changes to the production stack and a parallel sandbox in `aria/`.

---

## 1. Session goals (in order)

1. Evaluate `SAGAR-TAMANG/friday-tony-stark-demo` for ARIA — concluded it's a
   thinner subset; recommend keeping our stack and only borrowing two ideas
   (MCP exposure, LiveKit voice) **deferred**.
2. Add five JARVIS-level features to ARIA: wake word, streaming TTS + barge-in,
   proactive layer, vision-in-loop, multi-agent dispatch — initially built into
   the new `aria/` sandbox stack.
3. Daemonize ARIA (`aria-backend.service`).
4. Discover that `aria/` is a **separate** stack from the production
   `ui/anion-shell` + `system/anion_http_bridge.py` daemon. Migrate the new
   features into the production stack with **no UI changes**.
5. Switch chat from cloud-routed (403'ing) to local routing.
6. Make vision use ollamafreeapi/bakllava as default (with local fallback) and
   work on Wayland.
7. Fix several bugs that surfaced during integration: model-hub roles file
   corruption, missing privacy-persistence methods, too-tight chat timeout,
   broken `import anion_vision` in the bridge.

---

## 2. New action kinds (production stack)

Added two new natural-language action kinds to
`system/assistant/aria_actions.py` so the existing voice composer in
`ui/anion-shell` can drive them without UI changes.

### `screen_query`
- Phrase examples that route here: "what's on my screen", "describe my
  screen", "look at my screen and tell me X", "what am I looking at".
- Dispatches to `anion_ui_qt.anion_vision.ask_vision_api(question)`.
- `risk: low`, no approval required (the screen-share permission is implicit
  on the host).
- Registered in `_LLM_FALLBACK_KINDS`, `_LLM_FALLBACK_META`, and
  `_LLM_FALLBACK_HINTS` so the AI policy fallback also picks it.

### `dispatch_skills`
- Phrase examples: "in parallel: A and B", "run these in parallel: A and B
  and C", "do A and B at the same time", "simultaneously: A; B".
- Splits the brief into sub-tasks, fuzzy-matches each against installed skill
  names, runs matched skills concurrently via `ThreadPoolExecutor` (max 4
  workers).
- Returns `ok_count`, list of unmatched briefs, per-task results.

Both branches added to `classify_action` (ordered before `_SUMMARIZE_RE` so
they don't get pre-empted) and to `execute_low_risk` dispatch.

---

## 3. Vision pipeline rewrite (`system/anion_ui_qt/anion_vision.py`)

Complete rewrite of the vision module:

| Aspect | Before | After |
|---|---|---|
| Default route | Local Ollama `llava:7b` | **OllamaFreeAPI / `bakllava:latest`** (free, no API key) |
| Fallback | none | Local Ollama `llava:7b` |
| Screen capture | `mss` only (X11) | Multi-backend chain: `grim` → `gnome-screenshot` → portal → `mss` (Wayland-aware) |
| Error reporting | raises | returns `"[Vision API Error] …"` strings so callers can branch |
| Configurability | hardcoded `llava:7b` | env vars: `ANION_VISION_LOCAL_MODEL`, `ANION_VISION_REMOTE_MODEL`, `ANION_VISION_LOCAL_FIRST`, `ANION_VISION_ALLOW_REMOTE`, `ANION_VISION_PORTAL_TIMEOUT` |

### `_capture_*` backends
- `_capture_grim` — Wayland-native subprocess to `grim -`, fast, no prompts.
- `_capture_gnome_screenshot` — `gnome-screenshot -f`, GNOME-friendly.
- `_capture_mss` — X11 baseline; only useful on X11 sessions.
- `_capture_portal` — last-resort `xdg-desktop-portal Screenshot` via `gdbus`,
  shows a permission dialog the first time per session.

`_capture_backends()` returns the right order based on `XDG_SESSION_TYPE`.

### `_ask_remote` (ollamafreeapi)
- Discovers servers for `bakllava:latest` via `OllamaFreeAPI.get_model_servers`.
- Calls each server's `ollama.Client(host=...).generate(images=[b64], …)` until
  one succeeds (the wrapper's own `chat()` doesn't pass `images`).

### `ask_vision_api()`
- Captures via the backend chain, then runs the configured route order
  (remote-first by default, local-first if `ANION_VISION_LOCAL_FIRST=1`).
- Returns the model text or a clear `[Vision API Error] …` aggregate string.

### Package marker
- Added `system/anion_ui_qt/__init__.py` so `from anion_ui_qt import anion_vision`
  works system-wide. Fixed the bridge's pre-existing
  `import anion_vision` (silently broken; ImportError swallowed by try/except)
  at `system/anion_http_bridge.py` `/api/system/awareness`.

---

## 4. Production stack — bridge + companion fixes

### `system/anion_http_bridge.py`
- **Cloud routing now honors env var**: `CompanionOrchestrator(cloud_enabled=...)`
  reads `ANION_CLOUD_ENABLED` (default `1`). Lets us disable cloud routing
  without restart-time code edits.
- **Vision endpoint now uses proper package import** (above).

### `system/assistant/companion_orchestrator.py`
- Added `import os` at module level (was being used inline before, cleaner now).
- **Privacy persistence**: `__init__` now calls `_load_privacy_settings()`
  which reads `~/.anion/companion_privacy.json` and applies persisted
  `cloud_enabled` to the model_router. `_save_privacy_settings()` writes
  the canonical form on every update.
- **`update_privacy_settings(settings)`** now mirrors the `cloud_enabled`
  flip onto `self.model_router.cloud_enabled` AND refreshes
  `self.state.model_info`. **Conversation history (`self._conversation`) is
  intentionally untouched** so the next turn after a cloud↔local switch
  reads the same prior context.
- New convenience `set_cloud_enabled(bool) -> dict` for code paths that
  want a single flag flip without building a full settings dict.
- **Inference timeout fix** in `_run_inference`: bumped `urlopen(timeout=60)`
  → `180` for the local route. Added `keep_alive: "30m"` and capped
  `num_predict: 384` so the model stays warm between turns and generation
  can't run away.

### `system/model_hub.py` — defensive `_load_roles`
- Bug: a maintenance script (mine) wrote `~/.anion/model_roles.json` with a
  mixed schema — some entries `"model_id"` strings, others
  `{model_id, provider}` dicts. The UI's Roles tab expects strings; dicts
  crash the React render. The model_router's `get_roles_with_providers`
  also assumed strings.
- Fix: `_load_roles` now normalizes any dict entries back to plain string
  `model_id`, drops malformed entries (lists, missing keys, non-JSON files)
  silently, and rewrites the canonical form on disk so the next reader sees
  clean data.

---

## 5. systemd unit overrides

Wrote at `~/.config/systemd/user/anion-bridge.service.d/local-only.conf`:

```ini
[Service]
Environment="ANION_CLOUD_ENABLED=0"
Environment="ANION_MODEL=llama3.2:3b"
```

This pins chat to local routing while Ollama Cloud's signin token is being
rejected (the 403 from earlier). Reverse: delete the file and reload.

---

## 6. Sandbox stack work (later deprecated)

Built a self-contained ARIA in `aria/` (FastAPI + Vite/Three.js). All the
JARVIS features were initially shipped here before discovering the
production stack at `ui/anion-shell` + `system/anion_http_bridge.py`.

After migration, `aria/` is **deprecated** but preserved for reference. The
notice at the top of `aria/README.md` points readers to the production stack.

The `aria-backend.service` systemd unit was **stopped, disabled, and
removed** by `aria/scripts/uninstall_systemd.sh --apply`.

Files that exist in `aria/` (deprecated, not deleted):

```
aria/
├── server.py                             FastAPI + WS voice loop + static frontend
├── README.md                              ⚠️ Marked deprecated; redirects to production stack
├── .env.example                           Documents ARIA_WAKE_WORDS, ARIA_AMBIENT_LISTEN, VISION_MODEL
├── backend/
│   ├── config.py                          Settings.{wake_words, ambient_listen_default, vision_model}
│   ├── llm.py                             OllamaCloudClient + chat_stream (NDJSON & SSE)
│   ├── stream_chunker.py                  Action-tag-safe sentence chunker
│   ├── proactive.py                       Background engine: overdue tasks, time-of-day greeting
│   ├── vision.py                          Vision request registry + Ollama vision call
│   ├── actions.py                         KNOWN_ACTIONS adds VISION_SCREEN, DISPATCH
│   ├── safety.py                          AUTO_ALLOW adds VISION_SCREEN, DISPATCH
│   ├── prompts.py                         System prompt updated for new action tags
│   └── (memory, mail, calendar, notes, etc. — unchanged)
├── frontend/src/
│   ├── voice.ts                           AriaAmbientListener (wake-word) + AriaBargeInListener
│   ├── main.ts                            Wired wake/barge/streaming + screen capture
│   ├── ws.ts                              Adds aria_text_delta/done, vision_capture_request
│   ├── settings.ts                        Renders wake words; caches snapshot
│   └── style.css                          Ambient toggle + streaming cursor styling
├── scripts/
│   ├── install_systemd.sh                 (sandbox installer, unused after migration)
│   └── uninstall_systemd.sh               Used to remove aria-backend.service
└── skills/{research,build-site,draft-email}/SKILL.md
```

---

## 7. Tests added

| File | Tests | Purpose |
|---|---|---|
| `tests/test_aria_wake_config.py` | 7 | Wake-word config parsing (sandbox) |
| `tests/test_aria_stream_chunker.py` | 10 | Action-tag-safe streaming, character-level robustness |
| `tests/test_aria_proactive.py` | 10 | Overdue tasks, sink behavior, dedup, error isolation |
| `tests/test_aria_vision_dispatch.py` | 12 | Sandbox vision/dispatch action parsing + registry |
| `tests/test_aria_actions_screen_dispatch.py` | 12 | **Production**: screen_query + dispatch_skills classification + execution |
| `tests/test_anion_vision_fallback.py` | 10 | **Production**: vision route order, fallback, error handling, image payload |
| `tests/test_model_hub_roles_load.py` | 7 | **Production**: defensive _load_roles normalizes mixed/corrupt files |
| **Total new tests** | **68** | All passing |

Pre-existing tests for `aria_actions`, `aria_voice`, `aria_browser_actions`,
`aria_actions_ai_policy_migration`, `model_hub_provider`: continue to pass
(63/63 verified at the time of the migration).

---

## 8. Configuration changes

### Environment variables (new or newly honored)

| Var | Effect |
|---|---|
| `ANION_CLOUD_ENABLED` | `0`/`1`. Now honored at companion init. Default `1`. |
| `ANION_MODEL` | Default chat model. Defaults to `qwen2.5-coder:3b`. |
| `ANION_VISION_LOCAL_MODEL` | Vision model for local route. Default `llava:7b`. |
| `ANION_VISION_REMOTE_MODEL` | Vision model for ollamafreeapi route. Default `bakllava:latest`. |
| `ANION_VISION_LOCAL_FIRST` | `1` to flip default order to local-primary. Default `0`. |
| `ANION_VISION_ALLOW_REMOTE` | `0` to disable ollamafreeapi entirely. Default `1`. |
| `ANION_VISION_PORTAL_TIMEOUT` | Seconds to wait for desktop-portal screenshot. Default `8`. |

### Files persisted

| File | Owner | Purpose |
|---|---|---|
| `~/.anion/model_roles.json` | model_hub | Role → model assignment. Now string-only after _load_roles repair. |
| `~/.anion/companion_privacy.json` | companion | Persisted PrivacySettings incl. `cloud_enabled`. New. |
| `~/.config/systemd/user/anion-bridge.service.d/local-only.conf` | systemd user | `ANION_CLOUD_ENABLED=0`, `ANION_MODEL=llama3.2:3b` override |
| `aria/.env.example` | aria sandbox | Documents new vars (sandbox only) |

---

## 9. Bugs fixed in this session

1. **`/api/system/awareness` was silently broken** — bare `import anion_vision`
   in the bridge raised `ModuleNotFoundError` because `anion_ui_qt` wasn't a
   proper package. The try/except swallowed the error so it returned a quiet
   500. Fixed by adding `__init__.py` and changing both call sites to
   `from anion_ui_qt import anion_vision`.

2. **CompanionOrchestrator failed to construct** — my mid-edit referenced
   `_load_privacy_settings()` before defining it, leaving `_state.companion`
   as `None`. Every chat returned `AttributeError: 'NoneType' object has no
   attribute 'process_input'`. Fixed by adding the missing methods + `import os`.

3. **Privacy toggle had no effect on routing** — `update_privacy_settings`
   only updated `self.privacy.settings`, never `self.model_router.cloud_enabled`.
   The UI toggle would persist but the model_router kept routing to cloud. Fixed.

4. **`~/.anion/model_roles.json` mixed format** — my earlier override wrote
   `{model_id, provider}` dicts; the rest of the codebase expected strings.
   Roles tab in the UI couldn't render dicts. Fixed by normalizing on load
   and rewriting on disk.

5. **Local inference timeout too tight** — `urlopen(timeout=60)` insufficient
   when the system has memory pressure and the model has to be loaded from
   disk. Bumped to 180s, added `keep_alive: "30m"` and `num_predict: 384`.

6. **Wayland screen capture failed silently** — `mss` and `PIL.ImageGrab` both
   use Xlib `XGetImage()` which returns `error 8` on pure Wayland. Replaced
   with multi-backend chain that tries grim/gnome-screenshot/portal/mss.

---

## 10. Open issues at end of session

These were **identified but blocked on the user**:

1. **Ollama Cloud signin rejected (403)** — `gemma4:31b-cloud` and similar
   `:cloud` models are 403'ing because the local daemon's signin token is
   no longer valid. Workaround applied: `ANION_CLOUD_ENABLED=0` forces local.
   To restore cloud: `ollama signin` then remove the override file.

2. **Stuck Ollama runners (root-owned)** — earlier in the session, two
   `ollama runner` processes from 6+ hours ago were wedged with 2.4 GB RAM
   and 39.7% CPU, causing every request to 503 "server busy". Cleared
   eventually. Recommendation if it recurs: `sudo snap restart ollama`.

3. **Machine RAM exhaustion** — at end of session, `free -h` showed
   `available: 110 MB` of 7.7 GB total. llama3.2:3b can't load reliably
   under that pressure; chat times out. Three paths offered:
   - Free RAM by closing apps.
   - Pull a tiny model (`ollama pull qwen2.5:0.5b`, ~400 MB).
   - Add ollamafreeapi as a chat provider (skips local entirely; mirrors
     the vision setup). Not yet implemented.

4. **AriaPage doesn't show conversation history** like FocusPage does.
   `AriaVoicePanel` has the machinery (`historyOpen` state, history
   button, panel renderer) but it's an opt-in overlay, not the visible
   sidebar that FocusPage uses. **Not changed** because user constraint
   was "no UI changes". Two-line fix would default `historyOpen=true` if
   the user lifts that constraint.

5. **`screen_query` action with `llava:7b`-only assignment** — model_hub
   shows a non-fatal compatibility warning when assigning Llama 3.2 to the
   Vision role (it's a chat model, not a vision model). No effect on
   `anion_vision.ask_vision_api()` which routes through ollamafreeapi
   regardless of this role.

---

## 11. File-level change summary

### Modified (production stack)
- `system/anion_http_bridge.py`
  - `cloud_enabled` now reads `ANION_CLOUD_ENABLED` env var
  - `/api/system/awareness` uses `from anion_ui_qt import anion_vision`
- `system/anion_ui_qt/anion_vision.py` — full rewrite, multi-route + multi-backend
- `system/assistant/companion_orchestrator.py`
  - `import os` at module level
  - `_load_privacy_settings`, `_save_privacy_settings`, `set_cloud_enabled` added
  - `update_privacy_settings` flips router cloud + persists + preserves history
  - `_run_inference` local-route timeout 60→180s, `keep_alive`, `num_predict`
- `system/assistant/aria_actions.py`
  - `_SCREEN_QUERY_RE`, `_DISPATCH_RE`, `_DISPATCH_SPLIT_RE` regex constants
  - `screen_query`, `dispatch_skills` in `_LLM_FALLBACK_KINDS/META/HINTS`
  - `classify_action` branches before `_SUMMARIZE_RE`
  - `execute_low_risk` dispatches to new `_exec_screen_query`, `_exec_dispatch_skills`
- `system/model_hub.py` — `_load_roles` defensive normalization

### Created (production stack)
- `system/anion_ui_qt/__init__.py` (8-line package marker)

### Created (test files)
- `tests/test_aria_actions_screen_dispatch.py` (12 tests)
- `tests/test_anion_vision_fallback.py` (10 tests)
- `tests/test_model_hub_roles_load.py` (7 tests)
- `tests/test_aria_wake_config.py` (7 tests, sandbox)
- `tests/test_aria_stream_chunker.py` (10 tests, sandbox)
- `tests/test_aria_proactive.py` (10 tests, sandbox)
- `tests/test_aria_vision_dispatch.py` (12 tests, sandbox)

### Created (sandbox `aria/` — deprecated, kept for reference)
- `aria/` tree as listed in section 6.

### Configuration files
- `~/.config/systemd/user/anion-bridge.service.d/local-only.conf`
- `~/.anion/model_roles.json` (normalized — was already there)
- `aria/.env` (created from `.env.example` mid-session)

---

## 12. Verification snapshot at end of session

| Item | State |
|---|---|
| `pytest tests/test_*.py` (touched suites) | 63+/63+ pass at last verification |
| `anion-bridge.service` | active, running |
| `aria-backend.service` | removed (was duplicate) |
| Ollama on `:11434` | responsive (direct calls work) |
| `/api/companion/state` reports `cloud_enabled: False` | ✅ |
| `/api/companion/state` reports `local_fallback: llama3.2:3b` | ✅ |
| `/api/models/available` returns clean string roles | ✅ |
| `/api/system/awareness` calls `anion_vision` (no more silent ImportError) | ✅ |
| Chat through `/api/companion/chat` | ⏳ blocked on RAM exhaustion |
| Vision capture on Wayland | ⏳ blocked on `sudo apt install grim` (or accept portal prompts) |

---

## 13. Recommended next actions

1. `sudo apt install -y grim` — fixes Wayland vision capture in one
   command. Without sudo: accept the portal permission dialog instead.
2. Free RAM (close Electron, browser tabs) **OR** `ollama pull qwen2.5:0.5b`
   then reassign `primary_assistant` and `fast_fallback` roles to it. Chat
   will work immediately.
3. Optional: implement Path 3 from end-of-session — add ollamafreeapi as
   a third `model_router` provider so chat can run without local RAM at all
   (mirrors the vision setup). 80–120 lines in `model_router.py`.
4. Optional: surface the cloud↔local toggle in the UI (one component, one
   nav-bar button calling `updatePrivacySettings({cloud_enabled})` — the
   backend is fully wired, only the UI control is missing).
5. Optional: make AriaPage default to `historyOpen=true` so the
   conversation sidebar matches FocusPage's UX (one-line tweak in
   `ui/anion-shell/src/components/aria/AriaVoicePanel.tsx`).

---

*Generated by the session itself. For exact diffs, run `git diff` on any of
the modified files listed in section 11.*
