# Phase F — Deep Intelligence Loop / Grounded Behavior Synthesis

## Deep implementation prompt for Antigravity

You are implementing **Phase F: Deep Intelligence Loop / Grounded Behavior Synthesis** for the Anion AI-powered OS project.

Phases A–E already established:

* Alive Core
* real system awareness
* memory & continuity
* assistant-first shell
* ambient presence layer

Phase F must solve the next critical gap:

> **All existing intelligence must behave like one grounded, continuously thinking system**

This phase is not about adding another feature surface.
It is about **connecting the brain to the body**.

The core problem to solve is this:

* the UI may be connected
* streaming may work
* memory may exist
* awareness may exist
* presence may exist

but if a user asks a grounded system question like:

* “what files changed?”
* “what was I doing?”
* “what app is using resources?”
* “what kept failing earlier?”
* “continue where I left off”

and Anion returns a generic LLM-style answer, then the alive feeling breaks immediately.

Phase F must eliminate that class of failure.

---

## 1. Phase Objective

Build the first true **cross-system intelligence loop** for Anion.

After this phase, Anion must:

1. route user inputs through the real Anion pipeline every time
2. prefer deterministic grounded answers when the question is about system state
3. combine awareness + memory + context + intent into one coherent response path
4. produce a small number of high-quality insights from combined signals
5. know when to speak and when not to
6. avoid generic LLM fallback for questions that should be answerable from local system context
7. make the ambient presence layer and full assistant both feel meaningfully intelligent

The result should make Anion feel like:

* it understands what is happening
* it understands what has been happening
* it knows what matters
* it responds from real context, not generic language-model habit

---

## 2. Non-Negotiable Constraints

You must respect all of the following:

* **Do not redesign Phases A–E**
* **Do not replace the daemon, awareness engine, continuity engine, or prompt builder**
* **Do not introduce a second intent or assistant pipeline**
* **Do not make the frontend responsible for intelligence**
* **Do not bypass the existing safety / plan / approval model**
* **Do not answer system-state questions through raw LLM chat if deterministic grounding exists**
* **Do not invent data when grounded data is missing**
* **Do not create giant monolithic “intelligence” files**
* **Do not overuse LLM calls for things that can be solved with logic**
* **Do not introduce expensive latency-heavy reasoning loops on every interaction**
* **Do not degrade the responsiveness gained in earlier phases**
* **Do not create intrusive behavior or excessive nudging**

This phase should be implemented as an orchestration and synthesis layer over existing capabilities.

---

## 3. Expected Architectural Fit

This phase must extend the existing architecture already built:

* `aniond`
* awareness engine
* continuity engine
* retrieval / memory store
* prompt builder
* nudges
* suggestions
* ambient presence model
* assistant-first UI
* plan execution / approval system
* event log
* Tauri or Qt shell depending on active UI shell at this stage

If equivalent modules already exist for routing, context lookup, plan formatting, or assistant handling, extend those.

Do not create an unrelated “smart mode” or parallel assistant.

---

## 4. Deliverables Required in This Phase

Implement all of the following.

### A. Unified Grounded Request Pipeline

Every assistant input from every UI surface must go through one real backend request path.

### B. Deterministic Routing Layer

Queries about system state, recent files, workspace activity, history, and resource usage must route to grounded local handlers before any raw LLM answer path.

### C. Insight Synthesis Layer

Create a lightweight intelligence layer that converts combined system signals into one or two meaningful interpretations.

### D. Behavior Timing Layer

Improve when Anion surfaces insights, nudges, or silence based on flow, focus, and user activity.

### E. Cross-System Loop Integration

Ensure context, awareness, memory, suggestions, nudges, and assistant replies all feed one another coherently.

### F. Grounded Fallback Rules

If data is unavailable, Anion must say so explicitly and gracefully instead of responding generically.

### G. Quality-Controlled Response Composition

Responses should prefer:

* grounded facts first
* interpretation second
* question/offer third, if relevant

---

## 5. Detailed Functional Requirements

# 5.1 Unified Backend Request Path

Implement or enforce a single canonical assistant request entry point for all UI surfaces.

## Problem being solved

The system currently risks situations where:

* one shell path uses the full Anion pipeline
* another shell path sends raw chat directly to an LLM or fallback endpoint

