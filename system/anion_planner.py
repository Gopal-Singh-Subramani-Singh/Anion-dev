#!/usr/bin/env python3
"""
anion_planner.py — Anion OS Planner Layer (Phase 3)

Responsibilities:
  1. intent_v1_plan(text) — deterministic single-step intent router
     (extracted verbatim from aniond.py so it can be independently tested)
  2. PlanStep — typed dataclass for one step in a multi-step plan
  3. decompose_goal(goal_text, context, model) — breaks a free-form goal
     into an ordered list of PlanSteps using:
       a) deterministic heuristics for simple / known goals
       b) Ollama LLM for complex / compound goals (graceful fallback to 1 step)
  4. plan_to_dict(steps) — JSON-safe serialiser

Design rules:
  - No imports from aniond.py or anion_ct.py (avoids circular deps)
  - All Ollama calls are optional; if Ollama is unavailable the planner
    returns a single-step plan wrapping intent_v1_plan output
  - All steps carry an expected_outcome so the agent can verify progress
"""
from __future__ import annotations

import dataclasses
import json
import re
import sys
import urllib.request
from typing import Any, Dict, List, Optional

# ---------------------------------------------------------------------------
# PlanStep
# ---------------------------------------------------------------------------

@dataclasses.dataclass
class PlanStep:
    """One atomic step inside a multi-step plan."""
    step_index:       int
    intent:           str            # human-readable description of this step
    action_type:      str            # SHELL | TOOL | CHAT
    action_content:   str            # the shell command or tool call string
    expected_outcome: str            # what "done" looks like
    risk:             str = "SAFE"   # SAFE | MODERATE | DANGEROUS
    status:           str = "pending"  # pending | running | done | failed | skipped
    result:           str = ""       # filled in after execution


def plan_to_dict(steps: List[PlanStep]) -> List[Dict[str, Any]]:
    """Serialize plan steps to JSON-safe dicts for DB storage / RPC transport."""
    return [dataclasses.asdict(s) for s in steps]


def dict_to_step(d: Dict[str, Any]) -> PlanStep:
    """Deserialise a DB/RPC dict back to a PlanStep."""
    return PlanStep(**{k: d[k] for k in dataclasses.fields(PlanStep) if k in d})


# ---------------------------------------------------------------------------
# intent_v1_plan — deterministic single-step router
# (Extracted from aniond.py; aniond.py now imports from here)
# ---------------------------------------------------------------------------

