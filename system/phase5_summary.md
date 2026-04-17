# Anion Phase 5: UI Hardening & Observability

## Overview
Phase 5 focused on transitioning the QML frontend from a static, heavily-polling dashboard into a responsive, highly observable AI operating environment. The updates targeted UI stability under load, granular transparency into backend execution, and graceful degradation during service interruptions.

## Key Accomplishments

### 1. Signal Coalescing for UI Stability
*   **Problem:** High-volume event bursts (rapid daemon logs, fast suggestion streams) caused severe UI thrashing, flickering, and high CPU usage due to repeated synchronous `QAbstractListModel` resets.
*   **Solution:** Implemented a robust `CoalescingTimer` in `backend.py`. Rapid data updates are now buffered and flushed exactly once per visual frame window (150ms-300ms).
*   **Impact:** Completely eliminated list flicker and lag. Applied to the system activity feed, proactive bulletin, LLM suggestions, and active context snapshots.

### 2. Tab-Aware Polling Reduction
*   **Problem:** The UI blindly polled all endpoints (D-Bus models, goals, workspaces) continuously, wasting cycles on screens the user was not actively viewing.
*   **Solution:** Integrated dynamic, tab-aware timer management (`_activate_tab_timers`).
*   **Impact:** Base polling intervals were elongated by up to 3x, and background timers are now aggressively suspended unless their designated UI tab is focused. This significantly minimizes the idle compute footprint.

### 3. Execution State Normalization
*   **Problem:** Abstract status strings from decentralized background daemons arrived in chaotic formats (e.g., `"PENDING"`, `"in_progress"`, `"done"`), confusing the QML layer.
*   **Solution:** Instantiated an `ExecutionState` mapping dictionary bridging raw statuses into six canonical primitives: `created`, `approved`, `executing`, `completed`, `failed`, or `reverted`.
*   **Impact:** Enables clean layout delegation in QML, including contextual color-coding and infinite pulsing animations natively tied to the `executing` state.

### 4. Continuous "What is Happening" Transparency Layer
*   **Problem:** The frontend felt like a black box during slow LLM queries or backend data parsing, leaving the user unaware if an intent or model switch was actually processing.
*   **Solution:** Brought backend thread states upward through a new `systemActivity` property bound directly to the UI footer.
*   **Impact:** The UI instantly tells the user exactly what background worker is running (e.g., `"⟳ Processing intent…"`, `"⟳ Switching model…"`).

### 5. Defensive Resilience & Service Health Tracking
*   **Problem:** Malformed D-Bus packets or a terminated background daemon could permanently crash the UI iteration loop.
*   **Solution:** Added try-catch wrappers around model deserialization steps, ensuring that a single malformed packet is safely skipped rather than crashing the loop. Also added a continuous socket ping system (`_ping_and_start`). If the daemon goes off-grid, the QML UI immediately dims and throws up a "System Offline" visual blockade overlay that automatically lifts upon daemon recovery.

### 6. UI Event Tracing
*   **Problem:** Missing telemetry on user-UI interactions meaning the `EventLogger` couldn't trace user journeys completely.
*   **Solution:** Deployed an agnostic `_log_ui_event()` hook to broadcast critical actions back to the daemon's logger namespace.
*   **Logged Actions:** Includes tab switches, intent submissions, model changes, plan approvals/rejections, and suggestion feedback.

## Verification
A dedicated test suite `test_phase5_ui_hardening.py` was introduced to enforce the UI contract logic:
*   Validated the `CoalescingTimer` batching mechanism and scheduling overrides.
*   Validated D-Bus status string reduction via the `ExecutionState` class.
*   Fuzz-tested the `set_items` QAbstractListModels to verify resilience against dict parsing errors.
*   Verified that offline conditions toggle the backend's `service_health` booleans natively to deploy the respective UI overlays.
