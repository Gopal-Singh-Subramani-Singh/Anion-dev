# Anion User Manual

## 1. What is Anion?

Anion is a privacy-first, local AI operating layer built specifically for the Linux desktop. It acts as an intelligent assistant that lives alongside your operating system, actively understanding your workflow, current active windows, terminal commands, and local files. 

It is comprised of a Python backend that runs via `systemd` user services, an Electron and React frontend (the Anion Shell), a local HTTP/SSE bridge for real-time communication, and ARIA—an agentic voice and text assistant powered by local Ollama language models.

## 2. Who Anion is For

Anion is designed for:
* Linux desktop power users
* Developers
* Terminal-heavy users
* People comfortable with running local AI models (like Ollama)
* Users who prioritize privacy-first, local AI operations

Anion is **not** yet ideal for:
* Non-Linux users (Windows and macOS are currently unsupported)
* Users expecting a completely polished, consumer-ready installation and onboarding experience
* Users who do not want to run continuous local background services
* Users with very low-spec hardware (running local language models requires adequate memory and compute resources)

## 3. Current Status

Anion v1 is a **Linux-only release candidate / beta**. 
While it is technically feature-complete for its initial scoped vision, it is still undergoing security hardening and packaging cleanup before public distribution. Some features may require manual configuration, and you may encounter rough edges. Treat this as beta software.

## 4. System Requirements

* **Supported OS**: Linux
* **Desktop support**: X11, Sway, i3
* **Python version**: 3.11+
* **Node.js version**: 18+
* **AI Provider**: Ollama must be installed and running locally
* **System Services**: `systemd` user services enabled
* **File Integration**: FUSE (for file system awareness)
* **Required Linux Packages**: `wmctrl`, `xdotool` (for X11), or `swaymsg`, `i3-msg` (if using Sway/i3)
* **Disk/Memory Suggestions**: Minimum version not confirmed from repository evidence.

## 5. Before You Install

Before installing Anion, verify this checklist:
- [ ] You are running a supported Linux desktop system.
- [ ] You have Ollama installed and a daemon running.
- [ ] Python 3.11+ is installed and ready.
- [ ] Node.js 18+ and npm are installed.
- [ ] Necessary window management tools (`wmctrl`, `xdotool`, etc.) are installed.
- [ ] The Anion repository has been cloned locally.
- [ ] You understand that this is a beta/release candidate build.

## 6. Installation

Anion is split into two parts: the background daemons (Python) and the frontend desktop shell (Electron).

### Step 1: Install the Backend Daemons
To install the Anion systemd background services, run from the cloned repository:
```bash
./scripts/anion install-services --apply
```

### Step 2: Install the Desktop App
You do not need to build the UI from source. Use one of the pre-built packages from the `ui/anion-shell/release/` directory.

**Option A: Debian Installer (.deb) - Recommended for Ubuntu/Debian**
```bash
sudo apt install ./ui/anion-shell/release/anion_0.1.0_arm64.deb
# Replace arm64 with amd64 if you built the x64 version.
```
This installs the app globally. You can launch "Anion" directly from your application launcher.

**Option B: Portable AppImage**
```bash
chmod +x ./ui/anion-shell/release/Anion-0.1.0-arm64.AppImage
./ui/anion-shell/release/Anion-0.1.0-arm64.AppImage
# Replace arm64 with x64 based on your architecture.
```

## 7. First Launch

First, start the backend daemons:
```bash
# If running from source
./scripts/anion up

# If installed via .deb (to ensure all optional features like FUSE start)
/opt/Anion/anion_restart_all.sh
```

Then, launch the **Anion** Desktop UI from your application launcher (if you used the `.deb`) or by running the AppImage.

Once launched, you should see the main Anion desktop interface. If the "Brain" or UI visualizations appear, your shell is successfully connected to the backend.

## 8. Starting and Stopping Anion

Anion provides a dedicated CLI wrapper `scripts/anion` to easily manage its background daemon states.

**Start Anion**:
```bash
./scripts/anion up
```

**Stop Anion**:
```bash
./scripts/anion down
```

**Check Status**:
```bash
./scripts/anion status
```

**Restart Anion**:
```bash
./scripts/anion restart
```

**View Live Logs**:
```bash
./scripts/anion logs --follow
```

## 9. Uninstallation

To completely remove Anion from your system, follow these steps:

**1. Stop the background services:**
```bash
./scripts/anion down
```