def intent_v1_plan(text: str) -> dict:
    """
    Deterministic intent router v1.
    Returns a single-intent dict:
      {goal, plan, action: {type, content}, risk, confidence, route}
    """
    t = (text or "").strip()
    tl = t.lower()

    # Explicit tool passthrough
    m = re.match(r'^\s*(memory_search|files_find|logs_summarize)\s*\((.*)\)\s*$', t, re.I)
    if m:
        return {
            "goal": "run tool",
            "plan": ["User explicitly invoked a tool"],
            "action": {"type": "TOOL", "content": f"{m.group(1)}({m.group(2).strip()})"},
            "risk": "SAFE",
            "confidence": 1.0,
            "route": "DETERMINISTIC",
        }

    if re.search(r"\b(list|show)\s+(files|dir|directory)\b", tl):
        return {
            "goal": "list files",
            "plan": ["Run ls -la"],
            "action": {"type": "SHELL", "content": "ls -la"},
            "risk": "SAFE",
            "confidence": 0.95,
            "route": "DETERMINISTIC",
        }

    if re.search(r"\bdisk usage|free space|\bdf\b", tl):
        return {
            "goal": "check disk usage",
            "plan": ["Run df -h"],
            "action": {"type": "SHELL", "content": "df -h"},
            "risk": "SAFE",
            "confidence": 0.95,
            "route": "DETERMINISTIC",
        }

    m = re.search(r"\bcreate\s+(a\s+)?file\s+called\s+([^\s]+)\b", tl)
    if m:
        name = m.group(2).strip().strip("'\"")
        return {
            "goal": f"create file {name}",
            "plan": ["Create file using touch"],
            "action": {"type": "SHELL", "content": f"touch ~/{name}"},
            "risk": "MODERATE",
            "confidence": 0.9,
            "route": "DETERMINISTIC",
        }

    m = re.search(r"\brename\s+([^\s]+)\s+to\s+([^\s]+)\b", tl)
    if m:
        a, b = m.group(1), m.group(2)
        return {
            "goal": f"rename {a} to {b}",
            "plan": ["Rename file using mv"],
            "action": {"type": "SHELL", "content": f"mv ~/{a} ~/{b}"},
            "risk": "MODERATE",
            "confidence": 0.9,
            "route": "DETERMINISTIC",
        }

    # A) find python files importing X
    m = re.search(r'\bfind\s+python\s+files\s+(?:that\s+)?import(?:ing)?\s+([a-zA-Z0-9_\.]+)\b', tl)
    if m:
        mod = m.group(1).strip()
        pat = rf'^\s*(from\s+{re.escape(mod)}\b|import\s+{re.escape(mod)}\b)'
        cmd = f"rg -n -S --glob '*.py' \"{pat}\" ."
        return {
            "goal": f"find python files importing {mod}",
            "plan": ["Search for import statements using ripgrep in *.py files"],
            "action": {"type": "SHELL", "content": cmd},
            "risk": "SAFE",
            "confidence": 0.92,
            "route": "DETERMINISTIC",
        }

    # show lines A-B of FILE
    m = re.search(r'^\s*show\s+lines?\s+(\d+)\s*[-–]\s*(\d+)\s+of\s+(.+)$', tl)
    if m:
        a = int(m.group(1))
        b = int(m.group(2))
        path = (m.group(3) or "").strip().strip('"\'')
        if a < 1:
            a = 1
        if b < a:
            a, b = b, a
        n_lines = min(400, b - a + 1)
        return {
            "goal": f"show lines {a}-{b} of {path}",
            "plan": ["Open a safe, bounded snippet of the file"],
            "action": {"type": "TOOL", "content": f'files_open_snippet("{path}", {a}, {n_lines})'},
            "risk": "SAFE",
            "confidence": 0.95,
            "route": "DETERMINISTIC",
        }

    # B) search repo for X
    m = re.search(r'\b(search|grep)\s+(repo|repository|project|codebase|code)\s+(for\s+)?(.+)$', t, flags=re.IGNORECASE)
    if m:
        q = (m.group(4) or "").strip().strip('"\'')
        if q:
            cmd = f"rg -n -S --hidden --glob '!.git/*' \"{q}\" ."
            return {
                "goal": f"search repo for {q}",
                "plan": ["Search across the repo using ripgrep"],
                "action": {"type": "SHELL", "content": cmd},
                "risk": "SAFE",
                "confidence": 0.9,
                "route": "DETERMINISTIC",
            }

    m = re.search(r'^\s*search\s+for\s+(.+)$', t, flags=re.IGNORECASE)
    if m:
        q = (m.group(1) or "").strip().strip('"\'')
        if q:
            cmd = f"rg -n -S --hidden --glob '!.git/*' \"{q}\" ."
            return {
                "goal": f"search repo for {q}",
                "plan": ["Search across the repo using ripgrep"],
                "action": {"type": "SHELL", "content": cmd},
                "risk": "SAFE",
                "confidence": 0.82,
                "route": "DETERMINISTIC",
            }

    # C) show last N lines of FILE / tail N FILE
    m = re.search(r'\b(show\s+)?last\s+(\d+)\s+lines\s+of\s+(.+)$', t, flags=re.IGNORECASE)
    if m:
        n = max(1, min(int(m.group(2)), 5000))
        path = (m.group(3) or "").strip().strip('"\'')
        if not re.search(r'[;&|`$<>]', path):
            return {
                "goal": f"show last {n} lines of {path}",
                "plan": ["Use tail to display the last lines"],
                "action": {"type": "SHELL", "content": f"tail -n {n} -- {path}"},
                "risk": "SAFE",
                "confidence": 0.9,
                "route": "DETERMINISTIC",
            }

    m = re.search(r'^\s*tail\s+(\d+)\s+(.+)$', t, flags=re.IGNORECASE)
    if m:
        n = max(1, min(int(m.group(1)), 5000))
        path = (m.group(2) or "").strip().strip('"\'')
        if not re.search(r'[;&|`$<>]', path):
            return {
                "goal": f"tail {path}",
                "plan": ["Use tail to display the last lines"],
                "action": {"type": "SHELL", "content": f"tail -n {n} -- {path}"},
                "risk": "SAFE",
                "confidence": 0.9,
                "route": "DETERMINISTIC",
            }

    # D) show recent activity
    m = re.search(r'\b(show|list|what(\u2019|\'|)s|what is)?\s*(my\s+)?(recent|latest)\s+(activity|actions|events|history)\b', tl)
    if m:
        return {
            "goal": "show recent activity",
            "plan": ["Fetch latest events from daemon history"],
            "action": {"type": "TOOL", "content": "events_tail(20)"},
            "risk": "SAFE",
            "confidence": 0.9,
            "route": "DETERMINISTIC",
        }

    # E) last N commands
    m = re.search(r'\b(last|recent)\s+(\d+)?\s*(commands|cmds)\b', tl)
    if m:
        n = max(1, min(int(m.group(2) or 20), 200))
        return {
            "goal": f"show last {n} commands",
            "plan": ["Fetch latest terminal events"],
            "action": {"type": "TOOL", "content": f'events_tail({n},"terminal","")'},
            "risk": "SAFE",
            "confidence": 0.9,
            "route": "DETERMINISTIC",
        }

    # F) show blocked
    if re.search(r'\b(why\s+was\s+that\s+blocked|show\s+blocked|blocked\s+commands)\b', tl):
        return {
            "goal": "show blocked commands",
            "plan": ["Fetch recent events mentioning BLOCKED"],
            "action": {"type": "TOOL", "content": 'events_tail(30,"","BLOCKED")'},
            "risk": "SAFE",
            "confidence": 0.85,
            "route": "DETERMINISTIC",
        }

    # G) undo
    if re.match(r'^\s*undo(\s+that|\s+last)?\s*$', t, flags=re.IGNORECASE):
        return {
            "goal": "undo last action",
            "plan": ["Get the most recent undo hint from history"],
            "action": {"type": "TOOL", "content": "undo_apply()"},
            "risk": "SAFE",
            "confidence": 0.88,
            "route": "DETERMINISTIC",
        }

    m = re.match(r"^\s*find\s+file\s+(.+)$", text, re.IGNORECASE)
    if m:
        q = m.group(1).strip().strip('"')
        return {
            "goal": f"find file {q}",
            "plan": ["Search indexed files by name"],
            "action": {"type": "TOOL", "content": f'files_search("{q}", 12, "keyword")'},
            "risk": "SAFE",
            "confidence": 0.9,
            "route": "DETERMINISTIC",
        }

    m = re.match(r"^\s*search\s+files\s+for\s+(.+)$", text, re.IGNORECASE)
    if m:
        q = m.group(1).strip().strip('"')
        return {
            "goal": f"search files for {q}",
            "plan": ["Search file contents"],
            "action": {"type": "TOOL", "content": f'files_search("{q}", 12, "keyword")'},
            "risk": "SAFE",
            "confidence": 0.9,
            "route": "DETERMINISTIC",
        }

    # FS: folder summaries
    m = re.search(r'^\s*(summarize)\s+(this\s+)?(project|repo|repository|folder|directory)\s+(.+)$', t, flags=re.IGNORECASE)
    if m:
        path = (m.group(4) or "").strip().strip('"\'')
        return {
            "goal": f"summarize {path}",
            "plan": ["Summarize folder structure using filesystem intelligence"],
            "action": {"type": "TOOL", "content": f'files_search("{path}", 1, "keyword")'},
            "risk": "SAFE",
            "confidence": 0.92,
            "route": "DETERMINISTIC",
        }

    m = re.search(r'^\s*what\s+is\s+this\s+(folder|dir|directory)\s+(.+)$', t, flags=re.IGNORECASE)
    if m:
        path = (m.group(2) or "").strip().strip('"\'')
        return {
            "goal": f"describe folder {path}",
            "plan": ["Summarize folder structure using filesystem intelligence"],
            "action": {"type": "TOOL", "content": f'files_search("{path}", 1, "keyword")'},
            "risk": "SAFE",
            "confidence": 0.92,
            "route": "DETERMINISTIC",
        }

    m = re.match(r"^\s*open\s+file\s+(.+)$", text, re.IGNORECASE)
    if m:
        path = m.group(1).strip().strip('"')
        return {
            "goal": f"open file {path}",
            "plan": ["Open a snippet of the file"],
            "action": {"type": "TOOL", "content": f'files_open_snippet("{path}", 1, 120)'},
            "risk": "SAFE",
            "confidence": 0.9,
            "route": "DETERMINISTIC",
        }

    # Fallback → AI model
    return {
        "goal": "route to AI model",
        "plan": ["No deterministic match"],
        "action": {"type": "CHAT", "content": "Fallback to AI planner"},
        "risk": "SAFE",
        "confidence": 0.3,
        "route": "LOCAL_PLANNER",
    }


