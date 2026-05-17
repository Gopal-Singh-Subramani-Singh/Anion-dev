"""
Phase UX-X — Manual & Integration Validation
Run with: python3 manual_phaseUIX_validation.py

Validates both the frontend file system structure and the
backend API endpoints that the UI depends on.
"""

import os
import sys
import json
import time

# ═══════════════════════════════════════════════════════
# Color output helpers
# ═══════════════════════════════════════════════════════

GREEN = "\033[92m"
RED = "\033[91m"
YELLOW = "\033[93m"
CYAN = "\033[96m"
BOLD = "\033[1m"
RESET = "\033[0m"

passed = 0
failed = 0
warnings = 0

def ok(msg):
    global passed
    passed += 1
    print(f"  {GREEN}✓{RESET} {msg}")

def fail(msg):
    global failed
    failed += 1
    print(f"  {RED}✗{RESET} {msg}")

def warn(msg):
    global warnings
    warnings += 1
    print(f"  {YELLOW}⚠{RESET} {msg}")

def section(title):
    print(f"\n{BOLD}{CYAN}━━━ {title} ━━━{RESET}")


# ═══════════════════════════════════════════════════════
# 1. Frontend File Structure Validation
# ═══════════════════════════════════════════════════════

BASE = os.path.join(os.path.dirname(__file__), "ui", "anion-shell", "src")

section("1. Frontend File Structure")

required_files = {
    "Design System": [
        "styles/tokens.css",
        "styles/animations.css",
        "styles/globals.css",
        "styles/brain.css",
    ],
    "Pages": [
        "pages/FocusPage.tsx",
        "pages/ContinuePage.tsx",
        "pages/ExplorePage.tsx",
        "pages/ControlPage.tsx",
        "pages/BrainPage.tsx",
    ],
    "Components": [
        "components/ThreadCard.tsx",
        "components/GoalCard.tsx",
        "components/ContinuityCard.tsx",
        "components/CurrentWorkPanel.tsx",
        "components/SemanticDock.tsx",
        "components/AmbientBar.tsx",
        "components/SuggestedActions.tsx",
        "components/SystemBanner.tsx",
    ],
    "Hooks": [
        "hooks/useThreads.ts",
        "hooks/useGoals.ts",
        "hooks/useContinuity.ts",
        "hooks/useContext.ts",
        "hooks/useAmbientState.ts",
        "hooks/useBrainState.ts",
    ],
    "Lib": [
        "lib/api.ts",
        "lib/types.ts",
        "lib/brainTypes.ts",
    ],
    "Entry": [
        "App.tsx",
        "main.tsx",
    ],
}

for category, files in required_files.items():
    print(f"\n  {BOLD}{category}:{RESET}")
    for f in files:
        path = os.path.join(BASE, f)
        if os.path.exists(path):
            size = os.path.getsize(path)
            ok(f"{f} ({size:,} bytes)")
        else:
            fail(f"{f} — MISSING")


# ═══════════════════════════════════════════════════════
# 2. Navigation: Modes of Mind
# ═══════════════════════════════════════════════════════

section("2. Navigation — Modes of Mind")

app_content = open(os.path.join(BASE, "App.tsx")).read()
for mode in ["focus", "continue", "explore", "control", "brain"]:
    if f'"{mode}"' in app_content:
        ok(f"Mode '{mode}' registered in navigation")
    else:
        fail(f"Mode '{mode}' MISSING from navigation")

if "CurrentWorkPanel" in app_content:
    ok("CurrentWorkPanel rendered in App")
else:
    fail("CurrentWorkPanel NOT rendered in App")

if "SemanticDock" in app_content:
    ok("SemanticDock rendered in App")
else:
    fail("SemanticDock NOT rendered in App")

if "nav-thread-indicator" in app_content:
    ok("Active thread indicator present in nav")
else:
    fail("Active thread indicator MISSING from nav")


# ═══════════════════════════════════════════════════════
# 3. Semantic Thread-First UX Verification
# ═══════════════════════════════════════════════════════

section("3. Semantic Thread-First UX")

