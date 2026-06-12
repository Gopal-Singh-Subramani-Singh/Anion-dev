import re

filepath = "/home/aniondev/anion/ui/anion-shell/public/orb_ambient.html"
with open(filepath, "r") as f:
    text = f.read()

# We need to completely rewrite the light-mode block to include deeper colors for ripples, glows, and core shadows.
new_light_css = """/* Light Mode Overrides */
html.light-mode .orb-core { box-shadow: 0 0 20px rgba(47, 111, 237, 0.4), inset 0 0 15px rgba(255,255,255,0.9); }
html.light-mode .orb-core:hover { box-shadow: 0 0 35px rgba(47, 111, 237, 0.7), inset 0 0 15px rgba(255,255,255,1); }
html.light-mode .glass-highlight {
  background: linear-gradient(135deg, rgba(255,255,255,0.9) 0%, rgba(255,255,255,0.4) 30%, transparent 50%, rgba(47,111,237,0.1) 100%);
  box-shadow: inset 0 2px 5px rgba(255,255,255,0.9), inset 0 -3px 6px rgba(47,111,237,0.2);
}

/* Deeper, more saturated colors for white backgrounds */

/* Idle */
html.light-mode .phase-idle .orb-bg-glow { background: conic-gradient(from 0deg, transparent 0%, rgba(47, 111, 237, 0.15) 20%, transparent 40%); }
html.light-mode .phase-idle .orb-ripple { border-color: rgba(47, 111, 237, 0.5); box-shadow: 0 0 10px rgba(47, 111, 237, 0.2); }
html.light-mode .phase-idle .orb-core { box-shadow: 0 0 20px rgba(47, 111, 237, 0.4), inset 0 0 15px rgba(255,255,255,0.9); }

/* Listening - Deep Azure/Cyan */
html.light-mode .phase-listening .orb-bg-glow { background: conic-gradient(from 0deg, transparent 0%, rgba(2, 132, 199, 0.3) 30%, transparent 50%); }
html.light-mode .phase-listening .orb-ripple { border-color: rgba(2, 132, 199, 0.7); box-shadow: 0 0 15px rgba(2, 132, 199, 0.4); }
html.light-mode .phase-listening .orb-core { box-shadow: 0 0 25px rgba(2, 132, 199, 0.6), inset 0 0 15px rgba(255,255,255,0.9); }

/* Thinking - Deep Blue */
html.light-mode .phase-thinking .orb-bg-glow { background: conic-gradient(from 0deg, transparent 0%, rgba(37, 99, 235, 0.4) 20%, transparent 40%, rgba(37, 99, 235, 0.2) 60%, transparent 80%); }
html.light-mode .phase-thinking .orb-ripple { border-color: rgba(37, 99, 235, 0.6); box-shadow: 0 0 12px rgba(37, 99, 235, 0.3); }
html.light-mode .phase-thinking .orb-core { box-shadow: 0 0 30px rgba(37, 99, 235, 0.7), inset 0 0 15px rgba(255,255,255,0.9); }

/* Speaking - Deep Teal */
html.light-mode .phase-speaking .orb-bg-glow { background: conic-gradient(from 0deg, transparent 0%, rgba(13, 148, 136, 0.25) 25%, transparent 50%); }
html.light-mode .phase-speaking .orb-ripple { border-color: rgba(13, 148, 136, 0.6); box-shadow: 0 0 15px rgba(13, 148, 136, 0.3); }
html.light-mode .phase-speaking .orb-core { box-shadow: 0 0 25px rgba(13, 148, 136, 0.5), inset 0 0 15px rgba(255,255,255,0.9); }

/* Success - Forest Green */
html.light-mode .phase-success .orb-bg-glow { background: conic-gradient(from 0deg, transparent 0%, rgba(5, 150, 105, 0.3) 20%, transparent 40%); }
html.light-mode .phase-success .orb-ripple { border-color: rgba(5, 150, 105, 0.6); }
html.light-mode .phase-success .orb-core { box-shadow: 0 0 25px rgba(5, 150, 105, 0.5), inset 0 0 15px rgba(255,255,255,0.9); }

/* Error - Deep Red */
html.light-mode .phase-error .orb-bg-glow { background: conic-gradient(from 0deg, transparent 0%, rgba(220, 38, 38, 0.4) 20%, transparent 40%); }
html.light-mode .phase-error .orb-ripple { border-color: rgba(220, 38, 38, 0.7); box-shadow: 0 0 15px rgba(220, 38, 38, 0.4); }
html.light-mode .phase-error .orb-core { box-shadow: 0 0 30px rgba(220, 38, 38, 0.7), inset 0 0 15px rgba(255,255,255,0.9); }
"""

# Also duplicate for @media (prefers-color-scheme: light)
media_query_css = "\n@media (prefers-color-scheme: light) {\n" + "\n".join([
    line.replace("html.light-mode ", "").replace(";", " !important;") 
    for line in new_light_css.split("\n") 
    if line.strip() and not line.startswith("/*")
]) + "\n}\n"

# Remove the old block entirely
start_idx = text.find("/* Light Mode Overrides */")
if start_idx != -1:
    text = text[:start_idx]

text += new_light_css + media_query_css + "</style>\n</head>\n<body>\n"

# Need to fix the naive truncation above since I removed </style></head><body>
# Let's do it cleanly via regex
import re
with open(filepath, "r") as f:
    text = f.read()

# Match everything from "/* Light Mode Overrides */" to the end of the <style> tag
text = re.sub(r'/\* Light Mode Overrides \*/.*?(?=</style>)', new_light_css + media_query_css, text, flags=re.DOTALL)

with open(filepath, "w") as f:
    f.write(text)

print("Updated light mode colors for orb.")
