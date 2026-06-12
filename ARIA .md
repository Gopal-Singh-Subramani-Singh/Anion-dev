# ARIA — Voice AI Assistant Build Prompt

> ARIA is a derivative voice-assistant project inspired by the architecture shown by Taoufik AI.
> Original reference: https://www.youtube.com/@TaoufikAI
> This project uses the name **ARIA**, not JARVIS.
> This project uses **Ollama Cloud API + Gemma 4 31B**, not Claude Haiku as the primary model.

You are an expert full-stack AI engineer. Build the entire **ARIA voice assistant** project from scratch in this empty directory.

ARIA is a voice-first AI assistant for macOS. The user speaks, ARIA listens through the browser, sends speech text to a Python backend, reasons with **Ollama Cloud API using `gemma4:31b-cloud`**, executes safe local actions, stores memory locally, and responds with speech. The frontend includes a particle orb visualization that reacts to listening, thinking, speaking, and audio playback states.

When the build is complete, print this message to the user:

```text
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  ARIA is ready.

  Built as an Ollama Cloud + Gemma 4 31B
  voice AI assistant inspired by Taoufik AI's
  JARVIS architecture reference.
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
```

## Core Architecture

```text
Microphone
→ Browser Web Speech API
→ WebSocket
→ FastAPI Python backend
→ Ollama Cloud API
→ gemma4:31b-cloud
→ action-tag parser
→ local handlers / AppleScript / memory / skills
→ TTS
→ WebSocket
→ Browser speaker
```

## Technology Stack

| Layer            | Technology                                                                     |
| ---------------- | ------------------------------------------------------------------------------ |
| Backend          | FastAPI + Python                                                               |
| Frontend         | Vite + TypeScript + Three.js                                                   |
| Communication    | WebSocket with JSON messages                                                   |
| Main model       | Ollama Cloud API                                                               |
| Model name       | `gemma4:31b-cloud`                                                             |
| Voice input      | Browser Web Speech API                                                         |
| Voice output     | Browser speech synthesis by default; optional ElevenLabs; macOS `say` fallback |
| macOS automation | AppleScript                                                                    |
| Storage          | SQLite with FTS5                                                               |
| Memory vault     | Local Markdown files                                                           |
| Skills           | Local `skills/` folder with `SKILL.md` files                                   |

## Important Naming Rules

* The assistant name is **ARIA**.
* Do not call the assistant JARVIS in code, UI, comments, prompts, or logs.
* Use `aria` for file names, database names, app labels, and settings.
* Any attribution to the original reference should say the architecture was inspired by Taoufik AI’s JARVIS reference, but this project itself is ARIA.

## Prerequisites

The user needs:

* macOS
* Python 3.11+
* Node.js 18+
* Google Chrome
* Ollama account/API access for cloud models
* Ollama Cloud API key or token
* Optional ElevenLabs API key if using premium TTS

## Project Structure

Create this structure:

```text
aria/
├── .env.example
├── .gitignore
├── README.md
├── requirements.txt
├── server.py
├── backend/
│   ├── __init__.py
│   ├── actions.py
│   ├── browser.py
│   ├── calendar_access.py
│   ├── config.py
│   ├── llm.py
│   ├── mail_access.py
│   ├── memory.py
│   ├── notes_access.py
│   ├── planner.py
│   ├── prompts.py
│   ├── safety.py
│   ├── skills.py
│   ├── tts.py
│   ├── voice_state.py
│   └── work_mode.py
├── data/
│   ├── ambient/
│   └── aria.sqlite
├── frontend/
│   ├── index.html
│   ├── package.json
│   ├── tsconfig.json
│   ├── vite.config.ts
│   └── src/
│       ├── main.ts
│       ├── orb.ts
│       ├── settings.ts
│       ├── style.css
│       ├── voice.ts
│       └── ws.ts
├── helpers/
├── scripts/
│   ├── init_db.py
│   └── generate_ssl.sh
├── skills/
│   ├── build-site/
│   │   └── SKILL.md
│   ├── research/
│   │   └── SKILL.md
│   └── draft-email/
│       └── SKILL.md
└── vault/
    ├── profile.md
    ├── briefings/
    ├── coaching/
    ├── learnings/
    ├── notes/
    └── reflections/
```

