# Phase 12: Conversational Assistant Layer — Summary

## 1) Conversational Architecture

Flow:
- User message (chat panel in existing Spotlight tab)
- Message classification (`command` / `query` / `hybrid`)
- Routing:
  - `command` → intent planning path (`intent_v1` via `createIntentPlan`) with approval-first UX
  - `query` → grounded context response path (`context_pack`, `events_tail`, `files_search`, optional LLM phrasing)
  - `hybrid` → grounded response + plan suggestion path
- Assistant response + optional suggestion rendered in chat history

No direct LLM execution is performed.

## 2) LLM Usage Rules

Allowed:
- Response phrasing for context-grounded answers
- Summarization from bounded system context

Forbidden:
- Direct command execution
- Bypassing intent/safety/preflight flow
- Producing executable actions without plan + confirmation path

## 3) Context Handling

Assistant responses use short-term, session-scoped context:
- Recent conversation messages/actions (in-memory deque)
- `context_pack` (recent terminal history, errors, undo hints, summaries)
- `files_search` for related-file requests
- Current selected file path (when available)

Context is bounded and truncated to keep responses deterministic and responsive.

## 4) Observability

Added assistant event emission:
- `assistant.chat_opened`
- `assistant.message_sent`
- `assistant.message_received`
- `assistant.query_received`
- `assistant.response_generated`
- `assistant.response_failed`
- `assistant.suggestion_shown`

Response/query events include `query_type`; generated/failed paths include `latency_ms`.

## 5) Known Limitations (v1)

- Query grounding is intentionally conservative; unanswered requests return: `"I don't have enough context."`
- Hybrid commands currently generate plans from the original message (no deep query/action splitting yet).
- Chat UI is lightweight and non-blocking, but does not yet include rich thread controls (pin/retry/edit).
