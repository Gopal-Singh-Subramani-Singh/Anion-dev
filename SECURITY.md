# Security Policy

## Supported Versions

Currently, Anion is in a Release Candidate stage. We only provide security updates for the `main` branch.

| Version | Supported          |
| ------- | ------------------ |
| v1.0.x  | :white_check_mark: |
| < 1.0   | :x:                |

## Reporting a Vulnerability

If you discover a security vulnerability within Anion, please do not disclose it publicly. Instead, submit a report via a private GitHub issue or email the maintainers directly.

We will acknowledge receipt of your vulnerability report and strive to send you regular updates about our progress.

## Core Security Principles

Anion is built with several strict security boundaries to protect the user's local operating environment:

1. **Local-First Architecture:** Anion is designed to query local models via Ollama by default. 
2. **Network Isolation:** The Anion HTTP Bridge API only binds to `127.0.0.1` (`localhost`).
3. **Bounded Agentic Execution:** The ARIA assistant operates within a strict `TOOL_ALLOWLIST`. No raw terminal execution or uncontrolled subprocess execution is permitted without explicit user confirmation.
4. **Terminal Sandboxing:** Destructive commands are intercepted and paused for manual review before execution.
5. **Cross-Device E2E Encryption:** Local network peer-to-peer sync uses NaCl Curve25519 E2E encryption.

## Known Risks
- **Subprocess Handling:** Certain features relying on Linux window managers (like Sway/i3 IPC, `xdotool`) use OS-level binaries. We employ argument validation, but users should never grant the Anion agent access to untrusted external configuration files without caution.