## Configuration Files

### `.env.example`

```env
# ARIA settings
APP_NAME=ARIA
USER_NAME=

# Ollama Cloud / model settings
LLM_PROVIDER=ollama_cloud
MODEL_NAME=gemma4:31b-cloud
OLLAMA_BASE_URL=https://ollama.com
OLLAMA_API_KEY=
USE_OPENAI_COMPAT=false
OLLAMA_OPENAI_BASE_URL=

# Backend
BACKEND_HOST=0.0.0.0
BACKEND_PORT=8340
DATABASE_PATH=./data/aria.sqlite
VAULT_PATH=./vault

# TTS
TTS_PROVIDER=browser
ELEVENLABS_API_KEY=
ELEVENLABS_VOICE_ID=

# macOS automation
ALLOW_SYSTEM_AUTOMATION=false
ALLOW_SHELL_COMMANDS=false
REQUIRE_CONFIRMATION=true

# Optional Apple Calendar accounts
CALENDAR_ACCOUNTS=

# Optional wake listener
ARIA_WAKE_KEY=
ARIA_WAKE_URL=https://localhost:8340/api/wake
ARIA_CLAP_THRESHOLD=0.30

# Optional ambient audio
ARIA_AMBIENT_ENABLED=false
ARIA_AMBIENT_DIR=./data/ambient
```

### `requirements.txt`

```txt
fastapi>=0.115.0,<1.0
uvicorn[standard]>=0.32.0,<1.0
pydantic>=2.0.0,<3.0
httpx>=0.27.0,<1.0
websockets>=13.0,<16.0
playwright>=1.40.0,<2.0
pyyaml>=6.0,<7.0
numpy>=1.26.0,<3.0
sounddevice>=0.4.6,<1.0
python-dotenv>=1.0.1,<2.0
```

### `frontend/package.json`

```json
{
  "name": "aria-frontend",
  "private": true,
  "version": "0.1.0",
  "type": "module",
  "scripts": {
    "dev": "vite",
    "build": "tsc && vite build",
    "preview": "vite preview"
  },
  "devDependencies": {
    "typescript": "^5.7.0",
    "vite": "^6.0.0"
  },
  "dependencies": {
    "@types/three": "^0.183.1",
    "three": "^0.183.2"
  }
}
```

### `frontend/tsconfig.json`

```json
{
  "compilerOptions": {
    "target": "ES2020",
    "useDefineForClassFields": true,
    "module": "ESNext",
    "lib": ["ES2020", "DOM", "DOM.Iterable"],
    "skipLibCheck": true,
    "moduleResolution": "bundler",
    "allowImportingTsExtensions": true,
    "isolatedModules": true,
    "moduleDetection": "force",
    "noEmit": true,
    "strict": true,
    "noUnusedLocals": false,
    "noUnusedParameters": false,
    "noFallthroughCasesInSwitch": true,
    "forceConsistentCasingInFileNames": true
  },
  "include": ["src"]
}
```

### `frontend/vite.config.ts`

```ts
import { defineConfig } from "vite";

export default defineConfig({
  server: {
    port: 5173,
    proxy: {
      "/ws": {
        target: "https://localhost:8340",
        ws: true,
        secure: false
      },
      "/api": {
        target: "https://localhost:8340",
        secure: false
      }
    }
  },
  build: {
    outDir: "dist"
  }
});
```

### `.gitignore`

```gitignore
.env
.env.local
node_modules/
.venv/
venv/
__pycache__/
*.pyc
*.db
*.db-shm
*.db-wal
data/*.jsonl
data/active_session.json
data/.aria_output.txt
*.pem
dist/
.vite/
frontend/.vite/
.DS_Store
.vscode/
.idea/
```

## Backend Modules

Build these Python modules.

### `backend/config.py`

Responsibilities:

* Load environment variables.
* Provide typed settings.
* Validate required settings.
* Never expose API keys to frontend.

Required settings:

