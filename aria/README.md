# ARIA

> **⚠️ DEPRECATED — June 2 2026.** This `aria/` directory is a **standalone
> sandbox** that ran ARIA as a self-contained FastAPI + Vite app on
> `:8340`. The features it contained (wake-word, streaming TTS,
> vision-in-the-loop, multi-agent dispatch, proactive engine) have been
> migrated into the production stack:
>
> - **Backend:** `system/anion_http_bridge.py` (port `:9120`, runs as
>   `anion-bridge.service`) — already streams chat via SSE, already wires
>   `anion_vision`, already dispatches actions through
>   `assistant/aria_actions.py` and `CompanionOrchestrator`.
> - **Frontend:** `ui/anion-shell/` — React + Tauri/Electron desktop
>   app with `useWakeWord.ts`, `AriaVoicePanel`, full UI.
> - **New action kinds added:** `screen_query` (natural-language vision)
>   and `dispatch_skills` (multi-agent parallel) live in
>   `system/assistant/aria_actions.py`.
>
> The `aria-backend.service` daemon has been removed; its data
> (`aria/data/aria.sqlite`, `aria/vault/`, `aria/.env`) is preserved here
> for reference only. The `aria/scripts/install_systemd.sh` and
> `aria/server.py` still work if you want to bring this sandbox back up
> for isolated experiments, but **the production ARIA users interact
> with is the anion-shell + anion_http_bridge stack**, not this one.
>
> Tests for the migrated behaviours live at
> `tests/test_aria_actions_screen_dispatch.py`.

---