# Verify thread awareness across the UI
thread_aware_files = 0
for root, _, files in os.walk(BASE):
    for f in files:
        if f.endswith(".tsx") or f.endswith(".ts"):
            content = open(os.path.join(root, f)).read()
            if "thread" in content.lower() or "Thread" in content:
                thread_aware_files += 1

if thread_aware_files >= 10:
    ok(f"Thread awareness in {thread_aware_files} files")
else:
    warn(f"Thread awareness only in {thread_aware_files} files (expected ≥10)")

# Thread card structure
tc = open(os.path.join(BASE, "components", "ThreadCard.tsx")).read()
for field in ["thread.name", "thread.summary", "thread.progress", "thread.key_files", "thread.linked_goals"]:
    if field in tc:
        ok(f"ThreadCard shows {field}")
    else:
        fail(f"ThreadCard missing {field}")


# ═══════════════════════════════════════════════════════
# 4. Goal Integration
# ═══════════════════════════════════════════════════════

section("4. Goal Integration")

gc = open(os.path.join(BASE, "components", "GoalCard.tsx")).read()
for field in ["goal.title", "goal.progress", "goal.linked_threads", "goal.blockers", "goal.suggested_next"]:
    if field in gc:
        ok(f"GoalCard shows {field}")
    else:
        fail(f"GoalCard missing {field}")

# Goals visible in multiple places
goals_in_dock = "activeGoal" in open(os.path.join(BASE, "components", "SemanticDock.tsx")).read()
goals_in_control = "GoalCard" in open(os.path.join(BASE, "pages", "ControlPage.tsx")).read()
goals_in_panel = "activeGoal" in open(os.path.join(BASE, "components", "CurrentWorkPanel.tsx")).read()

if goals_in_dock: ok("Goals visible in SemanticDock")
else: fail("Goals NOT in SemanticDock")
if goals_in_control: ok("Goals visible in ControlPage")
else: fail("Goals NOT in ControlPage")
if goals_in_panel: ok("Goals visible in CurrentWorkPanel")
else: fail("Goals NOT in CurrentWorkPanel")


# ═══════════════════════════════════════════════════════
# 5. Assistant Thread Awareness
# ═══════════════════════════════════════════════════════

section("5. Assistant Thread Awareness")

fp = open(os.path.join(BASE, "pages", "FocusPage.tsx")).read()
checks = {
    "Thread context header": "Current thread" in fp,
    "Quick action: Continue thread": "Continue thread" in fp,
    "Quick action: Explain error": "Explain error" in fp,
    "Quick action: Review changes": "Review changes" in fp,
    "Quick action: Snapshot": "Snapshot" in fp,
    "Contextual input placeholder": "Ask about" in fp,
    "Message type labels": "m.type" in fp,
}
for label, result in checks.items():
    ok(label) if result else fail(label)


# ═══════════════════════════════════════════════════════
# 6. Design System Verification
# ═══════════════════════════════════════════════════════

section("6. Design System")

tokens = open(os.path.join(BASE, "styles", "tokens.css")).read()
checks = {
    "Spacing scale (4px base)": all(f"--spacing-{i}" in tokens for i in range(1, 9)),
    "Dark matte background": "#0b0b0f" in tokens,
    "Inter font family": "Inter" in tokens,
    "Purple accent palette": "--color-accent-primary" in tokens,
    "Transition micro (120ms)": "120ms" in tokens,
    "Transition fast (180ms)": "180ms" in tokens,
    "Transition base (~280ms)": "280ms" in tokens,
    "Transition ambient (3s)": "3s" in tokens,
    "Semantic status colors": all(f"--color-status-{s}" in tokens for s in ["healthy", "warning", "error"]),
}
for label, result in checks.items():
    ok(label) if result else fail(label)


# ═══════════════════════════════════════════════════════
# 7. Empty State Quality
# ═══════════════════════════════════════════════════════

section("7. Empty States")

pages_with_empties = {
    "ContinuePage": ("pages/ContinuePage.tsx", "No active memories yet"),
    "ExplorePage": ("pages/ExplorePage.tsx", "No threads found"),
    "ControlPage": ("pages/ControlPage.tsx", "No active goals"),
}

