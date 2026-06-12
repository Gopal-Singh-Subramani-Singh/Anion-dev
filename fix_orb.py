import re

filepath = "/home/aniondev/anion/ui/anion-shell/public/orb_ambient.html"
with open(filepath, "r") as f:
    text = f.read()

# Add light-mode CSS before </style>
light_css = """
/* Light Mode Overrides */
@media (prefers-color-scheme: light) {
  :root { --is-light: 1; }
}
html.light-mode .orb-core,
@media (prefers-color-scheme: light) {
  .orb-core { box-shadow: 0 0 20px rgba(0, 140, 255, 0.5), inset 0 0 15px rgba(255,255,255,0.9); }
  .orb-core:hover { box-shadow: 0 0 35px rgba(0, 180, 255, 0.9), inset 0 0 15px rgba(255,255,255,1); }
  .glass-highlight {
    background: linear-gradient(135deg, rgba(255,255,255,0.8) 0%, rgba(255,255,255,0.2) 30%, transparent 50%, rgba(0,100,255,0.1) 100%);
    box-shadow: inset 0 2px 5px rgba(255,255,255,0.9), inset 0 -3px 6px rgba(0,100,255,0.2);
  }
  .phase-idle .orb-core { box-shadow: 0 0 20px rgba(0, 140, 255, 0.5), inset 0 0 15px rgba(255,255,255,0.9); }
  .phase-listening .orb-core { box-shadow: 0 0 25px rgba(0, 255, 255, 0.7), inset 0 0 15px rgba(255,255,255,0.9); }
  .phase-thinking .orb-core { box-shadow: 0 0 30px rgba(41, 191, 255, 0.8), inset 0 0 15px rgba(255,255,255,0.9); }
  .phase-speaking .orb-core { box-shadow: 0 0 25px rgba(0, 255, 200, 0.6), inset 0 0 15px rgba(255,255,255,0.9); }
  .phase-success .orb-core { box-shadow: 0 0 25px rgba(49, 255, 194, 0.6), inset 0 0 15px rgba(255,255,255,0.9); }
  .phase-error .orb-core { box-shadow: 0 0 30px rgba(255, 47, 125, 0.8), inset 0 0 15px rgba(255,255,255,0.9); }
}
"""

if "Light Mode Overrides" not in text:
    text = text.replace("</style>", light_css + "</style>")

# Add script to sync theme
sync_script = """
// Sync theme from parent
try {
  const syncTheme = () => {
    const parentHtml = window.parent.document.documentElement;
    const isLight = parentHtml.classList.contains('light-mode') || parentHtml.getAttribute('data-theme') === 'paper';
    document.documentElement.classList.toggle('light-mode', isLight);
  };
  syncTheme();
  const observer = new MutationObserver(syncTheme);
  observer.observe(window.parent.document.documentElement, { attributes: true, attributeFilter: ['class', 'data-theme'] });
} catch (e) {
  // Ignore cross-origin errors if any
}
"""

if "Sync theme from parent" not in text:
    text = text.replace("</script>", sync_script + "</script>")

with open(filepath, "w") as f:
    f.write(text)

print("Updated orb_ambient.html")
