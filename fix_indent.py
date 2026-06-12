import re

with open("/home/aniondev/anion/docs/anion_v1_final_documentation.md", "r") as f:
    text = f.read()

# I want to find section 24 and ensure NO indentation for ```bash, commands, and ```
# The structure was:
# *   **Setup:**
#     ```bash
# ./scripts/anion install-services
# ```

def fix_section24(match):
    lines = match.group(0).split('\n')
    fixed_lines = []
    in_block = False
    for line in lines:
        if line.lstrip().startswith('```bash'):
            in_block = True
            fixed_lines.append('```bash')
        elif in_block and line.lstrip().startswith('```'):
            in_block = False
            fixed_lines.append('```')
        elif in_block:
            fixed_lines.append(line.lstrip())
        else:
            fixed_lines.append(line)
    return '\n'.join(fixed_lines)

parts = text.split("# 24. Final Appendix")
if len(parts) == 2:
    subparts = parts[1].split("# 25. Final Freeze Summary")
    app_text = subparts[0]
    app_text = fix_section24(re.match(r'(.*)', app_text, flags=re.DOTALL))
    subparts[0] = app_text
    parts[1] = "# 25. Final Freeze Summary".join(subparts)
    text = "# 24. Final Appendix".join(parts)

with open("/home/aniondev/anion/docs/anion_v1_final_documentation.md", "w") as f:
    f.write(text)

with open("/home/aniondev/anion/anion_v1_final_documentation.md", "w") as f:
    f.write(text)

print("Indentation fixed.")