# ---------------------------------------------------------------------------
# decompose_goal — multi-step planner
# ---------------------------------------------------------------------------

_OLLAMA_URL = "http://127.0.0.1:11434/api/generate"

_DECOMPOSE_SYSTEM = """\
You are a precise task planner for a local Linux AI system called Anion.
Given a user goal, produce a JSON array of ordered steps to accomplish it.
Each step must be a JSON object with EXACTLY these keys:
  "intent"           - string: what this step does (human readable, ≤80 chars)
  "action_type"      - string: one of "SHELL", "TOOL", "CHAT"
  "action_content"   - string: the shell command or tool call
  "expected_outcome" - string: what success looks like for this step (≤80 chars)
  "risk"             - string: one of "SAFE", "MODERATE", "DANGEROUS"

Rules:
- Maximum 6 steps. Keep it concise.
- Prefer SHELL for standard unix commands.
- Prefer TOOL for: files_search, files_open_snippet, events_tail.
- Use CHAT only when the step is informational (no execution needed).
- Output ONLY the JSON array, no explanation, no markdown fences.
- If the goal is simple (one command), return an array with one step.
"""

_COMPOUND_KEYWORDS = re.compile(
    r'\b(then|and then|after that|next|followed by|also|finally|lastly|'
    r'first|second|third|step \d|:\s*\d\))\b',
    re.IGNORECASE,
)