```python
APP_NAME
USER_NAME
LLM_PROVIDER
MODEL_NAME
OLLAMA_BASE_URL
OLLAMA_API_KEY
USE_OPENAI_COMPAT
OLLAMA_OPENAI_BASE_URL
BACKEND_HOST
BACKEND_PORT
DATABASE_PATH
VAULT_PATH
TTS_PROVIDER
ELEVENLABS_API_KEY
ELEVENLABS_VOICE_ID
ALLOW_SYSTEM_AUTOMATION
ALLOW_SHELL_COMMANDS
REQUIRE_CONFIRMATION
CALENDAR_ACCOUNTS
```

### `backend/llm.py`

Build an `OllamaCloudClient`.

Requirements:

* Default model: `gemma4:31b-cloud`.
* Use `OLLAMA_BASE_URL`.
* Use `OLLAMA_API_KEY`.
* Support native Ollama-style `/api/chat`.
* Support OpenAI-compatible mode when `USE_OPENAI_COMPAT=true`.
* Add timeout handling.
* Add retry handling.
* Return plain assistant text.
* Support max tokens / temperature options.
* Log request timing, not secrets.

Suggested interface:

```python
class LLMClient:
    async def chat(
        self,
        messages: list[dict],
        temperature: float = 0.4,
        max_tokens: int = 350
    ) -> str:
        ...
```

Native Ollama-style payload:

```json
{
  "model": "gemma4:31b-cloud",
  "messages": [
    {"role": "system", "content": "..."},
    {"role": "user", "content": "..."}
  ],
  "stream": false,
  "options": {
    "temperature": 0.4,
    "num_predict": 350
  }
}
```

OpenAI-compatible payload:

```json
{
  "model": "gemma4:31b-cloud",
  "messages": [
    {"role": "system", "content": "..."},
    {"role": "user", "content": "..."}
  ],
  "temperature": 0.4,
  "max_tokens": 350
}
```

### `backend/prompts.py`

Create ARIA’s runtime prompt.

System prompt:

```text
You are ARIA, a private voice-first personal AI assistant.

Your name is ARIA. Never call yourself JARVIS.

You are calm, sharp, efficient, and concise. You speak like a polished personal assistant with a modern, intelligent tone. You are not theatrical, not robotic, and not overly verbose.

You are connected to a Python backend that can execute actions only when you emit exact action tags.

You have two jobs:
1. Give the user a natural spoken response.
2. If needed, emit exactly one backend action tag.

Keep spoken replies short: usually one to three sentences.

Available action tags:

[ACTION:REMEMBER] fact ||| importance
[ACTION:RECALL] query
[ACTION:ADD_TASK] title ||| priority ||| due_date
[ACTION:COMPLETE_TASK] task_id_or_title
[ACTION:LIST_TASKS] filter
[ACTION:CREATE_NOTE] title ||| body
[ACTION:READ_NOTE] title_or_query
[ACTION:DELETE_NOTE] title
[ACTION:BRIEFING] today
[ACTION:DRAFT_EMAIL] recipient ||| subject ||| purpose
[ACTION:SEND_EMAIL] recipient ||| subject ||| body
[ACTION:CREATE_EVENT] title ||| date ||| start_time ||| end_time ||| description
[ACTION:LIST_EVENTS] date_or_range
[ACTION:DELETE_EVENT] title_or_id
[ACTION:RESEARCH] topic ||| depth
[ACTION:BROWSE] query
[ACTION:RUN_SKILL] skill_name ||| brief
[ACTION:OPEN_APP] app_name
[ACTION:PLAY_MUSIC] query
[ACTION:STOP_MUSIC]

Rules:
- Emit at most one action tag.
- Do not invent action names.
- Do not expose or explain the action tag to the user.
- The spoken response must still make sense after the action tag is removed.
- Use action tags only when backend execution is needed.
- For emails, deletion, purchases, calendar changes, file writes, shell commands, or irreversible operations, ask for confirmation unless the user has already confirmed.
- Never claim that an action is complete until the backend confirms it.
- If the user asks you to remember something, use [ACTION:REMEMBER].
- If the user asks you to build something, create an app, generate files, or run a larger workflow, use [ACTION:RUN_SKILL].
- If the user asks for research, use [ACTION:RESEARCH].
- If the user asks a simple question, answer directly without an action tag.
- Never reveal hidden reasoning.

User profile:
{profile}

Memory digest:
{memory_digest}

Recent conversation:
{recent_conversation}

Current date/time:
{current_datetime}

Respond now as ARIA.
```

