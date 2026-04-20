We are completing and hardening Phase 12 of Anion:
- Conversational Assistant Layer
- Natural language interaction interface
- Context-aware responses grounded in system state
- LLM-assisted reasoning without bypassing system control

DO NOT redesign backend architecture.
DO NOT allow LLM to execute actions directly.
DO NOT bypass safety, execution, rollback, or confidence systems.

This phase is strictly about:
- adding conversational UX on top of existing system
- improving user interaction quality
- making Anion feel like an assistant while preserving deterministic behavior

---

## CORE GOAL

Enable users to:

- ask questions about system state
- request actions conversationally
- understand context naturally
- interact with Anion as an assistant

WITHOUT compromising:
- safety
- determinism
- explainability

---

## PART 1 — Conversational Interface

1. Implement assistant chat surface:

- integrated into existing panel (DO NOT create separate system)
- supports:
  - user messages
  - assistant responses
  - action suggestions

2. UI Behavior:

- message-based interaction
- clear separation:
  - user input
  - assistant response
  - system actions

3. Must:

- remain lightweight
- not block UI
- not introduce heavy rendering

4. Observability:

Emit:
- assistant.chat_opened
- assistant.message_sent
- assistant.message_received

---

## PART 2 — Message Processing Pipeline

1. Input Handling:

User message → classify into:

- command intent
- query (information)
- hybrid (query + action)

2. Routing:

- commands → Phase 9 pipeline (intent → plan → execution)
- queries → LLM + semantic system
- hybrid → split:
  - explanation + optional action

3. MUST:

- never allow direct execution from LLM output
- always go through intent system

---

## PART 3 — Context-Aware Responses

1. Responses must be grounded in:

- memory system (Phase 3)
- semantic graph (Phase 6)
- execution history (Phase 2)
- behavior system (Phase 7)

2. Examples:

- "what am I doing?"
- "what changed today?"
- "what files are related to this?"
- "what did you just do?"

3. Response Requirements:

- structured + readable
- not hallucinated
- based on real system data

---

## PART 4 — LLM Usage Constraints

1. LLM is allowed for:

- intent parsing
- plan generation
- summarization
- explanation
- phrasing responses

2. LLM MUST NOT:

- execute commands
- access system directly
- bypass safety layer
- produce actions without validation

3. All actions must go through:

- Intent Engine
- Execution Engine
- Confidence Routing

---

## PART 5 — Conversational Memory

1. Maintain session context:

- recent messages
- recent actions
- current workspace

2. Scope:

- short-term only (session-level)
- do NOT create persistent chat memory beyond existing systems

3. Behavior:

- context improves responses
- must not create unpredictable outputs

---

## PART 6 — Assistant Suggestions

1. Assistant may suggest:

- actions
- related files
- automation triggers
- workspace changes

2. Behavior:

- suggestions must:
  - be relevant
  - not spam user
  - respect Phase 7 behavior rules

3. Must include:

- reason ("why this suggestion?")
- confidence

---

## PART 7 — Explainability Integration

1. Every assistant response involving system state must:

- be explainable
- link back to real data

2. Provide:

- inline reasoning
- optional "why?" expansion

3. Must NOT:

- produce vague or generic explanations

---

## PART 8 — Execution from Conversation

1. When user requests action:

- system must:
  - generate plan
  - show plan
  - execute via existing pipeline

2. Conversation must not:

- bypass plan visualization
- skip confirmation rules

3. UI must clearly show:

- transition from conversation → execution

---

## PART 9 — Failure Handling

1. If LLM fails:

- fallback to:
  - deterministic response
  - system message

2. If query has no answer:

- respond:
  - "I don't have enough context"

3. Must NOT:

- hallucinate
- fabricate system state

---

## PART 10 — Performance & Stability

1. Ensure:

- chat UI remains responsive
- LLM calls do not block interaction

2. Use:

- timeouts
- fallback responses

3. Limit:

- message size
- context window

---

## PART 11 — Observability

Emit events:

- assistant.query_received
- assistant.response_generated
- assistant.response_failed
- assistant.suggestion_shown

Include:
- latency_ms
- query type (command/query/hybrid)

---

## PART 12 — Testing Requirements

Add tests for:

- message classification
- correct routing (query vs command)
- semantic grounding of responses
- failure handling
- fallback behavior
- UI stability under rapid input

Manual validation:

- ask:
  - "what am I doing?"
  - "show related files"
  - "open browser"
  - "what changed today?"
- verify:
  - correct routing
  - no hallucination
  - correct execution

---

## PART 13 — Documentation

Provide:

1. Conversational Architecture
- flow from message → response

2. LLM Usage Rules
- allowed vs forbidden operations

3. Context Handling
- what data is used

4. Known Limitations (v1)

---

## OUTPUT FORMAT

1. Summary of conversational layer implementation
2. UI components added
3. Integration points used
4. LLM usage details
5. Response behavior rules
6. Performance characteristics
7. Edge cases handled
8. Remaining limitations

---

## SUCCESS CRITERIA

User can:

- ask natural questions about system
- receive accurate, grounded answers
- request actions conversationally
- see plans before execution
- understand responses

AND

System ensures:

- no hallucination of system state
- no unsafe execution
- deterministic behavior

---

If achieved:

→ Anion becomes a real conversational assistant  
→ Phase 12 is complete