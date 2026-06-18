# Anion v1 Final Documentation

## 1. Executive Summary
Anion is a privacy-first, locally operated AI assistant layer built specifically for the Linux desktop. It is feature-complete for the current Linux-only v1 scope. Over its development lifecycle, Anion evolved from a basic UI mock into a live cognitive operating layer. It seamlessly connects a rich Electron/React frontend shell (`anion-shell`) with a Python backend architecture orchestrating Ollama LLMs, local search, dynamic memory, tool-calling agents, systemd services, and cross-device sync. Anion is now fully integrated with real-time system awareness, a dedicated ARIA voice assistant layer, a bounded terminal sandbox, and strong privacy guardrails.

## 2. Product Overview
Anion is an advanced AI desktop operating layer. 

**Core Problem Solved:** Bridging the gap between disjointed command-line tools, local filesystems, cross-device workflows, and AI assistants. It creates a cohesive, context-aware environment where the AI "lives" alongside the user on the OS, understanding their active window, CPU usage, recent files, and past terminal interactions.

**System Type:** Hybrid AI Desktop Shell / Voice Assistant.
**Target User:** Power users, developers, and knowledge workers running Linux.
**Platform:** Linux-focused. The backend relies heavily on `systemctl --user`, FUSE mounts, and Linux window managers (Sway, i3, X11 via `wmctrl`/`xdotool`). The UI is packaged via Electron-Builder (AppImage).
**v1 Completion Status:** Implemented local processing, agentic voice assistant (ARIA), cross-device E2E encrypted sync, persistent memory, and live system context integration. All previously dormant daemon modules (pub/sub message bus, crash recovery engine, semantic ranker, and NaCl cross-device dataplane) have been successfully integrated. The UI is bound to real-time backend states, decoupling it from mock data. The system is ready for beta/release-candidate (RC) usage.

## 3. Repository Map

The Anion codebase is organized into logical boundaries:

- **`system/`**: The core Python backend. Contains daemons (`aniond.py`, `anion_agentd.py`), HTTP bridges, terminal tooling (`anion_term/`), memory engines, systemd integration (`setup_autostart.sh`), and desktop wrappers (`anion_desktop.py`).
  - `system/assistant/`: Integrated ARIA intelligence, ReAct loop, feature activation, and suggestion engines.
  - `system/anion_term/`: Deep terminal integrations (history, rule-based recovery, risk preview).
  - `system/testing/`: Advanced testing infrastructure (chaos tests, DAST scanners).
- **`aria/`**: Standalone ARIA architecture (reference code, skills) serving as the voice/ambient baseline.
- **`ui/anion-shell/`**: The modern React + Electron frontend. Replaced earlier Qt/QML prototypes. Contains desktop panels and the Three.js-powered "Brain".
- **`tests/`**: The massive `pytest` suite ensuring regressions are caught instantly (>742 tests).
- **`test_reports/`**: Logs from CI tasks, security audits (Bandit, pip-audit), DAST scans, and 24-hour soak tests.
- **`scripts/`**: Bash wrappers to simplify operations (`scripts/anion` for systemctl control, `scripts/anion-desktop` for UI launch).

## 4. Architecture Overview

Anion operates on a client-server architecture running entirely on `localhost`:

- **Systemd Daemon Layer (`scripts/anion`, `setup_autostart.sh`)**: The orchestrator. Anion relies on user-level systemd targets (`anion.target`) to manage `aniond.service`, `anion-agentd.service`, `anion-fuse.service`, etc.
- **Core Daemon & Bridge (`anion_http_bridge.py`)**: The central nervous system. It exposes a unified HTTP/SSE API (on `127.0.0.1:9120`) that powers the Electron UI and terminal CLI.
- **Context & Memory Engine (`anion_memory_engine.py`, `anion_semantic.py`)**: Backed by SQLite (in WAL mode). It continuously captures filesystem events (`anion_fs.py`, FUSE) and system observability.
- **Desktop State Manager (`anion_desktop.py`)**: A wrapper around `swaymsg`, `i3-msg`, `wmctrl`, and `xdotool` to fetch live window focus, geometry, and workspaces, securely exposing this to the LLM.
- **Agentic Action System (`assistant/aria_agentic.py`)**: A bounded ReAct loop powered by Ollama. It decides whether to route requests to cloud or local models based on privacy gates, and can execute tools from a strict `TOOL_ALLOWLIST`.
- **System Orchestration (`anion_message_bus.py`, `anion_recovery.py`)**: An in-process pub/sub event bus replacing manual SQLite polling, coupled with a Recovery Engine that periodically captures state checkpoints for crash resilience.
- **Cross-Device Sync (`anion_cross_device_pair.py`, `anion_cross_device_crypto.py`, `anion_cross_device_dataplane.py`)**: A custom UDP discovery and encrypted peer-to-peer payload system (using NaCl Curve25519) enabling encrypted state transfer across devices.
- **Feature Activation Engine (`assistant/activation.py`)**: Orchestrates when UI features surface, refining policies based on user feedback loops.
- **UI Layer (`ui/anion-shell`)**: Built on Electron and Vite (React). Visualizes the system via dynamic components.