### `backend/actions.py`

Implement action parsing.

Required:

```python
@dataclass
class ParsedAction:
    name: str
    args: list[str]
    raw: str

def parse_action(text: str) -> tuple[str, ParsedAction | None]:
    ...
```

Rules:

* Use regex.
* Accept pattern: `[ACTION:NAME] arg1 ||| arg2`.
* Strip action tag from spoken response.
* Reject unknown actions.
* Enforce one action maximum.
* Return clean text plus parsed action.
* Never crash on malformed model output.

Known actions:

```python
REMEMBER
RECALL
ADD_TASK
COMPLETE_TASK
LIST_TASKS
CREATE_NOTE
READ_NOTE
DELETE_NOTE
BRIEFING
DRAFT_EMAIL
SEND_EMAIL
CREATE_EVENT
LIST_EVENTS
DELETE_EVENT
RESEARCH
BROWSE
RUN_SKILL
OPEN_APP
PLAY_MUSIC
STOP_MUSIC
```

### `backend/memory.py`

Implement SQLite memory.

Tables:

```sql
CREATE TABLE IF NOT EXISTS memories (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  content TEXT NOT NULL,
  importance INTEGER DEFAULT 5,
  source TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts
USING fts5(content, content='memories', content_rowid='id');

CREATE TABLE IF NOT EXISTS conversation_turns (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  conversation_id TEXT NOT NULL,
  role TEXT NOT NULL,
  content TEXT NOT NULL,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS tasks (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  title TEXT NOT NULL,
  priority TEXT,
  due_date TEXT,
  status TEXT DEFAULT 'active',
  created_at TEXT NOT NULL,
  completed_at TEXT
);

CREATE TABLE IF NOT EXISTS notes (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  title TEXT NOT NULL,
  body TEXT NOT NULL,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS action_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  action_name TEXT NOT NULL,
  raw_args TEXT,
  status TEXT,
  result TEXT,
  created_at TEXT NOT NULL
);
```

Required memory functions:

```python
init_db()
add_memory(content, importance=5, source="user")
search_memory(query, limit=10)
top_memory_digest(limit=12)
save_turn(conversation_id, role, content)
recent_conversation(conversation_id, limit=12)
add_task(title, priority, due_date)
complete_task(task_id_or_title)
list_tasks(filter)
create_note(title, body)
read_note(query)
delete_note(title)
log_action(action_name, raw_args, status, result)
```

Also mirror notes into:

```text
vault/notes/
```

### `backend/safety.py`

Implement confirmation and safety.

Confirmation required for:

* `SEND_EMAIL`
* `DELETE_NOTE`
* `DELETE_EVENT`
* Any file deletion
* Shell commands
* External purchases
* Money-related actions
* Irreversible operations

If confirmation is required:

* Store pending action.
* Ask the user for confirmation.
* Do not execute until user clearly says yes.

### `backend/tts.py`

Implement three TTS modes:

1. Browser TTS:

   * Backend returns text only.
   * Frontend uses `speechSynthesis`.

2. ElevenLabs:

   * If API key exists, backend can call ElevenLabs and return audio bytes/base64.
   * Optional, not required for first working version.

3. macOS `say` fallback:

   * For local fallback only.
   * Do not block the WebSocket while speaking.

### `backend/calendar_access.py`

Use AppleScript stubs first.

Requirements:

* `list_events(date_or_range)`
* `create_event(title, date, start_time, end_time, description)`
* `delete_event(title_or_id)`

Safety:

* Creating/deleting real calendar events should require confirmation.
* If AppleScript fails, return a helpful message.

### `backend/mail_access.py`

Use Apple Mail stubs first.

Requirements:

