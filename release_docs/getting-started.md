# Getting Started with Anion

Welcome to the Anion Operating Environment. This guide covers deep prerequisites, installation options, configuration, and verification for your production release.

## System Prerequisites

Anion requires a modern Linux environment. Below are the hard requirements:
- **Architecture**: `amd64` (x86_64) or `arm64` (aarch64).
- **OS**: Linux Only. Support for X11, Sway, and i3 window managers.
- **Hardware**: 
  - Minimum: 4 CPU Cores, 8GB RAM.
  - Recommended: 16GB+ RAM, GPU for running local language models.
- **Software Dependencies**:
  - `python3.11` or higher.
  - Node.js 18+ and npm.
  - Ollama (installed and running locally).
  - `libfuse3-dev` (for the semantic filesystem).
  - Window management tools: `wmctrl` and `xdotool` (for X11), or `swaymsg`/`i3-msg` (for Wayland/i3).
  - `libfuse3-dev` (for the semantic filesystem).
  - WebGL-capable graphics drivers (for the UI Orb).

## Private Beta Access

Anion is currently in **Private Beta**. To gain access to the installation binaries, you must apply via our [Google Form Application](#). Approved users will receive a secure download link via email.

## Installation via Package Manager

Once you have received your approved download link:

```bash
# 1. Download the private beta release from your secure email link
curl -LO <YOUR_SECURE_DOWNLOAD_LINK>/anion_1.0.0-beta_amd64.deb

# 2. Install the package
sudo dpkg -i anion_1.0.0-beta_amd64.deb
sudo apt-get install -f # to resolve any missing dependencies

# 3. Initialize the environment
anion-setup --interactive
```

The `anion-setup` wizard will prompt you to configure your API keys (or select Local Mode), initialize the vector database at `~/.data/anion/`, and register the user-level systemd daemons.

## Building from Source

If you are a developer, you can run Anion directly from the repository.

```bash
git clone https://github.com/Anion-dev/anion.git
cd anion

# Setup Python Backend
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# Setup Frontend UI
cd ui/anion-shell
npm install
npm run build
```

## Verifying the Installation

Anion relies on several background daemons. You can verify their health using `systemctl`:

```bash
systemctl --user status anion-core.service
systemctl --user status anion-aria.service
systemctl --user status anion-fuse.service
```

Alternatively, run the built-in diagnostic tool:
```bash
anion doctor
```
This will check database integrity, FUSE mounts, microphone access, and LLM reachability.