def _is_compound_goal(text: str) -> bool:
    """Quick heuristic: does the goal text look like multiple steps?"""
    return bool(_COMPOUND_KEYWORDS.search(text)) or text.count(",") >= 2


def _ollama_decompose(goal_text: str, context: str, model: str) -> Optional[List[Dict]]:
    """
    Call Ollama to decompose the goal into steps.
    Returns a list of step dicts or None if Ollama is unavailable / returns bad JSON.
    Phase 4: Routes through centralized OllamaGateway for timeout/fallback/observability.
    """
    ctx_block = f"\n\nContext (recent system activity):\n{context}\n" if context else ""
    prompt = (
        f"Goal: {goal_text}{ctx_block}\n\n"
        "Produce the step array now."
    )

    try:
        from anion_ollama import get_gateway
        gateway = get_gateway()
        result = gateway.generate(
            prompt=prompt,
            model=model,
            system_prompt=_DECOMPOSE_SYSTEM,
            options={"temperature": 0.1, "num_predict": 800},
            timeout=20,
            use_cache=False,  # Goal decomposition is unique per call
        )

        if not result.ok or result.fallback_used:
            print(f"[planner] Ollama decompose unavailable: {result.fallback_reason or result.error}", file=sys.stderr)
            return None

        response_text = result.output.strip()
        # Strip accidental markdown fences
        response_text = re.sub(r'^```[a-z]*\s*', '', response_text, flags=re.MULTILINE)
        response_text = re.sub(r'```\s*$', '', response_text, flags=re.MULTILINE)
        steps = json.loads(response_text.strip())
        if isinstance(steps, list) and steps:
            return steps
    except Exception as exc:
        print(f"[planner] Ollama decompose failed: {exc}", file=sys.stderr)
    return None


