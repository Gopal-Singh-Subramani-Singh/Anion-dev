# Contributing to Anion

Thank you for your interest in contributing to Anion!

Anion is a Linux-native, privacy-first AI desktop operating layer. Because it interfaces closely with your OS through systemd, window managers (Sway/i3/X11), and local filesystems, we have strict testing and architectural boundaries to prevent regressions and maintain security.

## How to Contribute

### 1. Set Up Your Environment
Ensure you are running Linux (with X11, Sway, or i3), Python 3.11+, and Node.js 18+.

1. Clone the repository and install services:
   ```bash
   ./scripts/anion install-services
   ```
2. Start the backend:
   ```bash
   ./scripts/anion up
   ```
3. Run the UI in dev mode:
   ```bash
   cd ui/anion-shell
   npm install
   npm run electron:dev
   ```

### 2. Architecture Constraints

- **The UI is Passive:** The React application in `ui/anion-shell` should hold as little business logic as possible. It is a visualizer. Almost all states should be pulled from the Python backend via the SSE API on port `9120`.
- **The Backend is the Brain:** Features related to OS context, file reading, memory, or AI routing MUST go into the Python `system/` daemon.
- **Strict ARIA Tools:** To add a new skill to the AI assistant, you MUST define its schema in `system/assistant/aria_tools.py`, add it to the `TOOL_ALLOWLIST`, and provide rigid argument validation. Do not add raw shell execution capabilities.

### 3. Testing Requirements
Before submitting any pull request, you **must** run the testing gate. Anion relies on a heavy `pytest` suite to catch system-level breakages.

```bash
./scripts/anion test gate
```

Your PR must pass the gate, which includes static analysis (Bandit SAST), linting, and regression tests.

### 4. Code Style & Submitting Changes
- Create a feature branch from `main`.
- Write descriptive commit messages.
- If you modify security boundaries (e.g., adding `subprocess` calls), clearly state the input validation methods used to prevent command injection.

We look forward to reviewing your contributions!
