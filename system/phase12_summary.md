# Anion Phase 12: Conversational Assistant Layer

## 1) Conversational architecture
- User message enters the existing main panel chat surface (`Main.qml`).
- Backend classifies each message as `command`, `query`, or `hybrid`.
- Routing:
  - `command` → existing `intent_v1` / plan path (approval-first for actions).
  - `query` → grounded context assembly + assistant response generation.
  - `hybrid` → grounded explanation + intent plan creation for optional action.

## 2) LLM usage rules (enforced)
Allowed:
- phrasing grounded responses
- summarization from bounded context

Forbidden:
- direct command execution
- bypass of Intent Engine / plan approval
- unsafe direct system access

All actionable requests are staged through plan creation and existing approval flow.

## 3) Context handling
Responses are grounded from existing systems:
- context pack (recent activity + summaries)
- semantic file search hits
- session-level short-term chat memory (bounded in-memory only)
- active workspace + current behavior/status

If context is insufficient, assistant returns:
`I don't have enough context.`

## 4) Observability
Assistant emits:
- `assistant.chat_opened`
- `assistant.message_sent`
- `assistant.query_received`
- `assistant.message_received`
- `assistant.response_generated`
- `assistant.response_failed`
- `assistant.suggestion_shown`

All include `query_type` and `latency_ms` metadata.

## 5) Known limitations (v1)
- Query grounding is bounded and intentionally conservative.
- Suggestions are lightweight and capped to prevent spam.
- Session memory is short-term only; no new persistent chat store is introduced.