for name, (path, expected) in pages_with_empties.items():
    content = open(os.path.join(BASE, path)).read()
    if expected in content:
        ok(f"{name}: meaningful empty state")
    else:
        fail(f"{name}: empty state not found (expected: '{expected}')")


# ═══════════════════════════════════════════════════════
# 8. API Layer Completeness
# ═══════════════════════════════════════════════════════

section("8. API Layer")

api = open(os.path.join(BASE, "lib", "api.ts")).read()

existing_apis = ["getGreeting", "getAmbientState", "getSuggestions",
                 "getAnticipation", "sendAssistantRequest", "approvePlan",
                 "cancelPlan", "getFirstExperience", "getSuggestionV2",
                 "recordFeedback", "getFeedbackStats"]

new_apis = ["getThreads", "getGoals", "getContinuity", "getMemory",
            "getDeepContext", "getCrossDevice", "getResourceState",
            "getWorkspaceThreads", "semanticSearch", "getTriageStatus",
            "getSnapshots"]

print(f"\n  {BOLD}Existing APIs (preserved):{RESET}")
for fn in existing_apis:
    if fn in api: ok(fn)
    else: fail(f"{fn} — MISSING (regression!)")

print(f"\n  {BOLD}New Phase UX-X APIs:{RESET}")
for fn in new_apis:
    if fn in api: ok(fn)
    else: fail(f"{fn} — MISSING")

# Demo fallbacks
print(f"\n  {BOLD}Demo Data Fallbacks:{RESET}")
for fn in ["getDemoThreads", "getDemoGoals", "getDemoContinuity",
           "getDemoContext", "getDemoCrossDevice", "getDemoResources"]:
    if fn in api: ok(f"{fn} — graceful fallback")
    else: warn(f"{fn} — no fallback (will show empty on backend failure)")


# ═══════════════════════════════════════════════════════
# 9. Backend API Endpoint Probe
# ═══════════════════════════════════════════════════════

section("9. Backend API Probe (optional)")

try:
    import urllib.request
    HTTP_BASE = "http://127.0.0.1:9120"

    endpoints = [
        "/api/ping", "/api/threads", "/api/goals", "/api/memory",
        "/api/continuity", "/api/presence", "/api/brain_state",
        "/api/deep_context", "/api/resource_state", "/api/triage_status",
    ]

    for ep in endpoints:
        try:
            req = urllib.request.Request(f"{HTTP_BASE}{ep}", method="GET")
            resp = urllib.request.urlopen(req, timeout=3)
            data = json.loads(resp.read())
            if data.get("ok"):
                ok(f"API {ep} — OK")
            else:
                warn(f"API {ep} — responded but ok=false")
        except Exception as e:
            warn(f"API {ep} — unreachable ({type(e).__name__})")
except ImportError:
    warn("urllib not available — skipping backend probe")


# ═══════════════════════════════════════════════════════
# 10. TypeScript Compilation Check
# ═══════════════════════════════════════════════════════

section("10. TypeScript Compilation")

import subprocess
shell_dir = os.path.join(os.path.dirname(__file__), "ui", "anion-shell")
result = subprocess.run(
    ["npx", "tsc", "--noEmit"],
    cwd=shell_dir,
    capture_output=True,
    text=True,
    timeout=60,
)
if result.returncode == 0:
    ok("TypeScript compiles with no errors")
else:
    fail(f"TypeScript errors:\n{result.stdout}\n{result.stderr}")


# ═══════════════════════════════════════════════════════
# Summary
# ═══════════════════════════════════════════════════════

section("RESULTS")
total = passed + failed + warnings
print(f"""
  {GREEN}PASSED:   {passed}{RESET}
  {RED}FAILED:   {failed}{RESET}
  {YELLOW}WARNINGS: {warnings}{RESET}
  ─────────────
  TOTAL:    {total}
""")

if failed == 0:
    print(f"{GREEN}{BOLD}  ✅ Phase UX-X validation PASSED!{RESET}")
else:
    print(f"{RED}{BOLD}  ❌ Phase UX-X validation has {failed} failure(s){RESET}")

sys.exit(1 if failed > 0 else 0)
