
# 🚀 Phase D — AI OS Identity (Assistant-First Shell)

## Deep Implementation Prompt 

You are implementing **Phase D: AI OS Identity** for Anion.

Phases A–C established:

* streaming assistant
* awareness (real system signals)
* memory & continuity
* nudges + suggestions
* retrieval + prompt system

Now the goal is:

> **Make Anion the primary interface to the system—not a feature**

---

# 🧠 1. Core Objective

Transform Anion from:

> “assistant panel”

into:

> **assistant-first operating interface**

After this phase:

* user should naturally interact through Anion
* assistant should feel like the “home layer”
* suggestions → plans → execution should feel fluid
* UI must reflect intelligence states clearly

---

# ⚠️ 2. Non-Negotiable Constraints

* DO NOT rewrite backend systems (Phases A–C stay intact)
* DO NOT break intent → plan → approval flow
* DO NOT remove explainability
* DO NOT introduce heavy UI frameworks
* DO NOT add visual clutter
* DO NOT create multiple interaction paths
* DO NOT make UI flashy at the cost of clarity

---

# 🧩 3. Phase Deliverables

### UI Transformation

1. assistant-first layout (centered)
2. collapsible system panels
3. unified interaction surface

### Interaction System

4. suggestion → plan → execution flow
5. conversational plan UI
6. action buttons (approve / modify / cancel)

### Assistant States

7. greeting state
8. thinking/streaming state
9. nudge state
10. suggestion state
11. plan state
12. summary state

### Input System

13. unified input bar
14. suggestion chip integration
15. inline action triggers

### Invocation

16. global hotkey summon
17. context-aware open

---

# 🔷 4. UI Layout Transformation

## Current (likely)

```
Dashboard | Chat Panel
```

## Target

```
┌─────────────────────────────┐
│                             │
│     Assistant (Primary)     │
│                             │
│  [conversation stream]      │
│                             │
│  [suggestion chip]          │
│  [input bar]                │
│                             │
└─────────────────────────────┘

[ Context Drawer ] [ Workspace Drawer ]
```

---

## Requirements

* assistant occupies central space
* all other system info becomes **secondary**
* panels are:

  * collapsible
  * non-distracting

---

# 🔷 5. Assistant State System

Define explicit UI states.

---

## 5.1 Greeting State

* shown on open
* uses memory context
* styled subtly

---

## 5.2 Streaming State

* text appears progressively
* no layout shift
* smooth append

---

## 5.3 Nudge State

* visually distinct (but not intrusive)
* slightly dimmed tone vs main responses

---

## 5.4 Suggestion State

* appears above input
* 1 chip max
* dismissible

---

## 5.5 Plan State

* shows:

  * natural explanation
  * action buttons

---

## 5.6 Summary State

* shown at session end or on request
* compact, readable

---

# 🔷 6. Interaction Flow (Critical)

## Must feel like:

```
User thought
→ suggestion appears
→ user taps
→ plan appears
→ user approves
→ execution happens
→ result streams
```

---

## DO NOT:

* require multiple UI transitions
* separate thinking and execution paths

---

# 🔷 7. Conversational Plan UI

## Format:

```
"I’ll do the following:
→ create folder
→ initialize git
→ add README

Takes ~2 seconds."

[Proceed] [Modify] [Cancel]
```

---

## Requirements

* human-readable explanation
* steps visible but secondary
* buttons always visible
* must map to existing plan execution system

---

# 🔷 8. Input System

## Unified Input Bar

* supports:

  * free text
  * suggestion clicks
  * quick actions

---

## Behavior

* suggestions populate input
* hitting enter triggers intent pipeline
* no mode switching

---

# 🔷 9. Suggestion Chips Integration

## Position

* above input bar

---

## Behavior

* only 1 at a time
* fade in/out smoothly
* clickable → triggers action

---

## Example

* Resume auth work
* Review yesterday’s changes
* Summarize current file

---

# 🔷 10. Global Hotkey System

## Requirement

* system-wide shortcut (e.g., Super + Space)

---

## Behavior

* opens assistant instantly
* loads current context
* shows greeting or last interaction

---

## Implementation

* hook into OS-level shortcut (Qt or OS binding)
* bring window to front
* focus input

---

# 🔷 11. Context-Aware Open

When opened:

System must immediately know:

* active window
* current file
* session state
* last memory

---

Then:

* show greeting OR
* continue conversation

---

# 🔷 12. UI Component Structure

## Suggested QML components

* `AssistantView.qml`
* `MessageBubble.qml`
* `StreamingText.qml`
* `SuggestionChip.qml`
* `PlanCard.qml`
* `InputBar.qml`
* `ContextDrawer.qml`

---

# 🔷 13. Data Binding

Bind UI to:

* streaming events
* nudge events
* suggestion events
* plan events
* memory context

---

# 🔷 14. Visual Guidelines

* minimal color palette
* soft contrast
* no harsh alerts
* subtle animations only

---

# 🔷 15. Performance Constraints

* UI must remain <50ms response
* no blocking on LLM
* streaming must be smooth
* avoid re-render loops

---

# 🔷 16. Testing Requirements

Test:

### Layout

* assistant is primary
* panels collapse correctly

### Interaction

* suggestion → plan → execute flow works

### States

* all states render correctly

### Hotkey

* opens instantly
* context loaded

### Input

* no lag
* suggestions integrate cleanly

---

# 🔷 17. Definition of Done

Phase D is complete ONLY if:

* assistant is the main UI surface
* suggestions feel natural and helpful
* plans feel conversational
* execution flow is smooth
* UI states are clear and consistent
* hotkey summon works instantly
* user can operate system through assistant comfortably

---

# 🔥 Final Instruction

This phase is not UI polish.

It is:

> **changing how the user interacts with the system**

After this phase:

Anion should feel like:

* not an app
* not a panel

👉 but **the interface to everything**