This must be eliminated.

## Requirements

All requests from:

* full assistant view
* ambient bar expansion
* suggestion chip clicks
* nudge-triggered followups
* hotkey summon interactions
* plan modification prompts

must pass through the same backend pipeline.

## Required actions

Identify all active request paths and consolidate them through one canonical entry point, such as:

* `handle_assistant_request(...)`
* or equivalent existing assistant orchestrator

## This canonical path must do:

1. input normalization
2. request type classification
3. deterministic routing check
4. context + memory gathering
5. prompt builder invocation if LLM path needed
6. plan path if execution-related
7. structured response assembly
8. streaming event emission if appropriate

## Definition of done

* every UI surface reaches the same backend assistant request handler
* no plain direct-chat fallback path remains for normal assistant interactions
* logging can prove which route each request took

---

# 5.2 Request Classification Layer

Before routing, classify each request into a small number of operational classes.

## Suggested classes

Implement a deterministic or hybrid classifier for categories like:

1. **grounded_system_query**

   * recent files
   * changed files
   * active app
   * CPU/RAM usage
   * what happened recently
   * what was I doing
   * what failed
   * what workspace is active

2. **memory_continuity_query**

   * continue where I left off
   * what did I do earlier
   * what was I working on yesterday
   * unfinished work

3. **assistant_reasoning_query**

   * help me think
   * summarize
   * compare
   * draft
   * explain

4. **execution_intent**

   * open this
   * create that
   * switch workspace
   * run something
   * change layout

5. **meta_query**

   * what can you do
   * why did you say that
   * what are you tracking
   * what do you remember

## Requirements

* classification must be cheap and reliable
* use logic/rules where possible
* only use LLM classification if needed and bounded
* log final chosen class for debugging

## Definition of done

* requests are consistently categorized
* deterministic queries are identified before response generation

---

# 5.3 Deterministic Routing Layer

Implement a grounded routing layer that intercepts system-state questions before they hit generic LLM response generation.

## Required principle

If the answer can be derived from local system state, recent event history, awareness snapshots, continuity data, or memory store, Anion must answer from those first.

## Required initial deterministic handlers

Implement or strengthen handlers for at least the following:

### 1. Recent changed files

Questions like:

* what files changed
* what changed recently
* what files did I edit
* recent file modifications

Handler should use:

* awareness/file watcher events
* current session recent files
* continuity recent summaries if relevant

Return:

* compact grounded list
* optionally grouped by session/workspace/recentness

### 2. Current active context

Questions like:

* what am I working on
* what app is active
* what file is open
* where am I right now

Handler should use:

* awareness active window
* focus context
* recent files
* current workspace

### 3. Resource state

Questions like:

* what is using CPU
* why is system slow
* what’s spiking resources

Handler should use:

* awareness resource snapshot
* top-process data if available
* current active app context

### 4. Continuity / past work

Questions like:

* what was I doing
* continue where I left off
* what did I work on earlier
* what was unfinished

Handler should use:

* continuity summaries
* relevant memory items
* repeated-file patterns
* recent intent patterns

### 5. Repeated errors / problems

Questions like:

* what kept failing
* what errors happened earlier
* what was wrong last time

Handler should use:

* session summaries
* continuity extracted error signals
* event log if structured error events exist

## Response rules for deterministic handlers

Responses must be:

* grounded
* concise
* structured naturally
* optionally followed by a helpful offer

Example:

* “Recently changed files in this session: `user.py`, `main.py`, and `test_phaseC.py`. You’ve returned to `user.py` the most. Want a quick summary of what changed?”

## If data is missing

Say:

* “I don’t have recent file-change data available right now.”
  not:
* a generic speculative answer

## Definition of done

* system-state queries no longer produce generic LLM-style answers when data exists
* deterministic routing can be observed in logs/tests

---

# 5.4 Grounded Response Composer

Create a response-composition layer that standardizes how grounded answers are phrased.

## Purpose

Deterministic answers should not feel robotic or dumpy. They must still sound like Anion.

## Required response structure

For grounded answers, compose in this order:

1. **Observed fact**

   * what the system knows

2. **Optional interpretation**

   * what it likely means

3. **Optional offer**

   * what Anion can do next

Example:

