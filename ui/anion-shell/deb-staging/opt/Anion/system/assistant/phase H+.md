
# 🚀 Phase H++ — First-Time Experience + Anticipation + High-Signal Behavior System

## Deep Execution Prompt for Antigravity

---

# 🧠 0. Mission

You are building the layer that determines whether Anion:

* feels like a powerful system
  or
* feels like something *alive and indispensable*

Your job is to implement:

> **A system that demonstrates intelligence immediately, reinforces it continuously, and improves itself through use**

---

# 🎯 1. Core Objective

Build a **behavior system** that:

1. creates a strong first impression in < 60 seconds
2. produces consistently high-signal suggestions
3. anticipates user intent based on real behavior
4. suppresses noise aggressively
5. improves itself using real usage feedback

---

# ⚠️ 2. Non-Negotiable Constraints

* ❌ No generic suggestions
* ❌ No onboarding fluff
* ❌ No speculative answers when grounded data exists
* ❌ No repeated low-value nudges
* ❌ No LLM-only reasoning for system questions
* ❌ No UI-only intelligence (must come from backend)

---

# 🧩 3. System Architecture

You must build **4 tightly coupled subsystems**:

```id="system_flow"
User/System Input
→ Context + Awareness + Memory
→ Insight Engine (Phase F)
→ Anticipation Engine (NEW)
→ Suggestion Engine v2 (REWRITE)
→ Behavior Policy Layer (NEW)
→ UI Surface (Tauri)
→ Feedback Loop (NEW)
→ Self-Tuning Adjustments
```

---

# 🔷 4. First-Time Experience Engine (CRITICAL)

## New Module

```python
assistant/first_experience.py
```

---

## Core Flow

### Step 1 — Boot Detection

```python
def detect_first_meaningful_run():
    return not memory.has_user_profile()
```

---

### Step 2 — Context Scan (MANDATORY)

You must NOT greet generically.

Extract:

* active app
* recent files
* workspace
* last session memory (if exists)
* repeated patterns

---

### Step 3 — Insight Generation

```python
def generate_first_insight(context):
```

Must produce:

* 1 sentence
* grounded
* specific
* surprising if possible

---

### Step 4 — Guided Entry

Return structured object:

```json
{
  "message": "...",
  "choices": [
    {"id": "continue", "label": "Continue where I left off"},
    {"id": "changes", "label": "Show what changed"},
    {"id": "explore", "label": "Just explore"}
  ]
}
```

---

### Step 5 — Forced “Wow Moment”

You MUST ensure:

* at least one insight feels unexpected but correct
* user sees memory + awareness immediately

---

## Hard Rule

> If first experience does not impress → system fails

---

# 🔷 5. Anticipation Engine (Advanced)

## New Module

```python
assistant/anticipation.py
```

---

## Core Principle

Anticipation is NOT prediction.

It is:

> **evidence-based expectation of next useful action**

---

## Core API

```python
def predict(context, memory, insights):
    return Prediction(...)
```

---

## Prediction Object

```python
{
    "type": "...",
    "confidence": 0.0,
    "reason": [...signals...],
    "suggestion": "...",
    "preload": [...],
    "cooldown_key": "..."
}
```

---

## REQUIRED Patterns (Deep)

### 1. Resume Thread

* workspace match
* repeated file
* unfinished summary

### 2. Debug Loop

* error + repeated file + time

### 3. Workflow Chain

* app sequence patterns

### 4. Context Drift

* switching too often

### 5. Latent Task Detection

* file touched repeatedly but incomplete

---

## PRELOAD SYSTEM (IMPORTANT)

Before user asks:

```python
if prediction.confidence > 0.7:
    preload_context()
    preload_response()
    preload_plan()
```

---

## HARD RULE

> Never surface anticipation unless confidence > 0.65

---

# 🔷 6. Suggestion Engine v2 (COMPLETE REWRITE)

## New Module

```python
assistant/suggestions_v2.py
```

---

## Goal

Suggestions must feel like:

> “exactly what I needed”

---

## Decision Pipeline

```python
insight → anticipation → memory → context → score → output
```

---

## Scoring Formula

```python
score = (
    relevance * 0.4 +
    recency * 0.2 +
    repetition * 0.2 +
    anticipation_confidence * 0.2
)
```

---

## Output Rules

* only 1 suggestion visible
* must be actionable
* must be grounded

---

## BAD Suggestions (ban these)

* “Summarize file”
* “Check system”
* “Explore features”

---

## GOOD Suggestions

* “Continue auth debugging”
* “Trace failing test path”
* “Review changes in main.py”

---

## SUPPRESSION

```python
if typing or flow_state or score < 0.6:
    return None
```

---

# 🔷 7. Behavior Policy Engine (NEW)

## New Module

```python
assistant/policy.py
```

---

## Purpose

Decide:

* when to speak
* when to stay silent
* how strong to surface

---

## Output Levels

| Level | Behavior          |
| ----- | ----------------- |
| 0     | silence           |
| 1     | suggestion chip   |
| 2     | ambient preview   |
| 3     | nudge             |
| 4     | assistant message |

---

## Decision Inputs

* confidence
* interruption cost
* past success rate
* user activity

---

# 🔷 8. Feedback + Self-Tuning Loop

## New Module

```python
assistant/feedback.py
```

---

## Track Outcomes

For every suggestion:

```python
{
    "shown": True,
    "clicked": True/False,
    "ignored": True/False,
    "executed": True/False
}
```

---

## Adjust System

```python
if suggestion_type_acceptance < threshold:
    lower_priority()

if repeated_success:
    boost_confidence()
```

---

## HARD RULE

> System must improve from usage, not manual tuning only

---

# 🔷 9. UI Integration Rules (Tauri)

Frontend must:

* display anticipation subtly
* show only 1 suggestion
* prioritize clarity over features
* surface insight first, not buttons

---

## Ambient Bar Behavior

Show:

```text
◉ anion · auth · 2h14m · user.py
💡 “You’re back in the same debugging flow”
```

---

## Launcher Behavior

Typing:

> continue

→ MUST trigger anticipation + continuity

---

# 🔷 10. Validation Requirements

System must log:

* prediction accuracy
* suggestion acceptance rate
* nudge usefulness
* fallback usage

---

# 🔷 11. Definition of Done

Phase is complete ONLY if:

* first-time experience produces “wow”
* suggestions feel personal
* anticipation feels correct
* noise is low
* system adapts over time
* user naturally follows suggestions

---

# 🔥 Final Instruction

You are not building features.

You are building:

> **a system that behaves like it understands the user**

Every output must pass:

> “Would this feel intelligent to a human?”

If not:

* do not show it

---

# 🧠 Final Insight

After this phase:

* Anion stops being reactive
* Anion becomes anticipatory
* Anion becomes personal
* Anion becomes **habit-forming**

