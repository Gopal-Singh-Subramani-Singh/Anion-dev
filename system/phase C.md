
# 🚀 Phase C — Memory & Continuity (Deep Prompt)

You are implementing **Phase C: Memory & Continuity** for Anion.

Phase A gave:

* personality
* prompt system
* retrieval (RAG-lite)
* nudges/suggestions

Phase B gave:

* real-time system awareness
* event-driven context
* stable daemon

Phase C must solve the core missing piece:

> **The system must feel like it remembers across time and continues work naturally**

---

# 🧠 1. Core Objective

Transform Anion from:

> “aware in the moment”

into:

> **aware across time with continuity**

After this phase, Anion must:

* remember previous sessions
* connect yesterday → today
* suggest continuation of unfinished work
* surface memory naturally in conversation
* form simple behavioral patterns
* allow user visibility + control of memory

---

# ⚠️ 2. Non-Negotiable Constraints

* DO NOT create a separate memory system (extend existing retrieval)
* DO NOT store raw event logs as memory
* DO NOT bloat prompts with large memory dumps
* DO NOT rely entirely on LLM for memory logic
* DO NOT slow down assistant responses
* DO NOT break Phase A prompt builder
* DO NOT remove user control over memory

---

# 🧩 3. Deliverables

### Core Memory

1. session summary generation
2. session summary storage (embedding-enabled)
3. session resume retrieval
4. memory-aware greeting

### Behavioral Memory

5. repeated file detection (persistent)
6. frequent workspace tracking
7. recent intent tracking

### Memory Visibility

8. memory API endpoints
9. memory deletion/reset

### Integration

10. prompt builder upgrade
11. suggestion system upgrade
12. nudge system upgrade

---

# 🔷 4. Session Summary System

## Goal

Capture:

> “what actually happened in this session”

---

## Trigger

Generate summary on:

* session end (idle > 30 min)
* manual trigger (optional)
* daemon shutdown

---

## Input Data

Use:

* last ~50–100 events from event log
* recent files
* workspace
* recent intents
* awareness signals (from Phase B)

---

## Function

```python
def generate_session_summary(events, context) -> str:
```

---

## Prompt

Must produce:

* 3–5 bullet points
* specific (files, actions, outcomes)
* include:

  * what was worked on
  * what changed
  * what’s unfinished

---

## Example Output

* Worked on auth module, mainly `user.py`
* Multiple edits to login validation logic
* Repeated errors during testing phase
* Did not finish fixing failing test cases

---

## Storage

Store as memory item:

```json
{
  "kind": "session_summary",
  "workspace": "...",
  "text": "...",
  "embedding": ...
}
```

---

# 🔷 5. Session Resume System

## Goal

When user returns:

> system should know where to continue

---

## Retrieval

On assistant open:

```python
last_summary = retrieve_relevant_memories(
    query="last session",
    workspace=current_workspace
)
```

---

## Integration

Feed into:

* greeting
* prompt builder
* suggestions

---

## Behavior

System should suggest:

* resume previous work
* revisit unfinished task
* reopen relevant file

---

# 🔷 6. Memory-Aware Greeting

Upgrade Phase A greeting.

Now must include:

* last session summary
* current workspace
* recent activity

---

## Example

> “You were debugging auth yesterday and kept returning to user.py. Want to continue there?”

---

## Requirements

* max 2 sentences
* natural tone
* no robotic listing

---

# 🔷 7. Behavioral Pattern Engine (Logic-Based)

## DO NOT use LLM here

Use pure logic over event log.

---

## Implement patterns:

### 1. Repeated Files

```python
def get_top_repeated_files(window=3h):
```

---

### 2. Frequent Workspace

```python
def get_frequent_workspace_by_time(hour):
```

---

### 3. Recent Intents

Track last N intents:

* group similar ones
* count repetitions

---

## Store as memory items:

```json
{
  "kind": "pattern",
  "text": "User frequently edits user.py in auth workspace"
}
```

---

# 🔷 8. Memory API

Expose:

```python
get_memory_summary()
list_memory_items(limit=50)
delete_memory_item(id)
reset_memory()
```

---

## Requirements

* user must see memory
* user must delete memory
* no hidden long-term storage

---

# 🔷 9. Prompt Builder Upgrade

Add:

```text
Memory:
- Last session: ...
- Relevant memory:
  - ...
  - ...
- Patterns:
  - ...
```

---

## Constraints

* max 3–5 memory items
* summarized
* no raw logs

---

# 🔷 10. Suggestion System Upgrade

Use memory for:

* resume work
* revisit file
* summarize session
* continue unfinished task

---

## Example

* “Continue auth debugging”
* “Review yesterday’s changes”

---

# 🔷 11. Nudge System Upgrade

Add memory-aware nudges:

### Examples:

* “You were stuck on this file yesterday. Want a fresh look?”
* “This looks similar to what you worked on earlier.”

---

## Combine signals:

* repeated file + past session
* idle + unfinished work

---

# 🔷 12. Data Flow

```
Events → Session Summary → Memory Store (embedded)
          ↓
Retrieval → Prompt Builder → LLM
          ↓
Greeting / Suggestions / Nudges
```

---

# 🔷 13. Storage Strategy

### Short-Term

* in-memory session context

### Medium-Term

* SQLite + embeddings

### Long-Term (light)

* compressed session summaries only

---

# 🔷 14. Testing Requirements

Test:

### Session Summary

* correct structure
* relevant info included

### Retrieval

* returns relevant session memory

### Greeting

* uses memory correctly

### Patterns

* repeated file detection works
* workspace pattern works

### API

* memory visible
* deletion works

### Prompt Builder

* includes memory cleanly
* no overflow

---

# 🔷 15. Definition of Done

Phase C is complete ONLY if:

* session summaries are generated automatically
* summaries are stored + embedded
* system retrieves relevant memory
* greeting references past work
* suggestions use memory
* nudges use memory
* patterns are detected without LLM
* memory is visible + deletable
* prompt builder integrates memory cleanly
* system feels continuous across sessions

---

# 🔥 Final Instruction

This phase is not about storing data.

It is about making the system feel like:

> **it was there yesterday and is still here today**

If Phase B gave you awareness,
👉 Phase C gives you **continuity**.


