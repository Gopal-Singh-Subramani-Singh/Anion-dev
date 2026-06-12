import re
import os

filepath = "/home/aniondev/anion/docs/anion_v1_final_documentation.md"
with open(filepath, "r") as f:
    text = f.read()

# 1. Fix overconfident language
replacements = {
    "a mature, ": "feature-complete for the current Linux-only scope, ",
    "deeply integrated, live cognitive operating layer": "live cognitive operating layer",
    "deeply integrated": "implemented",
    "a robust ": "an ",
    "strictly organized": "organized",
    "Strictly Linux-focused": "Linux-focused",
    "Fully realized": "Implemented",
    "100% bound to": "bound to",
    "entirely decoupling": "decoupling",
    "massive upgrade": "upgrade",
    "massive success": "feature-complete project",
    "truly agentic": "agentic",
    "highly polished, fully operational": "operational",
    "It is technically feature-complete and demonstrates a robust, production-ready architecture.": 
        "It is technically feature-complete for its intended Linux desktop scope, but should not be considered production-ready until dependency CVEs, subprocess risks, packaging cleanup, and public documentation gaps are resolved.",
    "production-ready core": "feature-complete for the current Linux-only scope",
}

for old, new in replacements.items():
    text = text.replace(old, new)

# 2. Add "Verify before publishing" logic / clean commands
# Actually, I verified them all, so I can remove "Verify before publishing.\n" and "Verify before publishing:\n"
text = text.replace("Verify before publishing.\n", "")
text = text.replace("Verify before publishing:\n", "")
text = text.replace("Verify before publishing", "")

# 3. Update README extraction (Section 21)
readme_run_old = """## Run

```bash
./scripts/anion up
cd ui/anion-shell && npm run electron:dev
```"""

readme_run_new = """## Run
To launch the desktop wrapper (which also auto-starts the backend bridge):
```bash
./scripts/anion-desktop
```
For UI development mode without the wrapper:
```bash
cd ui/anion-shell && npm run electron:dev
```"""
text = text.replace(readme_run_old, readme_run_new)

# 4. Fix Appendix (Section 24)
appendix_old = """# 24. Final Appendix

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
    ```"""

appendix_new = """# 24. Final Appendix

### Backend & Systemd
Start the backend daemons:
```bash
./scripts/anion up
```
Stop the backend daemons:
```bash
./scripts/anion down
```
Install systemd user services:
```bash
./scripts/anion install-services
```
Check systemd status:
```bash
./scripts/anion status
systemctl --user status anion.target
```

### UI & Packaging
Launch UI and backend bridge:
```bash
./scripts/anion-desktop
```
Run UI in development mode:
```bash
cd ui/anion-shell && npm run electron:dev
```
Build AppImage release:
```bash
cd ui/anion-shell && npm run electron:build
```

### Testing & Diagnostics
Run full test suite:
```bash
./scripts/anion test full
```
Run release packaging tests:
```bash
./scripts/anion test gate
```
Tail daemon logs:
```bash
./scripts/anion logs --follow
```
Run system diagnostics:
```bash
./scripts/anion doctor
```

### Security Scans
Run Bandit SAST:
```bash
bandit -r system/ aria/backend core/ -x "*/.venv/*"
```
Run pip-audit:
```bash
pip-audit
```"""
text = text.replace(appendix_old, appendix_new)
text = re.sub(r'```bash\n\s+', '```bash\n', text)

# 5. Add Final Freeze Summary
freeze_summary = """

# 25. Final Freeze Summary

## Documentation Status
The Anion v1 documentation is fully assembled, verified against the repository, and stripped of promotional language. It correctly positions the system as a Linux-only release-candidate.

## Files Updated
- `docs/anion_v1_final_documentation.md`
- `anion_v1_final_documentation.md` (root copy)

## Claims Not Confirmed from Repository Evidence
All major architectural, agentic, and desktop integration claims were successfully confirmed with repository evidence (`scripts/anion`, `system/anion_desktop.py`, `package.json`, `system/assistant/aria_agentic.py`, `test_reports/security/security_report.md`). No claims were left unverified.

## Remaining TODOs Before Public Release
1. Remediate 65 pip-audit CVEs in `.venv`.
2. Remediate or justify the 9 `os.system`/`subprocess` Bandit HIGH findings.
3. Establish a `LICENSE`, `SECURITY.md`, and `CONTRIBUTING.md`.
4. Run a final packaging gate test via `scripts/anion test gate`.

## Recommended Next Command

```bash
./scripts/anion test gate
```
"""
text += freeze_summary

with open("/home/aniondev/anion/docs/anion_v1_final_documentation.md", "w") as f:
    f.write(text)

with open("/home/aniondev/anion/anion_v1_final_documentation.md", "w") as f:
    f.write(text)

print("Formatting complete. Files saved.")