**2. Uninstall the systemd services:**
```bash
./scripts/anion uninstall-services
```

**3. Remove the Desktop UI:**
If you installed the `.deb` package:
```bash
sudo apt remove anion
```
If you used the `.AppImage`, simply delete the AppImage file.

**4. Delete user data (Optional):**
To completely wipe all Anion chat history, memory databases, and configuration, remove the hidden `.anion` folder in your home directory:
```bash
rm -rf ~/.anion
```

**Run Diagnostics**:
```bash
./scripts/anion doctor
```

**Check systemd unit**:
```bash
systemctl --user status anion.target
```

## 10. Using the Anion Desktop UI

The Anion Desktop UI (`anion-shell`) is an Electron and React-based application that visualizes your system state.
It features a "Brain" or ambient presence bar that pulses and changes based on your system load. 
The UI is "passive"—it relies entirely on a real-time Server-Sent Events (SSE) data stream from the Python backend (port 9120) rather than polling data itself. 

If the UI ever shows as disconnected, it means the `anion.target` systemd daemon is not running in the background.

## 11. Using ARIA

ARIA is your built-in agentic assistant. You can ask ARIA to perform actions on your behalf through the UI. 

ARIA is constrained to a strict allowlist of predefined tools. It can:
* Set timers and reminders
* Open known applications (e.g., VS Code, browser, terminal)
* Read your pinned files to answer questions about them
* Perform web searches
* Keep track of facts, notes, and to-do items

ARIA uses an intelligent ReAct loop to string together these tools, but it is deeply sandboxed. It cannot run arbitrary bash commands or delete files. If ARIA needs to do something potentially sensitive, it will halt its execution loop and surface a request for your explicit approval in the UI.

## 12. Using Voice Features

Anion supports voice interaction for ARIA, utilizing browser-based speech recognition.
Native System Text-to-Speech (STT) integration has been deferred for v1, meaning voice capabilities rely on Chromium media streams via Electron.

> Verify before publishing: Exact microphone permission prompts and keyboard shortcuts to activate voice.

## 13. Using Terminal Intelligence

Anion ships with an intelligent terminal wrapper (`anion_terminal1.py`) that upgrades your standard CLI experience.

* **Command History**: Backed by a permanent SQLite history.
* **Risk Previews**: Deterministically scans incoming terminal commands for destructive actions (e.g., `rm -rf`). If detected, it safely pauses execution to demand your confirmation.
* **Auto-Fix Recovery**: If you hit an error like `ModuleNotFoundError`, the wrapper can instantly diagnose and suggest a `pip install` fix without forcing you to query the LLM manually.

## 14. Using Context and Memory

Anion possesses a deep "Context and Memory" engine. 
* **Context**: It constantly indexes your active window, system performance, and terminal operations in the background.
* **Memory**: Short-term interactions, filesystem events, and semantic histories are saved to a local SQLite database (in WAL mode).

This allows ARIA to understand when you say "summarize this window" or "remind me what I typed earlier". All data is stored locally on your device.

> Verify before publishing: Command line interface for manually clearing or dumping memory.

## 15. Using Cross-Device Sync

If you run Anion on multiple Linux machines on the same local network, they can securely sync state.
* Sync relies on custom UDP discovery broadcasts.
* Machines pair via a 6-digit PIN.
* Data is encrypted end-to-end via NaCl Curve25519 cryptography.

**How to Enable Cross-Device Sync:**
By default, cross-device transport is marked as "idle" (optional) in the Brain UI to save resources. To initialize it for the first time, simply run:
```bash
mkdir -p ~/.anion/sync
```
*Note: This directory does not actually store synced database files. It acts as a local "toggle switch" that tells the background daemon to turn the Wi-Fi discovery radio on. Data is sent directly peer-to-peer over the network.*

**Troubleshooting Network Discovery:**
If your Wi-Fi router blocks peer-to-peer UDP broadcasts (e.g., "AP Isolation", "Client Isolation", or "Guest Mode" is enabled), the machines will fail to discover each other. If you cannot disable AP isolation in your router settings, you must fall back to using Cloud Sync by signing into your Google Account from the top-right User Menu in the app.

Once machines are paired (either via Wi-Fi or Cloud Sync), the desktop UI will dynamically surface a "Resume Context" button whenever it detects active work from another device. If files or states collide across devices, the desktop UI will prompt you with a conflict resolution modal.

