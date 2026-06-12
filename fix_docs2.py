import re
import os

filepath = "/home/aniondev/anion/docs/anion_v1_final_documentation.md"
with open(filepath, "r") as f:
    text = f.read()

replacements = [
    ("Anion is feature-complete for the current Linux-only scope, privacy-first, locally-operated AI assistant layer built specifically for the Linux desktop.",
     "Anion is a privacy-first, locally operated AI assistant layer built specifically for the Linux desktop. It is feature-complete for the current Linux-only v1 scope."),
    ("with an Python backend architecture", "with a Python backend architecture"),
    ("A upgrade to the traditional CLI", "An upgrade to the traditional CLI"),
    ("Anion runs as a implemented background daemon with systemd orchestration", "Anion runs through implemented background daemons with systemd orchestration"),
    ("The system is heavily tested, implemented with the OS, and fully driven by live data.", "The system has broad test coverage, integrates with Linux desktop services, and is driven by live backend data."),
    ("Mature test harness", "Comprehensive test harness"),
    ("to provide implemented, secure AI assistance.", "to provide context-aware AI assistance."),
    ("No claims were left unverified.", "No major claims were intentionally left unsupported; future maintainers should still rerun the evidence pass when the codebase changes.")
]

for old, new in replacements:
    text = text.replace(old, new)

def fix_bash_block(match):
    lines = match.group(1).split('\n')
    fixed_lines = [line.lstrip(' \t') for line in lines]
    return "```bash\n" + "\n".join(fixed_lines) + "```"

# Only fix bash blocks in section 24.
# Let's split by "# 24. Final Appendix"
parts = text.split("# 24. Final Appendix")
if len(parts) == 2:
    # also don't affect section 25.
    subparts = parts[1].split("# 25. Final Freeze Summary")
    app_text = subparts[0]
    app_text = re.sub(r'```bash\n(.*?)```', fix_bash_block, app_text, flags=re.DOTALL)
    subparts[0] = app_text
    parts[1] = "# 25. Final Freeze Summary".join(subparts)
    text = "# 24. Final Appendix".join(parts)

with open("/home/aniondev/anion/docs/anion_v1_final_documentation.md", "w") as f:
    f.write(text)

with open("/home/aniondev/anion/anion_v1_final_documentation.md", "w") as f:
    f.write(text)

print("Done micro-cleanup")