* “Recently modified files: `main.py`, `assistant/prompt_builder.py`, and `test_phaseF.py`. Most of the activity is around assistant routing. Want me to summarize the changes?”

## Requirements

* use unified Anion voice
* do not sound like logs
* do not over-explain
* do not speculate beyond evidence

## Implementation

Create a helper such as:

* `compose_grounded_response(observation, interpretation=None, offer=None)`

## Definition of done

* grounded answers feel natural but remain factual
* response style is consistent across handlers

---

# 5.5 Insight Synthesis Layer

Implement a lightweight insight layer that turns multiple signals into a small number of useful interpretations.

## This is the key “alive” unlock

Right now the system may know:

* CPU is high
* a file is repeated
* a session is long
* a recent traceback happened
* app switching is high

But unless it can combine those into:

> “You’ve been bouncing between files and hit errors earlier—looks like something is stuck.”

it still feels fragmented.

## Requirements

Create a synthesis module such as:

* `assistant/insights.py`
* `InsightEngine`

This module must consume:

* awareness snapshot
* continuity context
* recent memory items
* current workspace
* optional recent intents
* optional recent errors

## Implement initial insight patterns

At minimum implement:

### 1. Stuck debugging pattern

Signals:

* repeated same file
* recent error/traceback
* long session or repeated revisits

Output:

* “You’ve been circling `user.py` and hit errors earlier. Looks like debugging is still unresolved.”

### 2. Compile/build pressure pattern

Signals:

* high CPU spike
* terminal/build tool active
* recent code file modifications

Output:

* “CPU is spiking while you’re in a build/dev context. This looks more like active compilation than random system load.”

### 3. Context switching overload

Signals:

* rapid window switching
* several recent files/apps
* no strong focus target

Output:

* “You’ve been bouncing across apps and files a lot. This may be context-switching more than progress.”

### 4. Strong focus / flow pattern

Signals:

* one dominant file or app
* low switching
* steady session
* no interrupt-worthy issue

Output:

* mostly stay quiet
* optionally suppress weak nudges

### 5. Resume-ready pattern

Signals:

* current workspace matches previous session
* continuity summary indicates unfinished work
* repeated file from last session reappears

Output:

* “You’re back in the same area as last session—`main.py` still looks like the unfinished thread.”

## Requirements

* insights must be based on evidence
* one or zero insights at a time is fine
* do not spam multiple simultaneous interpretations
* these insights should feed greetings, nudges, suggestions, and optionally direct replies

## Definition of done

* the system can produce a meaningful combined interpretation from multiple signals
* this improves perceived intelligence significantly

---

# 5.6 Behavior Timing / Interruption Control

Implement better logic for when Anion should surface something and when it should stay quiet.

## Problem being solved

Correct insights at the wrong time feel annoying, not intelligent.

## Required timing inputs

Use:

* active typing / recent input timing if available
* idle state
* flow / focus inference
* nudge cooldown
* recent assistant interaction
* whether the assistant is already open

## Required rules

Implement rules such as:

### Suppress weak nudges when:

* user is actively typing
* user is in a strong focus pattern
* another nudge fired recently
* assistant is already busy streaming something unrelated

### Allow nudges when:

* user pauses after a high-signal situation
* user returns from idle
* a strong resume insight exists
* a real anomaly or repeated problem is detected

### Escalate only when confidence is high

Do not use the ambient presence layer for low-value chatter.

## Suggested implementation

Extend nudge and suggestion engines with:

* `should_surface_now(...)`
* `surface_confidence(...)`
* `interruption_cost(...)`

## Definition of done

* behavior feels more timely
* fewer weak or badly timed nudges appear

---

# 5.7 Suggestions Upgrade with Grounded Context

Upgrade suggestions to be more specific and evidence-backed.

## Current problem

Suggestions may be technically valid but still generic:

* “Summarize app.py”
* “Save & wind down”

They should instead reflect actual situation.

## Examples of improved suggestions

* “Review recent changes in `main.py`”
* “Resume unfinished auth debugging”
* “Check the process driving CPU usage”
* “Compare today’s edits with last session”
* “Summarize what changed in this workspace”

## Requirements

Suggestion generation must use:

* deterministic handler outputs when appropriate
* continuity patterns
* insight engine results
* awareness context

## Constraints