## 5. Subsystem Deep Dives

### Cross-Device Pipeline
Anion features a custom LAN discovery and pairing system. It broadcasts `HELLO` packets via UDP on port 5354. Once peers agree to pair via a 6-digit PIN, a NaCl E2E encrypted channel is established. Timeline events and state diffs are pushed directly to the UI via Server-Sent Events (SSE).

### Terminal Sandbox & Intelligence (`anion_term`)
An upgrade to the traditional CLI, `anion_terminal1.py` acts as a wrapper that incorporates:
- **`history.py`**: SQLite-backed search and command history that survives restarts.
- **`recovery.py`**: A hybrid rule-based / LLM recovery engine. If a user hits `ModuleNotFoundError`, it instantly generates a `pip install` fix without querying the LLM. 
- **`preview.py`**: A deterministic risk-assessment tool. It scans terminal commands for destructive actions (`rm -rf`) and pauses execution to demand user confirmation.

### Feature Activation Engine
Instead of randomly showing suggestions, Anion uses context to trigger specific states: `debug_flow`, `resume`, `stuck`. A validation engine measures user acceptance ("Did the user click the nudge?"). A policy refinement engine (`assistant/policy_refinement.py`) then adjusts thresholds dynamically.

## 6. ARIA Deep Dive

**What is ARIA?**
ARIA (Anion's voice assistant) is an agentic system capable of modifying the local environment, scheduling events, and reasoning over files. 

**How ARIA handles intent and actions:**
Input is routed to `assistant/aria_agentic.py` which runs a bounded ReAct loop. Before any LLM call, a `PrivacyRedactor` checks if the prompt is safe for cloud processing. If not, it falls back to a local Ollama model.
Tool calls pass through `assistant/aria_tools.py` and `anion_guardrail`. The dispatcher validates against a hardcoded `TOOL_ALLOWLIST` (22 tools like `set_timer`, `open_app`, `read_file`). High-risk actions automatically halt the loop, returning an `approval_required=True` state to the UI. There is also a hard budget for LLM steps (max 3), tool calls (max 6), and a wall-clock timeout.

**Lean Mode:**
To maintain performance on smaller local models (e.g., Llama 3.2 3B), ARIA uses a `LOCAL_LEAN_TOOLS` subset, skipping heavy tool prefilling to prevent CPU over-exertion.

**Agentic Status:**
Based on repository evidence, ARIA is **agentic**, but within a "sandbox-lite" framework. It can autonomously chain thoughts and tool outputs, but cannot run raw shell commands without explicit approval.

## 7. Feature Inventory

### UI / UX
- **Live Neural Brain**: Holographic pulse visualization matching system load. (Complete - `orb_ambient.html`)
- **Pinned Files Context**: Attach local files to the LLM context. (Complete)
- **Ambient Presence Bar**: Lightweight top-bar showing system state. (Complete)
- **Conflict Modal**: 3-way merge UI for cross-device collisions. (Complete)
- **ARIA Widget Dashboard**: Serves as the primary default landing page featuring an interactive Widget Grid including a cross-session Media Player. (Complete)
- **Dynamic Continuity Context**: Real-time integration of unfinished work and dynamic triage suggestions directly into the Continuations interface. (Complete)

### Assistant & ARIA
- **Agentic Tool Calling**: 22 strictly defined tools with capability gating. (Complete)
- **Unified Semantic Ranking**: D-Bus search responses are deterministically re-ranked using a 7-factor engine (semantic sim, keywords, recency, workspace fit). (Complete - `semantic_ranker.py`)
- **Token Streaming**: Real-time text chunking over SSE. (Complete)
- **Dynamic Suggestions v2**: Context-aware UI nudges. (Complete)

### Terminal & System
- **Risk-Aware Previews**: Pauses destructive commands. (Complete)
- **Auto-Fix Recovery**: Instantly diagnoses CLI errors. (Complete)
- **Desktop Window Management**: Live Sway/i3/X11 monitoring. (Complete - `anion_desktop.py`)
- **Plugin Sandbox-Lite**: `RLIMIT` (Memory/CPU/FD) constraints. (Complete)

## 8. Development Timeline

1. **Early Foundation**: Setup of `anion_http_bridge.py`, systemd daemon architecture.
2. **Phase A-H**: Core intelligence added, `anion_terminal1.py` created.
3. **Phase 14 (The QML Era)**: Massive UX overhaul utilizing Qt/QML design tokens.
4. **The Electron Pivot**: The team moved from Qt/QML to Web technologies (React/Electron) for `anion-shell`, porting over strict design tokens.
5. **Weeks 1-3.5**: Deep terminal integration (history persistence, risk preview).
6. **Cross-Device Track**: Implemented LAN discovery, UDP/NaCl cryptography.
7. **Phase LIVE-UI**: UI bound 100% to real-time backend states.
8. **Phase R**: Feature Activation Engine introduced to suppress unhelpful summaries/nudges.
9. **UI Hardening**: Transitioned the app landing page to the ARIA dashboard, implemented Media widget integrations, dynamic continuity context, fixed ANSI log corruption, and handled absent Vision configurations gracefully.
10. **System Wiring & DB Integrity**: Rebuilt FTS5 inverted indexes using SQLite triggers, prevented locking contention by enabling WAL mode globally, and wired all dormant daemons (Pub/Sub message bus, recovery engine, canonical paths, semantic ranker, and NaCl encrypted dataplane).
11. **Final Hardening**: Soak tests, DAST, `anion test gate` packaging checks.

## 9. Detours and Final Decisions

- **Detour 1: Qt/QML to Electron**
  - *Evidence*: `system/phase14_summary.md` vs `ui/anion-shell/package.json`.
  - *Why*: Electron/Vite was adopted for faster UI iteration and easier WebGL integration.
- **Detour 2: Tauri to Electron**
  - *Evidence*: `ui/anion-shell/README.md` (Tauri template) vs `electron-builder` usage.
  - *Why*: Electron better supports the heavy Node IPC dependencies needed for deep desktop integration.
- **Detour 3: Hash Security False Positives**
  - *Evidence*: `test_reports/security/security_report.md` notes 6 HIGH Bandit warnings resolved by marking MD5 hashes with `usedforsecurity=False` (as they were strictly used for fast caching).

## 10. Testing and Quality Assurance

Anion uses the comprehensive `anion test` harness:
- **Pytest Suite**: >742 passing tests covering backend state and API routes.
- **Test Scopes**: Managed via `scripts/anion test [quick|full|e2e|chaos|soak|gate]`.
- **Security Scans**: 
  - SAST (Bandit): Flagged 9 HIGH issues (`os.system` / `subprocess(shell=True)`) primarily in `anion_desktop.py` and `anion_terminal1.py` needing careful input sanitization.
  - SCA (pip-audit): Found 65 CVEs in 17 packages, mostly dev-dependencies.
  - Secret Scanning: 0 findings in 24k files.
  - DAST: Clean sweep with 15 active network probes.
- **Soak Testing**: 24-hour memory leak and performance stability tests.

## 11. Build, Run, and Install Guide

**System Prerequisites:** Linux (X11, Sway, or i3), Python 3.11+, Node.js 18+, running Ollama service.

**Install/Enable Systemd Services:**
```bash
cd /home/aniondev/anion
./scripts/anion install-services
```

**Start the Backend Daemons:**
```bash
./scripts/anion up
```

**Start the Electron UI (Development):**
```bash
cd /home/aniondev/anion/ui/anion-shell
npm install
../../scripts/anion-desktop
```

**Run Tests / Packaging Gate:**
```bash
./scripts/anion test gate
```

## 12. Packaging and Distribution

Anion is currently configured for Linux distribution via **Electron-Builder**.
Building the AppImage:
```bash
cd /home/aniondev/anion/ui/anion-shell
npm run electron:build
```
This drops the compiled binary into `release/` (e.g., `linux-arm64-unpacked`). Docker is not recommended given the system's reliance on `systemctl --user`, FUSE mounts, and X11/Wayland `xdotool` hooks.

## 13. File-by-File Reference (Highlights)

- `scripts/anion`: Command-line manager for Anion daemon/test/doctor operations.
- `system/anion_desktop.py`: The critical WM abstraction layer bridging Anion to X11/Sway/i3.
- `system/anion_http_bridge.py`: Core REST/SSE server exposing backend data.
- `system/assistant/aria_agentic.py`: The ReAct loop controlling ARIA's intelligence.
- `system/assistant/aria_tools.py`: The 22 strict tool schemas available to ARIA.
- `system/anion_cross_device_crypto.py`: NaCl Curve25519 E2E encryption for LAN syncing.

## 14. Final Product State

Anion v1 is technically feature-complete for a Linux-only release-candidate, but should complete security and packaging cleanup before public distribution. The system relies on live data and is protected by multi-layered guardrails (`anion_guardrail`). Its robust systemd architecture (`anion.target`) keeps background agents, FUSE mounts, and REST endpoints running reliably.

## 15. Risks and Limitations

- **Dependency Vulnerabilities**: 65 known CVEs exist in `.venv` dependencies.
- **Subprocess Vulnerabilities**: 9 `os.system` / `subprocess(shell=True)` calls exist. The `anion_desktop.py` abstraction is generally safe due to hardcoded tool commands, but any parameter injection could be fatal.
- **Linux Exclusivity**: Code relies entirely on Linux system binaries (systemctl, swaymsg, wmctrl). Windows/Mac builds via Electron will simply have an offline backend unless ported.
- **Voice Native Integration**: Deferred in favor of browser speech recognition.

## 16. Maintainer Notes

*   **Understanding the Architecture:** Future contributors should start with `scripts/anion` and `system/anion_http_bridge.py`. The UI (`ui/anion-shell`) is strictly a display layer; no heavy logic or state should live there. Everything is pushed from the Python daemon via SSE on port 9120.
*   **Most Critical Files:** `system/anion_http_bridge.py` (API), `system/assistant/aria_agentic.py` (Intelligence), and `system/anion_desktop.py` (OS interaction).
*   **Risky Modifications:** 
    *   `system/assistant/aria_tools.py`: Adding unconstrained tools here risks LLM hallucination-driven damage. Always use `validation_args`.
    *   `system/anion_desktop.py` and `anion_terminal1.py`: Modifying subprocess shell calls here could introduce Remote Code Execution (RCE) flaws. Avoid `shell=True` at all costs.
*   **Required Testing:** Any backend change *must* be followed by `./scripts/anion test gate` (which includes `full` and `e2e` pipelines).
*   **Adding New ARIA Actions:** 
    1. Define the JSON schema in `TOOL_SCHEMAS` within `aria_tools.py`.
    2. Add the tool to `TOOL_ALLOWLIST`.
    3. Specify the risk level in `RISK_TIERS`.
    4. Implement the logic in `dispatch()` ensuring strict type validation via `validate_args`.
*   **Adding New UI Features:** Build the React component in `ui/anion-shell/src/components/`, but ensure the state is populated from the `/api/ui/snapshot` endpoint rather than independent fetching.
*   **Release Preparation:** Run the `anion test gate`, bump the `.venv` packages using `pip-audit`, resolve any new `bandit` findings, and run `npm run electron:build` to generate the AppImage.


# 17. Public Positioning Summary

Anion is a Linux-native, privacy-first AI desktop operating layer that bridges the gap between local filesystems, command-line tools, and LLM intelligence. Unlike simple chat wrappers, Anion runs through implemented background daemons with systemd orchestration, actively monitoring desktop context, terminal histories, and file changes.

It is designed for Linux power users, developers, and knowledge workers who need AI assistance that respects their data sovereignty and workflow context. The Linux-first approach enables deep OS hooks—like FUSE mounts and Sway/i3 IPC—that wouldn't be possible in a generic cross-platform electron app. By leveraging local-first LLMs (via Ollama) and an agentic loop (ARIA) constrained by a strict tool allowlist, Anion provides trustworthy automation. Terminal intelligence, driven by real-time recovery and risk previews, transforms the CLI experience. Anion v1 is currently positioned as a release-candidate rather than a generic consumer app, given its reliance on local LLM infrastructure and system-level integrations.

# 18. What Makes Anion Different

*   **Linux-native system integration**: Deeply hooks into the OS via user-level systemd targets and window managers.
    ```md
    Evidence:
    - `system/anion_desktop.py`
    - `scripts/anion`
    ```
*   **Local-first architecture**: Emphasizes on-device processing via Ollama to ensure data privacy, with fallback mechanisms clearly defined.
    ```md
    Evidence:
    - `system/assistant/aria_agentic.py`
    ```
*   **Real-time backend state streamed via SSE**: A single source of truth for the UI, streamed dynamically without polling.
    ```md
    Evidence:
    - `system/anion_http_bridge.py`
    - `ui/anion-shell/src/hooks/useBrainState.ts`
    ```
*   **ARIA’s bounded agentic loop**: A ReAct-based voice and text assistant that operates with strict budgets, privacy gates, and approval requirements.
    ```md
    Evidence:
    - `system/assistant/aria_agentic.py`
    ```
*   **Tool allowlist and guardrail flow**: Pre-defined 22 tool schemas; no raw bash execution is permitted without an explicit UI prompt.
    ```md
    Evidence:
    - `system/assistant/aria_tools.py`
    ```
*   **Desktop/window awareness**: Dynamically captures active workspaces and window geometry via `wmctrl`, `xdotool`, `swaymsg`, and `i3-msg`.
    ```md
    Evidence:
    - `system/anion_desktop.py`
    ```
*   **Terminal recovery and risk preview**: Traps CLI errors for immediate auto-fix suggestions and pauses destructive commands (e.g., `rm -rf`) for user confirmation.
    ```md
    Evidence:
    - `system/anion_term/recovery.py`
    - `system/anion_term/preview.py`
    ```
*   **Context and memory engine**: Utilizes an SQLite WAL database to index semantic history and FUSE interactions continuously.
    ```md
    Evidence:
    - `system/anion_memory_engine.py`
    - `system/anion_semantic.py`
    ```
*   **Cross-device encrypted sync**: Uses UDP discovery and NaCl Curve25519 E2E encryption for secure peer-to-peer syncing across local networks.
    ```md
    Evidence:
    - `system/anion_cross_device_crypto.py`
    ```
*   **Passive frontend / active backend separation**: The React UI contains minimal business logic, relying entirely on the `9120` backend for state.
    ```md
    Evidence:
    - `system/anion_http_bridge.py`
    ```
*   **Release/test discipline**: An extensive testing harness, covering chaos, soak, and DAST scenarios.
    ```md
    Evidence:
    - `anion_test.py`
    - `tests/`
    ```

# 19. Final v1 Verdict

Final Verdict:
Anion v1 should be treated as a Linux-only release candidate. It is technically feature-complete for its intended Linux desktop scope, but should not be considered production-ready until dependency CVEs, subprocess risks, packaging cleanup, and public documentation gaps are resolved.

**Strengths:**
The system has broad test coverage, integrates with Linux desktop services, and is driven by live backend data. The Linux-only approach is its greatest strength, as it permits low-level integrations (systemd, FUSE, X11/Wayland IPC) that generic cross-platform apps lack. The Electron AppImage route is correct for the UI, as it bundles the chromium web engine needed for Three.js (the Brain) while interacting cleanly with the Python backend. Docker is inherently inappropriate for this project, given the requirement for direct systemd management and DBUS/Window manager visibility.

**Limitations and Risks:**
A public release is blocked by known security debts. The backend `.venv` suffers from 65 known CVEs across dependencies like `cryptography` and `jinja2`. Furthermore, 9 HIGH Bandit SAST findings related to `os.system` and `subprocess(shell=True)` (especially in `anion_desktop.py` and `anion_terminal1.py`) pose a risk of parameter injection if untrusted inputs reach them. 

# 20. Public Repository Readiness

Anion is **not ready** to become a public GitHub repository without cleanup.

## Ready for public repo
* Strong architecture
* Clear Linux identity
* Working systemd/service control
* Comprehensive test harness
* Real features beyond mocks
* Good final documentation

## Not ready until fixed
* CVEs from pip-audit
* Bandit high findings
* Any subprocess injection risks
* Missing screenshots/demo GIFs
* Missing public README
* Missing license
* Missing contribution guide
* Missing issue templates
* Missing security policy
* Missing architecture diagrams

## Recommended public repo structure

```text
README.md
LICENSE
SECURITY.md
CONTRIBUTING.md
docs/
  ARCHITECTURE.md
  INSTALL_LINUX.md
  RELEASE_CHECKLIST.md
  ARIA.md
  TESTING.md
  anion_v1_final_documentation.md
scripts/
system/
ui/
tests/
test_reports/
```

## Recommendation
Anion should remain in a **private beta** while the CVEs and subprocess warnings are triaged. Once resolved, the repository can be made public following the structure above.

# 21. README Extraction

```md
# Anion

Anion is a privacy-first, local AI operating layer for the Linux desktop.

## What is Anion?
Anion bridges the gap between your local filesystem, terminal, and AI assistant. Running locally via Ollama, it actively observes your desktop context—from active windows to terminal errors—to provide context-aware AI assistance.

## Key Features
- **Local-First AI**: Runs models locally via Ollama.
- **ARIA Agentic Assistant**: A ReAct-based assistant bounded by strict tool allowlists.
- **Terminal Intelligence**: Auto-recovery for CLI errors and risk-preview for destructive commands.
- **Cross-Device Sync**: E2E encrypted local network pairing.

## Current Status
Release Candidate (Linux-only).

## Requirements
- Linux (X11, Sway, or i3)
- Python 3.11+
- Node.js 18+
- Ollama service

## Install
\`\`\`bash
./scripts/anion install-services
\`\`\`

## Run
\`\`\`bash
./scripts/anion up
cd ui/anion-shell && npm run electron:dev
\`\`\`

## Test
\`\`\`bash
./scripts/anion test full
\`\`\`

## Build AppImage
\`\`\`bash
cd ui/anion-shell
npm run electron:build
\`\`\`

## Architecture
Anion utilizes a Python backend daemon integrated with systemd, a SQLite WAL memory engine, and an Electron/React frontend. All communication flows via a local REST/SSE HTTP bridge on port 9120.

## Security Notes
Anion executes locally and connects to local Ollama models by default. Terminal risk previews intercept commands like \`rm -rf\`. 

## Documentation
See the \`docs/\` directory.

## License
[To be added]
```

# 22. Release Checklist

## Security
- [ ] Resolve pip-audit CVEs (e.g. `cryptography`, `jinja2`).
- [ ] Review Bandit findings (the 9 HIGH findings for `subprocess` / `os.system`).
- [ ] Remove or justify `shell=True` in subprocess calls.
- [ ] Validate ARIA tools capability gates.
- [ ] Ensure no secrets are committed.
- [ ] Check file permissions.
- [ ] Validate local HTTP exposure (bind to `127.0.0.1` only).

## Packaging
- [ ] Confirm AppImage build.
- [ ] Test fresh install (`scripts/anion install-services`).
- [ ] Test uninstall (`scripts/anion uninstall-services`).
- [ ] Validate systemd user services.
- [ ] Validate daemon restart.
- [ ] Validate no hardcoded `/home/aniondev` paths.
- [ ] Validate FUSE behavior.
- [ ] Validate Ollama dependency handling.

## Testing
- [ ] Run `./scripts/anion test gate`.
- [ ] Run quick, full, e2e, chaos, soak as needed.
- [ ] Capture reports.
- [ ] Confirm DAST clean.
- [ ] Confirm UI integration.
- [ ] Confirm terminal recovery.
- [ ] Confirm ARIA actions.

## Documentation
- [ ] Public README.
- [ ] Install guide.
- [ ] Architecture guide.
- [ ] ARIA guide.
- [ ] Testing guide.
- [ ] Release notes.
- [ ] Screenshots or demo video.
- [ ] Known limitations.

## Product
- [ ] Confirm final feature list.
- [ ] Confirm public messaging.
- [ ] Confirm version number.
- [ ] Confirm license.
- [ ] Confirm repo visibility.

# 23. v2 Roadmap

## Safety and Reliability
*   **Hardened Plugin Sandbox** (P0)
    *   *Why*: Current RLIMIT constraints are "lite". Real third-party execution requires namespaces.
    *   *Evidence*: Mentioned in `anion_terminal1.py` as a sandbox-lite framework.

## ARIA Improvements
*   **Native STT Engine** (P1)
    *   *Why*: Browser-based speech relies on Chromium APIs. Native integration via `faster-whisper` allows headless voice operation.
    *   *Evidence*: Deferred from v1 due to ML dependency weight.

## UI and UX
*   **Cross-Device Conflict UI Polish** (P2)
    *   *Why*: Enhance the 3-way merge capabilities for deep file conflicts.
    *   *Evidence*: `ui/anion-shell/src/components/CrossDeviceConflictModal.tsx` exists but can handle complex state trees better.

## Packaging and Distribution
*   **Flatpak Support** (P1)
    *   *Why*: Better native integration on modern Linux distributions than AppImage.
    *   *Evidence*: Current reliance on Electron-builder AppImage (`package.json`).

## Context and Memory
*   **Semantic Graph Expansion** (P2)
    *   *Why*: Improve complex entity linking beyond basic vector search.
    *   *Evidence*: `system/anion_semantic.py` is robust but graph-based inferences offer stronger context continuity.

## Cross-Device Sync
*   **Full State File Transfer** (P1)
    *   *Why*: Current sync is state and metadata heavy. Transporting actual heavy files natively via the NaCl channel is missing.
    *   *Evidence*: Transport deferred in v1 roadmap decisions.

## Developer Platform
*   **External Skill SDK** (P2)
    *   *Why*: Allow community developers to add to `TOOL_ALLOWLIST` securely.
    *   *Evidence*: `system/assistant/aria_tools.py` uses a hardcoded list.

## Performance
*   **Rust IPC Rewrites** (P2)
    *   *Why*: Heavy OS IPC in Python (swaymsg, FUSE) can suffer under high load.
    *   *Evidence*: `anion_desktop.py` relies on subprocess calls.

# 24. Final Appendix

*   **Setup:**
```bash
./scripts/anion install-services
```
*   **Start/stop:**
```bash
./scripts/anion up
./scripts/anion down
```
*   **Test commands:**
```bash
./scripts/anion test full
./scripts/anion test gate
```
*   **Security scan commands:**
```bash
bandit -r system/ aria/backend core/ -x "*/.venv/*"
pip-audit
```
*   **UI dev commands:**
```bash
cd ui/anion-shell && npm run electron:dev
```
*   **AppImage build commands:**
```bash
cd ui/anion-shell && npm run electron:build
```
*   **Log inspection commands:**
```bash
./scripts/anion logs --follow
```
*   **Systemd commands:**
```bash
systemctl --user status anion.target
./scripts/anion status
```
*   **Troubleshooting commands:**
```bash
./scripts/anion doctor
```


# 25. Final Freeze Summary

## Documentation Status
The Anion v1 documentation is fully assembled, verified against the repository, and stripped of promotional language. It correctly positions the system as a Linux-only release-candidate.

## Files Updated
- `docs/anion_v1_final_documentation.md`
- `anion_v1_final_documentation.md` (root copy)

## Claims Not Confirmed from Repository Evidence
All major architectural, agentic, and desktop integration claims were successfully confirmed with repository evidence (`scripts/anion`, `system/anion_desktop.py`, `package.json`, `system/assistant/aria_agentic.py`, `test_reports/security/security_report.md`). No major claims were intentionally left unsupported; future maintainers should still rerun the evidence pass when the codebase changes.

## Remaining TODOs Before Public Release
1. Remediate 65 pip-audit CVEs in `.venv`.
2. Remediate or justify the 9 `os.system`/`subprocess` Bandit HIGH findings.
3. Establish a `LICENSE`, `SECURITY.md`, and `CONTRIBUTING.md`.
4. Run a final packaging gate test via `scripts/anion test gate`.

## Recommended Next Command

```bash
./scripts/anion test gate
```
