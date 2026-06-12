import re
import os

source_path = "/home/aniondev/.gemini/antigravity/brain/0b3c591c-0604-4890-80cc-65b2c7b611ff/anion_v1_final_documentation.md"

with open(source_path, "r") as f:
    content = f.read()

# Consistency Cleanup: Replace overhyped language
content = content.replace("Anion v1 is a massive success. The system is no longer a mock; it relies on 100% live data. The backend is heavily protected by multi-layered guardrails (`anion_guardrail`), and its robust systemd architecture (`anion.target`) keeps background agents, FUSE mounts, and REST endpoints reliable. It is ready for RC deployment after addressing dependency CVEs.", 
"Anion v1 is technically feature-complete for a Linux-only release-candidate, but should complete security and packaging cleanup before public distribution. The system relies on live data and is protected by multi-layered guardrails (`anion_guardrail`). Its robust systemd architecture (`anion.target`) keeps background agents, FUSE mounts, and REST endpoints running reliably.")

# Append new sections
new_sections = """

# 17. Public Positioning Summary

Anion is a Linux-native, privacy-first AI desktop operating layer that bridges the gap between local filesystems, command-line tools, and LLM intelligence. Unlike simple chat wrappers, Anion runs as a deeply integrated background daemon with systemd orchestration, actively monitoring desktop context, terminal histories, and file changes.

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
Anion v1 should be treated as a Linux-only release candidate. It is technically feature-complete and demonstrates a robust, production-ready architecture.

**Strengths:**
The system is heavily tested, deeply integrated with the OS, and fully driven by live data. The Linux-only approach is its greatest strength, as it permits low-level integrations (systemd, FUSE, X11/Wayland IPC) that generic cross-platform apps lack. The Electron AppImage route is correct for the UI, as it bundles the chromium web engine needed for Three.js (the Brain) while interacting cleanly with the Python backend. Docker is inherently inappropriate for this project, given the requirement for direct systemd management and DBUS/Window manager visibility.

**Limitations and Risks:**
A public release is blocked by known security debts. The backend `.venv` suffers from 65 known CVEs across dependencies like `cryptography` and `jinja2`. Furthermore, 9 HIGH Bandit SAST findings related to `os.system` and `subprocess(shell=True)` (especially in `anion_desktop.py` and `anion_terminal1.py`) pose a risk of parameter injection if untrusted inputs reach them. 

# 20. Public Repository Readiness

Anion is **not ready** to become a public GitHub repository without cleanup.

## Ready for public repo
* Strong architecture
* Clear Linux identity
* Working systemd/service control
* Mature test harness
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
Anion bridges the gap between your local filesystem, terminal, and AI assistant. Running locally via Ollama, it actively observes your desktop context—from active windows to terminal errors—to provide deeply integrated, secure AI assistance.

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
Verify before publishing.
\`\`\`bash
./scripts/anion install-services
\`\`\`

## Run
Verify before publishing.
\`\`\`bash
./scripts/anion up
cd ui/anion-shell && npm run electron:dev
\`\`\`

## Test
Verify before publishing.
\`\`\`bash
./scripts/anion test full
\`\`\`

## Build AppImage
Verify before publishing.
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
    Verify before publishing.
    ./scripts/anion install-services
    ```
*   **Start/stop:**
    ```bash
    Verify before publishing.
    ./scripts/anion up
    ./scripts/anion down
    ```
*   **Test commands:**
    ```bash
    Verify before publishing.
    ./scripts/anion test full
    ./scripts/anion test gate
    ```
*   **Security scan commands:**
    ```bash
    Verify before publishing.
    bandit -r system/ aria/backend core/ -x "*/.venv/*"
    pip-audit
    ```
*   **UI dev commands:**
    ```bash
    Verify before publishing.
    cd ui/anion-shell && npm run electron:dev
    ```
*   **AppImage build commands:**
    ```bash
    Verify before publishing.
    cd ui/anion-shell && npm run electron:build
    ```
*   **Log inspection commands:**
    ```bash
    Verify before publishing.
    ./scripts/anion logs --follow
    ```
*   **Systemd commands:**
    ```bash
    Verify before publishing.
    systemctl --user status anion.target
    ./scripts/anion status
    ```
*   **Troubleshooting commands:**
    ```bash
    Verify before publishing.
    ./scripts/anion doctor
    ```
"""

content += new_sections

os.makedirs("/home/aniondev/anion/docs", exist_ok=True)
with open("/home/aniondev/anion/docs/anion_v1_final_documentation.md", "w") as f:
    f.write(content)

with open(source_path, "w") as f:
    f.write(content)

print("Done writing markdown files.")