* still show at most one suggestion chip
* keep suggestions concise
* avoid repeating the same chip too often

## Definition of done

* suggestions feel more personal and grounded
* suggestion quality noticeably improves

---

# 5.8 Nudge Upgrade with Grounded Explanations

Improve nudges so they are not just trigger messages but meaningful micro-insights.

## Example change

Instead of:

* “CPU usage is at 100%. A heavy process may be running.”

Prefer:

* “CPU is spiking while your dev build is active. Want me to check what’s consuming it?”

Instead of:

* “Idle recovery detected.”

Prefer:

* “You were paused for a while. You left off around `test_phaseC.py` and an unfinished continuity task.”

## Requirements

* nudges must use evidence-backed phrasing
* if enough evidence is not available, keep them minimal
* avoid raw metric-only wording unless necessary

## Definition of done

* nudges sound like observations, not system alerts

---

# 5.9 Grounded Fallback Policy

Create strict fallback rules to prevent generic ungrounded answers for grounded system questions.

## Requirements

If a request is classified as grounded_system_query or memory_continuity_query:

### First attempt

* deterministic handler

### Second attempt

* deterministic handler + retrieval augmentation

### Third attempt

* structured fallback statement

Only after these fail, if appropriate:

* use a constrained LLM explanation that explicitly says data is unavailable

## Required fallback style

Good:

* “I don’t have recent file-change data available from this session right now.”

Bad:

* “You might want to check a file manager or use diff.”

## Definition of done

* generic raw-LLM advice is no longer the default for grounded questions

---

# 5.10 Meta Transparency Paths

When the user asks why Anion said something or what it is tracking, answer from real internal state.

## Required meta queries

Support or improve handling for:

* why did you suggest that
* why did you say that
* what are you tracking
* what do you remember
* how do you know that

## Requirements

Use:

* recent insight source
* recent nudge source
* recent deterministic handler source
* memory API
* awareness context

Responses should explain briefly:

* what signal(s) triggered the behavior
* what evidence was used
* what uncertainty exists

## Definition of done

* Anion can explain itself in a grounded way

---

# 5.11 Ambient Presence Layer Integration

The ambient presence layer from Phase E must now reflect stronger intelligence, not just status.

## Requirements

The ambient bar/capsule must be able to show:

* a stronger nudge preview
* a meaningful insight preview when appropriate
* better status distinction between:

  * idle
  * thinking
  * has grounded insight
  * degraded / unavailable

## Constraints

* do not overload the bar with text
* keep preview to one short useful line
* still avoid popups

## Example preview

* “You’re back in the same unfinished auth flow.”
* “CPU spike looks tied to your dev build.”
* “Most changes today are in `main.py` and `prompt_builder.py`.”

## Definition of done

* ambient presence feels more intelligent, not just more visible

---

# 5.12 Full Cross-System Loop

Implement the first full loop across major systems.

## Required loop

The following cycle must exist:

awareness / activity
→ event log
→ continuity summary / patterns
→ insight synthesis
→ suggestions / nudges / grounded answers
→ assistant interaction
→ actions / plans / new events
→ updated continuity

## Requirements

* no dead-end subsystems
* each major subsystem should inform at least one other subsystem
* loop must be traceable in logs/debugging

## Definition of done

* the system behaves like one loop, not isolated parts

---

## 6. Required Module / Code Structure

Adapt names to the repo, but preserve the separation of concerns.

Suggested additions or extensions:

* `assistant/request_router.py`

  * canonical request entry point
  * classification
  * deterministic routing decision

* `assistant/grounded_handlers.py`

  * recent changed files
  * active context
  * resource state
  * continuity / past work
  * repeated errors

* `assistant/response_composer.py`

  * grounded response phrasing helpers

* `assistant/insights.py`

  * cross-signal synthesis logic

* `assistant/interruption.py`

  * timing / interruption control

* `assistant/meta_explain.py`

  * why-did-you-say-that handlers

If equivalent modules already exist, extend them rather than duplicating.

---

## 7. Event and Data Contracts

Define or extend structured contracts for routed requests and grounded responses.

At minimum support concepts like:

### Request routing metadata

* `request_id`
* `request_class`
* `route_type`
* `used_deterministic_handler`
* `used_retrieval`
* `used_llm`
* `used_plan_path`

