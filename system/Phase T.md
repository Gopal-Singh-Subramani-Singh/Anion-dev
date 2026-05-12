Here’s your **Phase T — Tauri 2 Migration Prompt**
Designed to be **clear, modern, and execution-grade** so Antigravity can actually implement it cleanly.

---

# 🚀 Phase T — Tauri 2 Shell Migration (Assistant-First UI)

## Deep Implementation Prompt for Antigravity

---

## 🧠 0. Mission

You are migrating Anion’s UI layer from **Qt/QML → Tauri 2 (Rust + Web UI)**.

This is **NOT a rewrite of Anion**.

This is:

> **a controlled replacement of the presentation layer while preserving the entire intelligence system**

---

## 🎯 1. Core Objective

Build a **modern, high-performance, assistant-first UI** using Tauri 2 that:

* fully replaces Qt/QML shell
* connects to existing `aniond` daemon
* preserves:

  * streaming responses
  * nudges & suggestions
  * plan approval system
  * memory & continuity
  * ambient presence layer

---

## ⚠️ 2. Non-Negotiable Constraints

* ❌ DO NOT rewrite backend logic (Python stays)
* ❌ DO NOT break Phase A–E behavior
* ❌ DO NOT change event/data contracts
* ❌ DO NOT introduce second assistant pipeline
* ❌ DO NOT block streaming performance
* ❌ DO NOT rebuild intelligence in frontend
* ❌ DO NOT overcomplicate architecture

---

## 🧩 3. Final Architecture

```id="q8t9f3"
┌────────────────────────────┐
│   Tauri 2 Frontend (UI)    │
│  (React/Vue/Svelte + TS)   │
└────────────┬───────────────┘
             │ IPC (JSON)
┌────────────▼───────────────┐
│   Rust Bridge (Tauri Core) │
└────────────┬───────────────┘
             │ UNIX Socket / IPC
┌────────────▼───────────────┐
│   Python Daemon (aniond)   │
│  Awareness + Memory + AI   │
└────────────────────────────┘
```

---

## 🏗️ 4. Phase Structure (Single Phase, 2 Milestones)

### 🔹 Milestone 1 — Shell Parity

Recreate UI features exactly as Qt version

### 🔹 Milestone 2 — Cutover

Switch from Qt → Tauri fully

---

# 🎨 5. UI Design Requirements (Modern, Clean, Premium)

## Design Language

* minimalist, soft, modern
* neutral dark theme (default)
* subtle gradients, no harsh colors
* rounded corners (12–16px)
* soft shadows, not heavy
* spacing-driven layout
* smooth transitions (150–250ms)

---

## Visual Style

| Element        | Style                     |
| -------------- | ------------------------- |
| Background     | dark matte (#0f1115)      |
| Primary text   | #e6e6e6                   |
| Secondary text | #9aa0a6                   |
| Accent         | soft blue/purple gradient |
| Borders        | 1px low-opacity           |
| Motion         | subtle only               |

---

## Typography

* Inter / SF Pro style
* Large readable assistant text
* compact metadata labels

---

# 🧱 6. UI Components (Rebuild in Tauri)

## 6.1 Assistant View (Core)

```id="6c7v1a"
[ conversation stream ]
        ↓
[ suggestion chip ]
        ↓
[ input bar ]
```

### Requirements:

* streaming text rendering
* message bubbles (clean, spaced)
* role-based styling (user vs assistant)
* no jitter during streaming

---

## 6.2 Streaming Component

* append tokens progressively
* no re-render flicker
* maintain cursor-like flow

---

## 6.3 Suggestion Chips

* pill-shaped buttons
* appear above input
* max 1 at a time
* smooth fade-in

Example:

* Resume auth work
* Review last session

---

## 6.4 Plan Card

```id="x9t3mn"
"I’ll do the following:
→ create folder
→ init git

Takes ~2s"

[ Proceed ] [ Modify ] [ Cancel ]
```

### Requirements:

* clean card layout
* clear action buttons
* minimal friction

---

## 6.5 Ambient Presence Bar

Top floating capsule:

```id="f4t8jd"
● Anion | auth | 1h 24m | user.py
```

### Behavior:

* always visible
* subtle pulse when active
* click → open assistant
* no popup behavior

---

## 6.6 Input Bar

* full-width
* rounded
* supports:

  * text input
  * suggestion injection
  * enter to send

---

# 🔌 7. Backend Communication (CRITICAL)

## Communication Method

Use:

* UNIX socket OR
* HTTP local API

---

## Required API Contracts

### Chat (streaming)

```json
{ "op": "chat_stream", "input": "..." }
```

---

### Greeting

```json
{ "op": "get_greeting" }
```

---

### Suggestions

```json
{ "op": "get_suggestions" }
```

---

### Nudges

```json
{ "op": "get_nudge_state" }
```

---

### Context

```json
{ "op": "awareness_context" }
```

---

### Plans

```json
{ "op": "execute_plan", "plan_id": "..." }
```

---

# ⚡ 8. Streaming Implementation

Frontend must:

* open stream connection
* receive token chunks
* append in real-time

Backend stays unchanged.

---

# 🔑 9. Hotkey Integration

Implement:

* global shortcut (Super+Space)
* brings window to front
* focuses input instantly

---

# ⚙️ 10. Performance Requirements

* UI response < 50ms
* streaming latency minimal
* no blocking rendering
* minimal memory footprint
* avoid unnecessary state updates

---

# 🧪 11. Testing Requirements

Test:

### UI

* layout renders correctly
* streaming smooth
* suggestion chip behavior
* plan card interaction

### Integration

* connects to daemon
* handles responses correctly
* preserves context

### Performance

* no lag under load
* no memory leaks

---

# 🔄 12. Migration Strategy

## Step 1

Build Tauri shell alongside Qt (parallel)

## Step 2

Test:

* streaming
* plans
* suggestions
* ambient bar

## Step 3

Compare:

* speed
* UX
* reliability

## Step 4

Switch default UI → Tauri

---

# 🧠 13. Definition of Done

Migration complete ONLY if:

* Tauri UI fully replaces Qt shell
* all assistant flows preserved
* streaming works perfectly
* ambient bar exists
* suggestions + plans function
* hotkey summon works
* backend untouched
* performance equal or better than Qt

---

# 🔥 Final Instruction

This is not just a UI rewrite.

This is:

> **giving Anion a modern, scalable, future-proof interface layer**

Do it cleanly.

Do it once.

Do not break the system.

---
Do both autotesting and manual validation testing for all features