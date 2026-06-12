import re

filepath = "/home/aniondev/anion/ui/anion-shell/public/aria_face.html"
with open(filepath, "r") as f:
    text = f.read()

# We'll inject isLight at the very top of the script block
inject = """
const isLight = new URLSearchParams(window.location.search).get('theme') === 'light';
const C_MAIN = isLight ? 0x0284c7 : 0x00E6FF;
const C_MID = isLight ? 0x2563eb : 0x29BFFF;
const C_DARK = isLight ? 0x0369a1 : 0x0099FF;
const C_WHITE = isLight ? 0x222222 : 0xFFFFFF;
const C_FADE = isLight ? 0x3b82f6 : 0xAAF8FF;
"""

text = re.sub(r'(<script>\nfunction rng\(s\)\{)', inject + r'\1', text)

# Update PHASES
old_phases = """const PHASES=[
  {id:'listening', label:'Listening',  accent:'#00E6FF',rgb:'0,230,255',  h3:0x00E6FF,status:'ACTIVE',    msg:"I'm listening. How can I help you?", txt:"I'm listening.\\nGo on.",     sp:1.0},
  {id:'thinking',  label:'Thinking',   accent:'#29BFFF',rgb:'41,191,255', h3:0x29BFFF,status:'PROCESSING',msg:"Analyzing... One moment.",           txt:"Analyzing...\\nOne moment.",  sp:1.6},
  {id:'speaking',  label:'Speaking',   accent:'#00FFE8',rgb:'0,255,232',  h3:0x00FFE8,status:'ACTIVE',    msg:"Here's what I found.",               txt:"Here's what\\nI found.",      sp:1.2},
  {id:'processing',label:'Processing', accent:'#0099FF',rgb:'0,153,255',  h3:0x0099FF,status:'PROCESSING',msg:"Working on it. Almost done.",        txt:"Working on it.\\nAlmost done.",sp:2.0},
  {id:'success',   label:'Success',    accent:'#31FFC2',rgb:'49,255,194', h3:0x31FFC2,status:'COMPLETE',  msg:"All set. Done!",                     txt:"All set.\\nDone!",            sp:0.8},
  {id:'error',     label:'Error',      accent:'#FF2F7D',rgb:'255,47,125', h3:0xFF2F7D,status:'ERROR',     msg:"Something went wrong.",              txt:"Something went\\nwrong.",     sp:0.6},
];"""

new_phases = """const PHASES=[
  {id:'listening', label:'Listening',  accent: isLight ? '#0284c7' : '#00E6FF', rgb: isLight ? '2,132,199' : '0,230,255',   h3: isLight ? 0x0284c7 : 0x00E6FF, status:'ACTIVE',    msg:"I'm listening. How can I help you?", txt:"I'm listening.\\nGo on.",     sp:1.0},
  {id:'thinking',  label:'Thinking',   accent: isLight ? '#2563eb' : '#29BFFF', rgb: isLight ? '37,99,235' : '41,191,255',  h3: isLight ? 0x2563eb : 0x29BFFF, status:'PROCESSING',msg:"Analyzing... One moment.",           txt:"Analyzing...\\nOne moment.",  sp:1.6},
  {id:'speaking',  label:'Speaking',   accent: isLight ? '#0d9488' : '#00FFE8', rgb: isLight ? '13,148,136' : '0,255,232',  h3: isLight ? 0x0d9488 : 0x00FFE8, status:'ACTIVE',    msg:"Here's what I found.",               txt:"Here's what\\nI found.",      sp:1.2},
  {id:'processing',label:'Processing', accent: isLight ? '#0369a1' : '#0099FF', rgb: isLight ? '3,105,161' : '0,153,255',   h3: isLight ? 0x0369a1 : 0x0099FF, status:'PROCESSING',msg:"Working on it. Almost done.",        txt:"Working on it.\\nAlmost done.",sp:2.0},
  {id:'success',   label:'Success',    accent: isLight ? '#059669' : '#31FFC2', rgb: isLight ? '5,150,105' : '49,255,194',  h3: isLight ? 0x059669 : 0x31FFC2, status:'COMPLETE',  msg:"All set. Done!",                     txt:"All set.\\nDone!",            sp:0.8},
  {id:'error',     label:'Error',      accent: isLight ? '#dc2626' : '#FF2F7D', rgb: isLight ? '220,38,38' : '255,47,125',  h3: isLight ? 0xdc2626 : 0xFF2F7D, status:'ERROR',     msg:"Something went wrong.",              txt:"Something went\\nwrong.",     sp:0.6},
];"""

text = text.replace(old_phases, new_phases)

# Replace all hardcoded 0x00E6FF with C_MAIN
text = text.replace("0x00E6FF", "C_MAIN")
# Replace 0x29BFFF with C_MID
text = text.replace("0x29BFFF", "C_MID")
# Replace 0x0099FF with C_DARK
text = text.replace("0x0099FF", "C_DARK")
# Replace 0xFFFFFF for starNodes and Core dots
text = text.replace("0xFFFFFF", "C_WHITE")
# Replace 0xAAF8FF (the light constMatB)
text = text.replace("0xAAF8FF", "C_FADE")
# Replace 0xCCF8FF (mw)
text = text.replace("0xCCF8FF", "C_FADE")
# Replace 0x55FCFF (midMat)
text = text.replace("0x55FCFF", "C_MAIN")
# Replace 0xBBFCFF (inner core)
text = text.replace("0xBBFCFF", "C_MID")

# In orbColor(), we need to let the particles know they're changing
# The old orbColor was:
# function orbColor(hex){phaseMats.forEach(m=>m.color.setHex(hex));pMat.color.setHex(hex);outerMat.color.setHex(hex);midMat.color.setHex(hex);if(window._constMats)window._constMats.forEach(m=>m.color.setHex(hex));}
# Wait, if we just swap hex, the color transitions correctly! No change needed to orbColor.

with open(filepath, "w") as f:
    f.write(text)
print("Updated aria_face.html")
