# Anion User Manual (Private Beta)

## 1. What is Anion?

Anion is a privacy-first, local AI operating layer built specifically for the Linux desktop. It acts as an intelligent assistant that lives alongside your operating system, actively understanding your workflow, current active windows, terminal commands, and local files. 

It is comprised of a robust backend that runs continuously, a modern UI frontend (the Anion Shell), and ARIA—an agentic voice and text assistant powered by local Ollama language models.

## 2. Who Anion is For

Anion is designed for:
* Linux desktop power users
* Developers & Terminal-heavy users
* People comfortable with running local AI models (like Ollama)
* Users who prioritize privacy-first, local AI operations

Anion is **not** yet ideal for:
* Non-Linux users (Windows and macOS are currently unsupported)
* Users who do not want to run continuous local background services
* Users with very low-spec hardware (running local language models requires adequate memory and compute resources)

## 3. Current Status

Anion v1 is currently in **Private Beta**. 
While it is technically feature-complete for its initial scoped vision, it is still undergoing security hardening before public distribution. Treat this as beta software.

## 4. System Requirements

* **Supported OS**: Linux Only
* **Desktop support**: X11, Sway, i3
* **Required Languages**: Python 3.11+, Node.js 18+
* **AI Provider**: Ollama must be installed and running locally
* **System Services**: `systemd` user services enabled
* **Required Linux Packages**: `wmctrl`, `xdotool` (for X11), or `swaymsg`, `i3-msg` (if using Sway/i3)

## 5. Before You Install

Before installing Anion, verify this checklist:
- [ ] You are running a supported Linux desktop system.
- [ ] You have Ollama installed and a daemon running.
- [ ] Necessary window management tools are installed.
- [ ] You have been approved for the Private Beta and have your installation link.

## 6. Installation & Setup

1. **Install the Package**: Use `dpkg` to install the `.deb` file provided in your welcome email.
2. **Install Background Services**: Run the provided setup wizard to configure your backend services:
```bash
anion-setup --interactive
```
3. **Launch**: Start the Anion Shell from your desktop application launcher. ARIA will guide you through the rest.