## 16. Using File and Workspace Features

* **Workspace Context**: Anion leverages `wmctrl`, `xdotool`, Sway, or i3 IPC to understand exactly what applications you have in focus.
* **Pinned Files**: You can pin files in the UI to manually inject them into the LLM's context.
* **FUSE**: Anion uses a FUSE filesystem layer (`anion-fuse.service`) to transparently track your file interactions and project a virtual "Semantic" directory structure.

**How to Mount the Semantic FUSE Filesystem:**
FUSE is entirely optional. If you just rely on the UI, you don't need it. However, if you want to browse your Semantic Threads natively through your file manager or terminal, you must mount the drive.
If you installed the `.deb`, running `/opt/Anion/anion_restart_all.sh` will do this automatically. 

To mount it manually:
```bash
mkdir -p ~/semantic
fusermount -u ~/semantic 2>/dev/null
nohup /opt/Anion/system/.venv/bin/python3 /opt/Anion/system/anion_fuse.py ~/semantic > /dev/null 2>&1 &
```
Once mounted, you can browse `~/semantic/search/`, `~/semantic/thread/`, and `~/semantic/time/` to see your AI-categorized workspace directly in your standard file manager!

## 17. Settings and Configuration

Most settings in Anion are managed automatically by the internal backend. The system connects over `127.0.0.1:9120` and uses Ollama by default for local AI execution.

> Verify before publishing: The exact path for user-facing configuration files (like `config.json` or `.env` files) if available.

## 18. Updating Anion

To safely update Anion to the latest version:

```bash
# 1. Stop background services
./scripts/anion down

# 2. Pull the latest code
git pull

# 3. Update NPM dependencies
cd ui/anion-shell
npm install
cd ../..

# 4. Re-install services (in case unit files changed)
./scripts/anion install-services

# 5. Run tests to ensure your local setup is healthy
./scripts/anion test gate

# 6. Restart Anion
./scripts/anion up
```

## 19. Running Tests as a User

Anion includes a robust test harness. It is highly recommended to run the "gate" test suite to ensure your system is healthy.

```bash
./scripts/anion test quick
./scripts/anion test gate
```

Available test scopes:
* `quick`: Fast smoke test (< 2 min).
* `full`: Full test suite checking API and UI health.
* `e2e`: Full suite plus simulated end-to-end interactions.
* `chaos`: Tests the system against degraded states.
* `soak`: Long-running stability test for memory leaks.
* `gate`: The ultimate packaging check—returns ready or blocked.

## 20. Troubleshooting

| Symptom | Likely Cause | Commands to Check / Fix |
| :--- | :--- | :--- |
| **UI does not open** | Missing dependencies. | `cd ui/anion-shell && npm install` |
| **Backend not running** | Services are down or failed. | Run `./scripts/anion status`. Start with `./scripts/anion up`. |
| **UI stuck "connecting"** | Port 9120 is unavailable. | Check `./scripts/anion logs --follow`. |
| **Ollama errors** | Ollama daemon not running. | Ensure `ollama` is installed and the system service is active. |
| **Missing desktop context** | Missing `wmctrl` / `xdotool`. | Install these packages via your distro's package manager. |
| **Brain UI says FUSE is idle** | Optional filesystem not mounted. | Run `/opt/Anion/anion_restart_all.sh` or manual FUSE mount command. |
| **ARIA not responding** | LLM timeout or daemon fail. | Run `./scripts/anion doctor` and check logs. |
| **Cross-Device Sync / Pomodoro failing** | Background synchronization daemon is stopped or unsynced. | Run `/opt/Anion/anion_restart_all.sh` to forcefully push/pull state. |
| **Media Player widget not showing** | Missing Linux `playerctl` dependency. | Install it via `sudo apt install playerctl`. |
| **No module named 'gi' (DBus Error)** | Missing system dependencies after raw `.deb` installation. | Run `sudo apt-get install -f` to fetch missing system libraries, then recreate the `.venv`. |
| **Semantic File Search missing recent files** | Filesystem watcher crashed or is ignoring the file extension. | Ensure your file isn't in a hidden directory. Run `anion restart` to reboot the watcher. |

## 21. Security and Privacy Notes