### Insight object

* `kind`
* `text`
* `confidence`
* `signals`
* `timestamp`

### Grounded response source metadata

* `source_type`
* `source_refs`
* `confidence`
* `has_offer`

Use existing patterns if already present.

---

## 8. UI / Shell Integration Requirements

Integrate this phase cleanly with the active shell (Qt/QML or Tauri if migration has happened).

## Required UI-level behavior

* no UI should directly call a raw chat endpoint for normal assistant operation
* all UI input goes through the canonical backend route
* grounded answers should render like normal assistant responses
* suggestions and nudges should show improved wording from insight engine
* ambient bar preview should use synthesized insight text when available

## Constraints

* do not create visible debugging clutter in user UI
* backend route/debug metadata can be logged or inspected separately

---

## 9. Logging / Observability Requirements

Add enough logging to debug routing and grounding without drowning the system.

## For each assistant request, log:

* request text
* classified request type
* selected route
* deterministic handler used or not
* retrieval used or not
* LLM used or not
* response source summary

## For insight generation, log:

* top signals considered
* insight selected or suppressed
* reason for suppression if none surfaced

## Requirement

Logs must make it easy to prove that:

* “what files changed?” used the file-change handler
* “what was I doing?” used continuity
* generic LLM fallback did not happen unless justified

---

## 10. Testing Requirements

Add or extend tests for this phase. Do not ship without tests.

## Required test coverage

### Unified request routing

* all assistant input surfaces resolve to same backend path
* no direct-chat bypass remains

### Classification

* grounded system queries classify correctly
* continuity queries classify correctly
* execution intents classify correctly

### Deterministic handlers

* recent changed files returns grounded file list
* active context returns current workspace/file/app
* continuity handler returns past-work summary
* resource handler returns real metrics/process context
* repeated errors handler returns grounded error memory

### Response composition

* grounded response style is natural and concise
* no robotic data dumps
* no speculation beyond evidence

### Insight engine

* stuck debugging insight fires when conditions match
* compile/build insight fires when conditions match
* context-switch insight fires when conditions match
* flow-state suppresses weak nudges
* resume-ready insight fires correctly

### Interruption logic

* suppresses during active typing
* suppresses low-confidence nudges
* allows strong resume or anomaly insight

### Fallback policy

* missing data produces explicit grounded unavailability response
* generic vague LLM advice is not used for grounded queries

### Ambient integration

* ambient preview uses synthesized insight when available
* no duplicate or conflicting assistant state

### Meta transparency

* “why did you say that” returns real signal explanation

Create a phase-specific suite such as `test_phaseF.py` if that matches existing conventions.

---

## 11. Implementation Priorities

If you need to sequence the work internally, do it in this order:

1. canonical request router
2. classification layer
3. deterministic grounded handlers
4. grounded response composer
5. fallback policy enforcement
6. insight synthesis engine
7. interruption / timing control
8. suggestions + nudges upgrade
9. ambient presence integration
10. meta transparency handlers
11. tests
12. refinement

---

## 12. Definition of Done

This phase is complete only if all of the following are true:

* all assistant requests use one canonical backend route
* grounded system questions no longer produce generic LLM answers when local data exists
* deterministic handlers answer recent files, current context, continuity, resource, and error-history questions
* the system can synthesize at least a small set of meaningful insights from combined signals
* nudges and suggestions become more evidence-backed and less generic
* interruption timing improves
* ambient presence previews become more intelligent
* fallback behavior is explicit and grounded when data is unavailable
* Anion can explain why it said or suggested something
* logs/tests can prove routing and grounding behavior
* Anion feels significantly more alive in real use because intelligence is now visible and coherent

---

## 13. Output Format Required From You

Produce the implementation as follows:

1. identify the relevant existing files/modules to modify
2. create any new modules needed for this phase
3. show the exact code changes
4. explain integration points briefly
5. add/update tests
6. summarize how to run and verify the phase locally

Do not return only a plan. Implement the phase.

---

## 14. Final Instruction

Treat this as the phase where Anion finally starts behaving like one mind.

The result should make Anion feel like:

* it knows what is happening
* it knows what happened earlier
* it knows what matters right now
* it can answer from real context
* it can surface one useful insight at the right moment
* it avoids fake intelligence