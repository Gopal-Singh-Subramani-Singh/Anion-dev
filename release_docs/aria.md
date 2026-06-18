# ARIA Voice Engine Architecture

ARIA (Ambient Responsive Intelligent Agent) is the primary interactive interface for Anion. Rather than just a chatbot, ARIA is a continuous, stateful agent tied directly into your operating system hooks.

## Architectural Overview

The ARIA pipeline consists of four main asynchronous stages:

1. **Wake Word Detection (OpenWakeWord)**: Runs locally on a dedicated CPU thread. It continuously processes a rolling audio buffer without sending data to the cloud.
2. **Speech-to-Text (STT)**: Once awakened, audio is captured and piped either to a local Whisper instance or a fast cloud STT provider based on configuration.
3. **Intent Engine (LLM)**: The transcript is fed to the LLM backend alongside the `anion_ctx` (current active window, cursor position, recent terminal commands). The LLM decides whether to speak a response or trigger a system skill.
4. **Text-to-Speech (TTS) Streaming**: To eliminate latency, ARIA streams the LLM text output in chunked sentences directly to the TTS engine. Audio playback begins while the LLM is still generating text.

## The Holographic UI Orb

The visual representation of ARIA is a transparent, click-through Electron window running a WebGL `three.js` context (`aria_face.html`). 

The Orb uses a WebSocket connection (`/ws/voice`) to synchronize its state with the backend Python daemon.

### Orb States & Visual Mapping
- **IDLE**: Slow, blue rhythmic breathing.
- **LISTENING**: High-frequency cyan pulse, reacting directly to microphone input amplitude.
- **THINKING**: Purple geometric lattice rotation.
- **SPEAKING**: Bright teal volumetric expansion, matching TTS audio amplitude.
- **PROCESSING (Action)**: Orange/Red deep focus, indicating a system script or file modification is occurring.
- **ERROR**: Red structural glitch.

## Skill Delegation

When ARIA parses an intent that requires action (e.g., "Draft an email to Sarah"), it emits a JSON payload to the Action Dispatcher.

```json
{
  "action": "DRAFT_EMAIL",
  "args": ["sarah@example.com", "Meeting Follow-up", "Let's touch base tomorrow."]
}
```

The system suspends the voice loop, prompts the user for visual confirmation in the UI, and executes the python skill via `system/anion_planner.py`.

## Offline Fallback

If network connectivity drops, ARIA automatically re-routes queries to the local `ollama` daemon. During offline mode, certain skills (like Web Search) are gracefully disabled, and ARIA will verbally notify you that she is operating in degraded mode.
