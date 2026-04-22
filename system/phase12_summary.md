# Anion Phase 12: Conversational Assistant Layer

## 1) Summary Of Conversational Layer Implementation

Phase 12 adds a conversational UX on top of existing Anion services without redesigning backend architecture.
The assistant now supports message-style interaction, grounded query answering, conversational action requests, and explicit plan transition before execution.

Key guarantees preserved:
- No direct action execution from LLM output.
- Command requests are routed into existing intent plan services.
- Safety and deterministic controls remain enforced by existing intent/execution layers.
- Fallback responses are deterministic when LLM is unavailable.

## 2) UI Components Added

In the existing Qt panel (`system/anion_ui_qt/ui/Main.qml`):
- New integrated `ASSIST` tab in the existing tab stack.
- Chat transcript list with explicit message kinds:
  - user
  - assistant
  - system_action
  - suggestion
- Assistant input composer with send action.
- Pending-plan control strip with explicit approve and execute actions.

In backend (`system/anion_ui_qt/backend.py`):
- `AssistantChatModel` (`QAbstractListModel`) with bounded history for UI stability.
- `assistantChatModel` property for QML binding.
- Session-scoped pending plan state for conversational execution transitions.

## 3) Integration Points Used

No backend redesign was introduced. Existing integration points were reused:
- `intent` service via `DBusBridge.create_plan/approve_plan/execute_plan`
- `events_tail` (execution history and observability context)
- `memory_recall` (memory grounding)
- `files_search` (semantic related-file grounding)
- `coordinator_suggestions` (behavior-aware suggestions)
- `workspace` APIs for active workspace context

## 4) LLM Usage Details

LLM is used only for explanation phrasing and summarization of grounded context.

Allowed operations implemented:
- grounded explanation phrasing for query/hybrid responses
- natural-language refinement from deterministic evidence

Forbidden operations enforced:
- no command execution from LLM text
- no plan execution from LLM output
- no bypass of intent plan approval and execution path

If LLM fails or returns invalid output, assistant falls back to deterministic grounded response.

## 5) Response Behavior Rules

Message classification:
- `command`
- `query`
- `hybrid`

Routing behavior:
- command: generate plan through intent service, show in conversation, require explicit approval/execution
- query: build grounded response from memory/semantic/history/behavior context
- hybrid: provide explanation + plan transition

Grounding and explainability:
- responses are built from real data payloads
- suggestions include reason and confidence
- no-context response is explicit: `I don't have enough context.`

## 6) Performance Characteristics

- Chat processing runs via existing worker-thread pattern (`_start_worker`) to avoid UI blocking.
- Message input is size-limited and sanitized.
- Context fetches use bounded item counts and timeouts.
- Chat model is capped to a fixed row budget to keep rapid input stable.

## 7) Edge Cases Handled

- LLM unavailable or timeout: deterministic fallback response.
- Missing system context: explicit no-context response.
- Rapid chat spam: model row cap prevents unbounded growth.
- Plan creation unavailable: fallback to deterministic intent summary path.
- Suggestions are shown with explicit confidence and reason.

## 8) Remaining Limitations (v1)

- Plan controls in assistant view currently target a single pending assistant plan at a time.
- Query classification is rule-first and may need additional tuning for ambiguous natural language.
- Grounded response quality depends on availability of recent events/memory/indexed files.
- Assistant conversation memory is intentionally session-only and not persisted beyond existing systems.