def decompose_goal(
    goal_text: str,
    context: str = "",
    model: str = "llama3.2:3b",
) -> List[PlanStep]:
    """
    Decompose a free-form goal into an ordered list of PlanSteps.

    Strategy:
      1. If the goal maps to a single deterministic intent (confidence >= 0.5)
         AND doesn't look compound → wrap it as a 1-step plan.
      2. If it looks compound OR the deterministic router fell back to CHAT
         → ask Ollama to decompose it.
      3. If Ollama fails → fall back to a single CHAT step that describes the goal.
    """
    goal_text = (goal_text or "").strip()
    if not goal_text:
        return [PlanStep(
            step_index=0,
            intent="Empty goal",
            action_type="CHAT",
            action_content="No goal provided.",
            expected_outcome="nothing",
        )]

    # --- Try deterministic single-step ---
    det = intent_v1_plan(goal_text)
    det_confidence = float(det.get("confidence", 0.3))
    det_is_fallback = det.get("route") == "LOCAL_PLANNER"

    if det_confidence >= 0.5 and not det_is_fallback and not _is_compound_goal(goal_text):
        action = det.get("action") or {}
        return [PlanStep(
            step_index=0,
            intent=det.get("goal", goal_text),
            action_type=action.get("type", "CHAT"),
            action_content=action.get("content", ""),
            expected_outcome=f"Command/tool executes without error: {action.get('content', '')[:60]}",
            risk=det.get("risk", "SAFE"),
        )]

    # --- Try Ollama multi-step decomposition ---
    raw_steps = _ollama_decompose(goal_text, context, model)

    if raw_steps:
        steps = []
        valid_types = {"SHELL", "TOOL", "CHAT"}
        valid_risks = {"SAFE", "MODERATE", "DANGEROUS"}
        for i, s in enumerate(raw_steps[:6]):  # cap at 6
            if not isinstance(s, dict):
                continue
            steps.append(PlanStep(
                step_index=i,
                intent=(s.get("intent") or f"Step {i+1}")[:120],
                action_type=(s.get("action_type") or "CHAT").upper()
                    if (s.get("action_type") or "").upper() in valid_types
                    else "CHAT",
                action_content=(s.get("action_content") or "")[:500],
                expected_outcome=(s.get("expected_outcome") or "")[:120],
                risk=(s.get("risk") or "SAFE").upper()
                    if (s.get("risk") or "").upper() in valid_risks
                    else "SAFE",
            ))
        if steps:
            return steps

    # --- Fallback: single CHAT step ---
    return [PlanStep(
        step_index=0,
        intent=goal_text[:120],
        action_type="CHAT",
        action_content=goal_text,
        expected_outcome="User confirms the goal is addressed.",
        risk="SAFE",
    )]


# ---------------------------------------------------------------------------
# CLI (debug helper)
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import sys as _sys
    text = " ".join(_sys.argv[1:]) or "list files"
    print("--- intent_v1_plan ---")
    print(json.dumps(intent_v1_plan(text), indent=2))
    print("\n--- decompose_goal ---")
    steps = decompose_goal(text)
    print(json.dumps(plan_to_dict(steps), indent=2))