* **Local-First Design**: Anion is specifically built to use local models via Ollama. It does not send your terminal history or files to the cloud unless you explicitly configure a cloud model fallback.
* **Tool Allowlist**: ARIA uses a hardcoded list of 22 specific actions. It cannot arbitrarily execute bash scripts.
* **Approval Requirements**: ARIA will block and ask for permission before executing sensitive tools.
* **Terminal Safety**: The terminal intelligence feature pauses commands that match destructive patterns.
* **Warning**: While the architecture is designed defensively, the current release candidate has known subprocess warnings and dependency CVEs. Avoid feeding malicious inputs directly to the daemon.

## 22. Known Limitations

* **Linux Only**: No macOS or Windows support.
* **Manual Setup Needed**: No automated AppImage onboarding yet.
* **Dependency CVEs**: Still undergoing a cleanup of Python `.venv` dependencies.
* **Voice Native STT**: Voice input relies on Chromium web-speech rather than a dedicated local whisper daemon.
* **Docker**: Running Anion in Docker is heavily discouraged because Anion needs low-level access to user systemd processes and Window Manager protocols.

## 23. Frequently Asked Questions

**Is Anion available for Windows or macOS?**
No, Anion relies heavily on Linux-specific tools like systemd user services, FUSE, and X11/Wayland integrations.

**Does Anion require internet?**
No. Aside from resolving web queries (if you ask it to search), the entire AI architecture runs offline using Ollama.

**Does Anion send my files to the cloud?**
No. It operates locally by default to ensure privacy and data sovereignty.

**How does "Ollama Cloud" authentication work? Do I need to put API keys in Anion?**
No. Anion itself never asks for API keys or passwords for Ollama Cloud. When you select a cloud model in the Models tab, Anion simply sends the request to your local `ollama` daemon on your computer. Your local `ollama` installation handles all of the actual secure handshakes and authentication (e.g., via `ollama login` in your terminal) to the cloud compute nodes. This means Anion remains completely blind to your credentials, making it extremely secure.

**Do I need Ollama?**
Yes. Ollama is the underlying engine Anion uses for fast local inference.

**Can ARIA run shell commands?**
No. ARIA has a restricted toolset. It cannot open a shell to run arbitrary commands.

**Can ARIA delete files?**
No. The system refuses high-risk autonomous actions.

**Why does Anion need systemd?**
To reliably manage its background daemons, file watchers, and memory engines independently of the desktop UI.

**Why does Anion need `wmctrl` or `xdotool`?**
To capture your active window title and layout context for the AI.

**Can I run Anion in Docker?**
It is not recommended. Anion needs deep access to your active desktop session.

**How do I view logs?**
Run `./scripts/anion logs --follow` in your terminal.

**What should I run before reporting a bug?**
Run `./scripts/anion doctor` and `./scripts/anion test gate` to gather system health info.

**Is Anion production-ready?**
No, it is currently in a release candidate/beta phase. 

## 24. Getting Logs and Asking for Help

If you run into issues, you should first check the health of the system:
```bash
./scripts/anion doctor
```

Then check the live daemon logs:
```bash
./scripts/anion logs --follow
```

If you are reporting a bug on the issue tracker, please include the output of the `doctor` command and any output from `./scripts/anion test quick`.



## 25. Glossary

* **Anion**: The core local AI desktop operating layer.
* **ARIA**: The built-in agentic assistant identity.
* **Agentic**: Having the ability to chain thoughts and use tools to achieve a goal.
* **Local-first**: Prioritizing on-device data processing over cloud computation.
* **Ollama**: An open-source runner for local Large Language Models.
* **SSE**: Server-Sent Events, the protocol Anion uses to push real-time UI updates.
* **systemd user service**: A daemon running scoped to your user rather than system-wide root.
* **FUSE**: Filesystem in Userspace, used by Anion to monitor file operations.
* **ReAct loop**: Reason-and-Act. The cognitive loop ARIA uses to solve problems.
* **Tool allowlist**: The strictly defined list of capabilities the assistant is allowed to use.
* **Guardrail**: Code designed to intercept unsafe behavior before it executes.
* **Release candidate**: Beta software that is feature complete but awaiting final bug fixes.

---

## Verification Notes

This manual was created from repository evidence including:
- `docs/anion_v1_final_documentation.md`
- `scripts/anion`
- `scripts/anion-desktop`
- `system/`
- `system/assistant/`
- `system/anion_term/`
- `ui/anion-shell/package.json`
- `tests/`
- `test_reports/`

Commands or features marked “Verify before publishing” need one more repo check before public release.