> **ARIA** is a voice-first personal AI assistant for macOS, powered by **Ollama Cloud
> + Gemma 4 31B**. The architecture is **inspired by Taoufik AI's JARVIS reference**
> ([@TaoufikAI](https://www.youtube.com/@TaoufikAI)), but this project is named ARIA
> — not JARVIS — and uses a different model, prompt, and stack.

You speak, ARIA listens through the browser, the speech text travels to a Python
backend over a WebSocket, ARIA reasons with `gemma4:31b-cloud`, executes safe
local actions (memory, tasks, notes, briefings, calendar/mail stubs), and replies
with speech. A reactive Three.js particle orb visualizes idle / listening /
thinking / speaking / error states.

```
Microphone → Browser Web Speech API → WebSocket → FastAPI (Python)
        → Ollama Cloud (gemma4:31b-cloud) → action-tag parser
        → local handlers · AppleScript stubs · memory · skills
        → TTS → WebSocket → browser speaker
```

---

## How ARIA differs from the JARVIS reference

| Dimension      | JARVIS reference (Taoufik AI) | **ARIA (this project)** |
| -------------- | ----------------------------- | ----------------------- |
| Name           | JARVIS                        | **ARIA**                |
| Primary model  | Claude Haiku                  | **Ollama Cloud · `gemma4:31b-cloud`** |
| Brand identity | JARVIS persona                | **ARIA persona** (calm, sharp, concise; not theatrical) |
| Memory store   | Local                         | **SQLite + FTS5** with vault Markdown mirror |
| Skills         | Conceptual                    | **`skills/<name>/SKILL.md`** loaded as worker prompts |
| Confirmation   | Manual                        | **SafetyGate** with always-confirm + auto-allow lists |

The JARVIS reference inspired the high-level architecture (voice in → LLM →
action tags → voice out). The implementation here is original ARIA code.

---

## Architecture

```
aria/
├── server.py                  FastAPI + WebSocket pipeline
├── backend/
│   ├── config.py              typed Settings, .env loading, validation
│   ├── llm.py                 OllamaCloudClient (native + OpenAI-compat)
│   ├── prompts.py             ARIA system prompt builder
│   ├── actions.py             [ACTION:NAME] arg ||| arg parser
│   ├── memory.py              SQLite + FTS5 + vault notes mirror
│   ├── safety.py              confirmation flow / pending action store
│   ├── calendar_access.py     Apple Calendar via osascript
│   ├── mail_access.py         Apple Mail draft + send
│   ├── notes_access.py        Apple Notes read + create
│   ├── browser.py             Playwright search/visit/extract/screenshot
│   ├── tts.py                 browser / ElevenLabs / macOS `say`
│   ├── voice_state.py         FSM: idle/listening/thinking/speaking/error
│   ├── work_mode.py           background task manager + WS broadcasts
│   ├── planner.py             clarifying-question helper
│   └── skills.py              skill runner
├── frontend/
│   ├── index.html
│   ├── package.json · tsconfig.json · vite.config.ts
│   └── src/
│       ├── main.ts            UI state machine (orb + voice + ws + settings)
│       ├── ws.ts              WebSocket client with auto-reconnect
│       ├── voice.ts           SpeechRecognition + speechSynthesis
│       ├── orb.ts             Three.js particle orb
│       ├── settings.ts        /api/settings panel
│       └── style.css          dark futuristic shell
├── skills/
│   ├── build-site/SKILL.md    Vite + React landing page worker
│   ├── research/SKILL.md      structured research briefings
│   └── draft-email/SKILL.md   email drafts (no sending)
├── scripts/
│   ├── init_db.py             standalone DB + vault setup
│   └── generate_ssl.sh        local self-signed cert
├── data/                      sqlite db + screenshots + ambient audio
└── vault/                     profile.md + notes/ briefings/ … (markdown)
```

---

## Setup

```bash
# 1. Python virtual environment
python3 -m venv .venv
source .venv/bin/activate

# 2. Install Python dependencies
pip install -r requirements.txt

# 3. Set up environment
cp .env.example .env
# Edit .env and add OLLAMA_API_KEY (and optional ELEVENLABS_API_KEY).

# 4. Frontend dependencies
cd frontend
npm install
cd ..

# 5. (Optional) generate local SSL cert for HTTPS dev
./scripts/generate_ssl.sh

# 6. Initialise the database (also done automatically on server startup)
python scripts/init_db.py

# 7. Start the backend
python server.py

# 8. In another terminal, start the frontend
cd frontend
npm run dev

# 9. Open the browser
open http://localhost:5173    # macOS
# or just visit http://localhost:5173 manually
```

> ARIA needs **microphone permission** in the browser. On macOS, the first
> request opens System Settings → Privacy → Microphone.

---

## Ollama Cloud configuration

ARIA defaults to Ollama Cloud's native chat endpoint. Two modes are supported:

| Mode             | `USE_OPENAI_COMPAT` | URL pattern                                                | Header                       |
| ---------------- | ------------------- | ---------------------------------------------------------- | ---------------------------- |
| Native (default) | `false`             | `${OLLAMA_BASE_URL}/api/chat`                              | `Authorization: Bearer …`    |
| OpenAI-compat    | `true`              | `${OLLAMA_OPENAI_BASE_URL}/chat/completions` (or `${OLLAMA_BASE_URL}/v1/...`) | `Authorization: Bearer …` |

Get an API key from your Ollama Cloud account, drop it into `.env` as
`OLLAMA_API_KEY=…`, and ARIA picks it up on next start. Keys never leave the
backend — `/api/settings` returns a sanitized view that omits secrets.

---

## WebSocket flow

`/ws/voice` is the only real-time channel. Client → server messages:

```json
{ "type": "user_text", "text": "ARIA, remind me to call David tomorrow.", "conversation_id": "default" }
```

Server → client messages:

| `type`            | Meaning                                                          |
| ----------------- | ---------------------------------------------------------------- |
| `ready`           | server accepted the connection                                   |
| `state`           | UI state hint (`thinking` etc.)                                  |
| `aria_text`       | ARIA's spoken response, with TTS payload                         |
| `action_started`  | a parsed action is about to run                                  |
| `action_pending`  | confirmation required; includes a `prompt` for the user          |
| `action_finished` | result of an action                                              |
| `work_*`          | progress events from the background work-mode manager            |
| `pong`            | reply to client ping                                             |
| `error`           | something failed; the message is a human-readable summary        |

The TTS payload tells the frontend how to speak the response:

```jsonc
// browser TTS (default)
"tts": { "mode": "browser", "text": "Here's your briefing for today." }
// ElevenLabs (if configured)
"tts": { "mode": "audio_b64", "text": "...", "audio_b64": "...", "mime_type": "audio/mpeg" }
// macOS `say` (backend played it locally)
"tts": { "mode": "local", "text": "Speaking via macOS `say`." }
```

---

## How action tags work

The model is instructed to emit at most one action tag of the form
`[ACTION:NAME] arg1 ||| arg2`. The backend parses the tag with
`backend/actions.py`, strips it from the spoken response, validates the
action against a whitelist, and dispatches it via `_execute_action` in
`server.py`. Unknown actions are silently dropped — the user still hears the
spoken text.

Known actions:

```
REMEMBER · RECALL · ADD_TASK · COMPLETE_TASK · LIST_TASKS
CREATE_NOTE · READ_NOTE · DELETE_NOTE · BRIEFING
DRAFT_EMAIL · SEND_EMAIL
CREATE_EVENT · LIST_EVENTS · DELETE_EVENT
RESEARCH · BROWSE · RUN_SKILL
OPEN_APP · PLAY_MUSIC · STOP_MUSIC
```

`SafetyGate` (in `backend/safety.py`) decides whether each action runs
immediately or waits for the user to say "yes". Confirmation is required for
every email send, every delete, every calendar write, and any system / shell
action.

### Adding a new action

1. Add the name to `KNOWN_ACTIONS` in `backend/actions.py`.
2. Mention the tag in the prompt template in `backend/prompts.py` so the model
   knows to emit it.
3. Decide whether it needs confirmation by adding it to `ALWAYS_CONFIRM` or
   `AUTO_ALLOW` in `backend/safety.py`.
4. Add a branch in `_execute_action` in `server.py`.
5. Restart the server.

---

## How memory works

ARIA persists three things in `data/aria.sqlite`:

- **Memories** — stable facts (FTS5-indexed for recall by query).
- **Conversation turns** — rolling user/ARIA messages used in the prompt.
- **Tasks, notes, action log** — structured data the user can query.

Notes are also mirrored to `vault/notes/<id>-<slug>.md` as Markdown with YAML
front matter, so your memory remains readable / editable outside the app.

The system prompt is rebuilt every turn from:

- `vault/profile.md` — your identity, preferences, defaults.
- `top_memory_digest(limit=12)` — the highest-importance memories.
- `recent_conversation(conversation_id, limit=12)` — the last few turns.
- The current date/time.

Edit `vault/profile.md` freely — changes show up on the next turn.

---

## How to add a new skill

1. Create `skills/<name>/SKILL.md`. The contents become a system prompt for
   the worker LLM.
2. Trigger it from a chat: "ARIA, run the `<name>` skill with this brief: …"
3. ARIA emits `[ACTION:RUN_SKILL] <name> ||| <brief>`. The runner persists
   the output to `skills/<name>/_runs/<timestamp>/output.md`.

Skills must declare any side-effects in their own SKILL.md (e.g. files
created). ARIA itself never runs shell commands unless `ALLOW_SHELL_COMMANDS=true`.

---

## Safety limitations

- API keys never leave the backend; `/api/settings` is sanitized.
- Shell commands are disabled by default (`ALLOW_SHELL_COMMANDS=false`).
- macOS automation is disabled by default (`ALLOW_SYSTEM_AUTOMATION=false`).
- Email sending refuses unless automation is enabled **and** the user
  confirms the specific message.
- Note / event deletion always requires confirmation.
- Apple Notes editing/deletion is intentionally not implemented in v1.
- All model output is treated as untrusted: action tags are validated
  against a whitelist and parameters are sanitized before use.

---

## Production / daemonized install

ARIA ships a systemd user-unit installer that runs the backend (FastAPI +
WebSocket + static frontend bundle) as a single auto-restarting daemon.
The frontend is built once and served by the same FastAPI process, so
there is no separate dev server to manage in production.

### One-time setup

```bash
# Build the frontend (only needed when frontend code changes)
cd aria/frontend
npm install
npm run build
cd ..

# Install the systemd user unit (dry-run shows what it would do)
./scripts/install_systemd.sh                # dry-run
./scripts/install_systemd.sh --apply        # commit
```

The installer:

- Detects whether Ollama is running (snap, systemd, or arbitrary) and
  wires the appropriate `After=` clause.
- Creates `~/.config/systemd/user/aria.target` and `aria-backend.service`.
- Backs up any existing units to a timestamped folder before overwriting.
- Enables both at the user-systemd level.

If the frontend `dist/` is missing, the installer will run `npm run build`
for you. Pass `--no-build` to skip that step or `--npm-install` if this is
your first install.

### Day-to-day commands

```bash
# Start / stop / status
systemctl --user start aria.target
systemctl --user stop aria.target
systemctl --user status aria-backend

# Live logs
journalctl --user -u aria-backend -f

# Recent logs only (last 200 lines)
journalctl --user -u aria-backend -n 200

# Restart after editing .env or pulling code
systemctl --user restart aria-backend
```

Open the UI at `http://127.0.0.1:8340/` (one URL serves both the API and
the frontend bundle).

Probe Ollama via ARIA:

```bash
curl -s http://127.0.0.1:8340/api/health/ollama | jq
```

This endpoint reports reachability, latency, model count, and whether the
configured model is registered.

### Boot-time start

User-systemd services only start when you log in unless lingering is
enabled. To start ARIA at boot:

```bash
sudo loginctl enable-linger $USER
```

### Uninstall

```bash
./scripts/uninstall_systemd.sh                # dry-run
./scripts/uninstall_systemd.sh --apply        # commit
```

Removes the unit files (with backup). Leaves your `data/`, `vault/`, and
`.env` intact.

### Manual / dev-mode

If you want hot-reload while developing the frontend, keep the daemon
running for the API/WS and run `npm run dev` separately. Vite proxies
`/api` and `/ws` to the daemon, so both modes coexist without conflict.

---

## Production build (manual)

If you'd rather not use systemd, the previous manual recipe still works:

```bash
cd frontend
npm run build
cd ..
python -m uvicorn server:app --host 0.0.0.0 --port 8340 \
  --ssl-keyfile=key.pem --ssl-certfile=cert.pem
```

### Deployment notes

- Use a real SSL cert (Let's Encrypt) instead of self-signed.
- Set `BACKEND_HOST=127.0.0.1` if behind a reverse proxy.
- Use a process manager (systemd, supervisor, pm2) to keep the server running.
- Set `ALLOW_SYSTEM_AUTOMATION=true` only if you trust the deployment environment.
- Rotate `OLLAMA_API_KEY` and `ELEVENLABS_API_KEY` regularly.
- Back up `data/aria.sqlite` and `vault/` periodically.
- Consider rate-limiting `/api/chat` and `/ws/voice` to prevent abuse.

---

## Future roadmap

- Real wake-word listener (currently just a `/api/wake` HTTP hook).
- Streamed token-by-token TTS for snappier replies.
- Per-conversation memory namespaces and topic threads.
- Embedding-based retrieval alongside FTS5.
- More skills (calendar diff summaries, weekly review, focus mode).
- Optional local model fallback when the cloud is unreachable.

---

```text
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  ARIA is ready.

  Built as an Ollama Cloud + Gemma 4 31B
  voice AI assistant inspired by Taoufik AI's
  JARVIS architecture reference.
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
```