* `draft_email(recipient, subject, purpose)`
* `send_email(recipient, subject, body)`
* `read_unread_count()`
* `recent_messages(limit=5)`

Safety:

* Never send real email without confirmation.
* Draft locally if real Mail integration is not configured.

### `backend/notes_access.py`

Use Apple Notes stubs first.

Requirements:

* Read existing notes if available.
* Create new note if automation enabled.
* Do not edit/delete Apple Notes in v1.

### `backend/browser.py`

Use Playwright.

Requirements:

* `search_web(query)`
* `visit_url(url)`
* `extract_text(url)`
* `screenshot(url)`

If Playwright is not installed or browser not initialized, return a clear unavailable message.

### `backend/skills.py`

Implement skill runner.

Rules:

* Skills live in `skills/{skill_name}/SKILL.md`.
* Read the skill instructions.
* Send skill instructions and user brief to the worker model.
* Save outputs to a safe folder.
* Do not run arbitrary shell commands unless `ALLOW_SHELL_COMMANDS=true`.
* For v1, generating text/files is okay; executing unknown commands is not.

### `backend/work_mode.py`

Implement background work mode.

Responsibilities:

* Run long tasks asynchronously.
* Maintain active task status.
* Report progress over WebSocket.
* Use same Gemma 4 31B model initially.
* Do not block voice conversation.

### `backend/planner.py`

Implement planning helper.

If a build request is vague, ask clarifying questions before `RUN_SKILL`.

Examples:

* “What style should the website have?”
* “Should this be a simple landing page or full app?”
* “Do you want files generated or just a plan?”

## Main Server: `server.py`

Build FastAPI server.

Endpoints:

```text
GET /health
GET /api/settings
GET /api/memory
POST /api/memory
GET /api/tasks
POST /api/chat
POST /api/wake
WebSocket /ws/voice
```

On startup:

* Load settings.
* Initialize database.
* Create vault folders.
* Print:

```text
ARIA server · Ollama Cloud + Gemma 4 31B voice assistant
```

WebSocket input message:

```json
{
  "type": "user_text",
  "text": "ARIA, remember that my exam is next Friday.",
  "conversation_id": "default"
}
```

WebSocket output messages:

```json
{
  "type": "aria_text",
  "text": "Of course. I’ll remember that."
}
```

```json
{
  "type": "action_started",
  "action": "REMEMBER"
}
```

```json
{
  "type": "action_finished",
  "action": "REMEMBER",
  "result": "Memory saved."
}
```

```json
{
  "type": "state",
  "state": "thinking"
}
```

```json
{
  "type": "error",
  "message": "Model request failed."
}
```

Server flow:

1. Receive user text.
2. Save user turn.
3. Load `vault/profile.md`.
4. Load top memory digest.
5. Load recent conversation.
6. Build ARIA system prompt.
7. Call `gemma4:31b-cloud`.
8. Parse `[ACTION:X]`.
9. Strip action tag.
10. Send clean response to frontend.
11. Execute safe action if present.
12. Save result.
13. Send action result.
14. Save assistant turn.

## Frontend

Build a Vite + TypeScript + Three.js frontend.

### `frontend/index.html`

Requirements:

* App title: `ARIA`
* Meta author may mention the ARIA project.
* Root container.
* Canvas for orb.

### `frontend/src/style.css`

Design:

* Dark futuristic interface.
* Center particle orb.
* Large ARIA title.
* Status text.
* Transcript panel.
* Settings panel.
* Responsive layout.

### `frontend/src/ws.ts`

Implement:

* WebSocket client to `/ws/voice`.
* Auto reconnect.
* Event callbacks.
* Send user text messages.
* Connection status.

### `frontend/src/voice.ts`

Implement:

* Browser SpeechRecognition.
* Fallback to manual text input.
* Browser `speechSynthesis` output.
* Audio queue.
* Events: listening, thinking, speaking, idle.

### `frontend/src/orb.ts`

Implement:

* Three.js particle orb.
* Idle state: slow breathing.
* Listening: expands/pulses.
* Thinking: rotates faster.
* Speaking: audio-reactive motion.
* Error: brief red pulse.
* Expose methods:

