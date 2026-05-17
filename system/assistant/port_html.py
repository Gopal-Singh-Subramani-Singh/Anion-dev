import re
import os
import json

html_path = "/home/aniondev/Downloads/Animated Neon Brain Canvas.html"
with open(html_path, "r") as f:
    content = f.read()

style_match = re.search(r'<style>(.*?)</style>', content, re.DOTALL)
styles = style_match.group(1) if style_match else ""

body_match = re.search(r'<body>(.*?)<script>', content, re.DOTALL)
body_html = body_match.group(1) if body_match else ""

script_match = re.search(r'<script>(.*?)</script>', content, re.DOTALL)
script_js = script_match.group(1) if script_match else ""

# Use json.dumps to safely encode HTML and JS into valid JS strings
safe_body_html = json.dumps(body_html)
safe_script_js = json.dumps(script_js)

react_component = f"""
import React, {{ useEffect, useRef }} from 'react';
import './ConsciousBrain.css';

export function BrainPage() {{
  const containerRef = useRef<HTMLDivElement>(null);

  useEffect(() => {{
    if (!containerRef.current) return;
    
    // Check if we already injected
    if (containerRef.current.hasAttribute('data-injected')) return;
    containerRef.current.setAttribute('data-injected', 'true');

    // Create a script tag to execute the logic
    const script = document.createElement('script');
    script.type = 'text/javascript';
    script.text = {safe_script_js};
    
    // Append script to container so it runs in context
    containerRef.current.appendChild(script);

    return () => {{
      // Clean up intervals from the script
      const highestId = window.setTimeout(() => {{}}, 0);
      for (let i = 0; i < highestId; i++) window.clearTimeout(i);
      for (let i = 0; i < highestId; i++) window.clearInterval(i);
    }};
  }}, []);

  return (
    <div 
      id="conscious-app-root" 
      ref={{containerRef}} 
      style={{width: '100%', height: '100%', background: '#05050a', overflow: 'hidden'}}
      dangerouslySetInnerHTML={{{{__html: {safe_body_html}}}}}
    />
  );
}}
"""

os.makedirs("/home/aniondev/anion/ui/anion-shell/src/pages", exist_ok=True)
with open("/home/aniondev/anion/ui/anion-shell/src/pages/BrainPage.tsx", "w") as f:
    f.write(react_component)

with open("/home/aniondev/anion/ui/anion-shell/src/pages/ConsciousBrain.css", "w") as f:
    f.write(styles)

print("Generated BrainPage.tsx and ConsciousBrain.css")