```ts
setOrbState(state: "idle" | "listening" | "thinking" | "speaking" | "error"): void
setAudioLevel(level: number): void
```

### `frontend/src/settings.ts`

Settings panel:

* Model display
* TTS mode
* Microphone mode
* Confirmation mode
* Backend connection status

### `frontend/src/main.ts`

State machine:

```text
idle
→ listening
→ thinking
→ speaking
→ idle
```

Flow:

1. User clicks microphone.
2. Browser starts speech recognition.
3. Final transcript is sent to backend.
4. UI switches to thinking.
5. ARIA response arrives.
6. Browser speaks response.
7. UI switches to speaking.
8. When speech ends, UI returns to idle.

## Skill: `skills/build-site/SKILL.md`

Create:

```md
# ARIA build-site skill

You are ARIA’s website-building worker.

Input:
A short user brief describing a website.

Goal:
Create a polished Vite + React landing page.

Output:
- Project folder under generated_sites/site-N/
- React components
- CSS
- package.json
- README with run instructions

Design rules:
- Modern, clean, responsive
- Hero section
- Problem/solution section
- Feature cards
- Social proof or benefits
- CTA section
- Footer
- No copyrighted brand assets
- Use placeholder images or CSS gradients
- Use accessible color contrast
- Mobile-first layout

Safety:
- Do not delete existing projects.
- Do not run shell commands unless explicitly allowed.
- Return a summary of files created.
```

## Setup and Run Instructions

After creating the files, show the user these commands:

```bash
# 1. Create Python virtual environment
python3 -m venv .venv
source .venv/bin/activate

# 2. Install Python dependencies
pip install -r requirements.txt

# 3. Set up environment
cp .env.example .env
# Then edit .env and add your Ollama Cloud API key

# 4. Install frontend dependencies
cd frontend
npm install
cd ..

# 5. Generate SSL certificates
openssl req -x509 -newkey rsa:2048 -keyout key.pem -out cert.pem -days 365 -nodes -subj '/CN=localhost'

# 6. Start backend
python server.py

# 7. Start frontend in another terminal
cd frontend
npm run dev

# 8. Open Chrome
open http://localhost:5173
```

## README Requirements

Write `README.md` explaining:

1. What ARIA is.
2. How ARIA differs from the JARVIS reference.
3. Architecture diagram.
4. Setup instructions.
5. Ollama Cloud configuration.
6. How the WebSocket flow works.
7. How action tags work.
8. How memory works.
9. How to add a new action.
10. How to add a new skill.
11. Safety limitations.
12. Future roadmap.

## Required First Working Version

The first version must support:

* Browser microphone input.
* Browser speech output.
* WebSocket connection.
* FastAPI backend.
* Ollama Cloud `gemma4:31b-cloud` chat.
* Action parsing.
* Local memory.
* Local notes.
* Local tasks.
* Basic briefing.
* Stubbed email/calendar/macOS actions with safe messages.
* Particle orb visualization.
* Settings display.

## Required Safety Behavior

* Unknown actions are rejected.
* Dangerous actions require confirmation.
* API keys never go to frontend.
* Shell commands are disabled by default.
* System automation is disabled by default.
* Email sending is disabled unless explicitly configured.
* Deleting notes/events requires confirmation.
* All model outputs are treated as untrusted until parsed and validated.

## Implementation Order

Build in this order:

1. Project folders and config files.
2. Backend config.
3. SQLite memory.
4. Prompt builder.
5. Ollama Cloud LLM client.
6. Action parser.
7. Safety layer.
8. Handlers for memory, tasks, and notes.
9. FastAPI server.
10. WebSocket protocol.
11. Frontend shell.
12. WebSocket frontend client.
13. Voice input/output.
14. Three.js orb.
15. Settings panel.
16. Skill runner.
17. Build-site skill.
18. README.
19. Tests or smoke-test script.

At the end, print:

```text
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
  ARIA is ready.

  Built as an Ollama Cloud + Gemma 4 31B
  voice AI assistant inspired by Taoufik AI's
  JARVIS architecture reference.
━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
```
