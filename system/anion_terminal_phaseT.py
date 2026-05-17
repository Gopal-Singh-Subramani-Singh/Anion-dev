#!/usr/bin/env python3
"""
anion_terminal_phaseT.py — Phase T Integration Layer

Bridges the SuperTerminal engine into the existing AnionShell.
Patches the prompt, input loop, and output rendering to activate
Phase T features without modifying the original terminal's core logic.

Usage (in anion_terminal1.py):
    from anion_terminal_phaseT import PhaseTMixin
    # Apply to existing shell:
    PhaseTMixin.apply(shell_instance)
"""

import os
import sys
import time
import threading
from typing import Any, Dict, List, Optional

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from anion_super_terminal import (
    SuperTerminal,
    IntentType,
    looks_like_shell_command,
)

# ANSI
_DIM = "\033[2m"
_CYAN = "\033[36m"
_GREEN = "\033[32m"
_YELLOW = "\033[33m"
_MAGENTA = "\033[35m"
_BLUE = "\033[34m"
_BOLD = "\033[1m"
_RESET = "\033[0m"


def _printc(text, color=""):
    print(f"{color}{text}{_RESET}")


class PhaseTMixin:
    """Mixin that adds Phase T capabilities to an AnionShell instance."""

    @staticmethod
    def apply(shell):
        """Apply Phase T enhancements to an existing AnionShell."""
        shell._super_terminal = SuperTerminal()
        shell._phaseT_enabled = True
        shell._phaseT_suggestions_visible = True

        # Monkey-patch the prompt builder
        _orig_banner = getattr(shell, 'banner', None)

        def enhanced_banner():
            if _orig_banner:
                _orig_banner()
            _printc("Super Terminal Active", _DIM)
            # Show thread label if available
            thread_label = shell._super_terminal.get_thread_label()
            if thread_label:
                _printc(f"Active thread: {thread_label}", _DIM + _CYAN)

        shell.banner = enhanced_banner

    @staticmethod
    def build_prompt(shell) -> str:
        """Build an enhanced prompt with thread awareness."""
        if not getattr(shell, '_phaseT_enabled', False):
            return "anion > "

        st = shell._super_terminal
        thread = st.get_thread_label()
        ws = os.path.basename(os.getcwd())
        xdev = st.context.get_cross_device_state()
        device = xdev.get("device_name") if (xdev and xdev.get("active_elsewhere")) else "local"

        parts = []
        if thread:
            parts.append(f"{_CYAN}{thread}{_RESET}")
        
        parts.append(f"{_GREEN}{ws}{_RESET}")
        
        if device != "local":
            parts.append(f"{_MAGENTA}{device}{_RESET}")
            
        return " · ".join(parts) + " · " + f"{_BOLD}anion{_RESET} > "

    @staticmethod
    def show_suggestions(shell):
        """Display predictive suggestions if available."""
        if not getattr(shell, '_phaseT_enabled', False):
            return
        if not getattr(shell, '_phaseT_suggestions_visible', True):
            return

        st = shell._super_terminal
        suggestions = st.get_suggestions()

        if suggestions:
            _printc("  Suggestions:", _DIM)
            for i, s in enumerate(suggestions, 1):
                label = s.get("label", "")
                _printc(f"    [{i}] {label}", _DIM + _MAGENTA)

    @staticmethod
    def try_handle_suggestion(shell, user_input: str) -> Optional[str]:
        """Check if input is a suggestion shortcut (e.g. '1' or '2')."""
        if not getattr(shell, '_phaseT_enabled', False):
            return None

        t = user_input.strip()
        if t in ("1", "2"):
            st = shell._super_terminal
            suggestions = st.get_suggestions()
            idx = int(t) - 1
            if 0 <= idx < len(suggestions):
                return suggestions[idx].get("action", "")
        return None

    @staticmethod
    def try_intent_route(shell, user_input: str) -> Optional[Dict[str, Any]]:
        """Try to route input through intent system.
        Returns result dict if handled, None to fall through to normal shell.
        """
        if not getattr(shell, '_phaseT_enabled', False):
            return None

        st = shell._super_terminal
        intent, params = st.classify(user_input)

        # Shell commands execute instantly, bypassing all heavy AI logic
        if intent == IntentType.SHELL:
            return {
                "intent": intent, 
                "ok": True, 
                "execute": user_input, 
                "auto_execute": True
            }

        # General NL also passes through to existing AI handler
        if intent == IntentType.GENERAL_NL:
            return None

        # Handle structured intents
        result = st.handle(intent, params)

        # Display result
        output = st.format_plan_output(result)
        if output:
            _printc(output, _CYAN if result.get("ok") else _YELLOW)

        # Handle plan approval flow
        if result.get("needs_approval"):
            try:
                answer = input(f"\n{_BOLD}Proceed? [y/N]{_RESET} ").strip().lower()
                result["approved"] = answer in ("y", "yes")
                if not result["approved"]:
                    _printc("Cancelled.", _DIM)
            except (EOFError, KeyboardInterrupt):
                result["approved"] = False

        # Handle auto-execute for safe commands (like 'run tests')
        if result.get("auto_execute") and result.get("shell_command"):
            _printc(f"↪ Executing: {result['shell_command']}", _DIM)
            return {"intent": intent, "ok": True, "execute": result["shell_command"]}

        return result

    @staticmethod
    def inject_context_to_prompt(shell, base_prompt: str) -> str:
        """Inject terminal context into LLM prompt."""
        if not getattr(shell, '_phaseT_enabled', False):
            return base_prompt

        st = shell._super_terminal
        ctx_str = st.get_prompt_context()

        if ctx_str:
            return f"{ctx_str}\n\n{base_prompt}"
        return base_prompt

    @staticmethod
    def post_execute(shell, cmd: str, result: Dict):
        """Called after command execution to update state."""
        if not getattr(shell, '_phaseT_enabled', False):
            return

        rc = result.get("returncode", result.get("exit_code", 0))
        stderr = result.get("stderr", "")
        stdout = result.get("stdout", "")
        shell._super_terminal.record_execution(cmd, rc, stderr, stdout)

    @staticmethod
    def handle_internal_phaseT(shell, line: str) -> bool:
        """Handle Phase T internal commands."""
        parts = line.strip().split()
        if not parts:
            return False

        cmd = parts[0]

        if cmd == ":thread":
            st = shell._super_terminal
            thread = st.context.get_active_thread()
            if thread:
                slug = thread.get("slug") or thread.get("thread_label") or "unknown"
                _printc(f"Active thread: {slug}", _CYAN)
                files = thread.get("files", [])
                if files:
                    _printc("Files:", _DIM)
                    for f in files[:5]:
                        p = f.get("canonical_path", "") if isinstance(f, dict) else str(f)
                        _printc(f"  {p}", _DIM)
            else:
                _printc("No active thread detected.", _DIM)
            return True

        if cmd == ":context":
            st = shell._super_terminal
            ctx = st.context.build_full_context()
            import json
            _printc(json.dumps(ctx, indent=2, default=str), _DIM)
            return True

        if cmd == ":snapshot":
            st = shell._super_terminal
            result = st.handlers.handle_snapshot({})
            _printc(result.get("message", ""), _GREEN if result.get("ok") else _YELLOW)
            return True

        if cmd == ":restore":
            st = shell._super_terminal
            result = st.handlers.handle_restore({})
            output = st.format_plan_output(result)
            _printc(output, _CYAN if result.get("ok") else _YELLOW)
            if result.get("needs_approval"):
                try:
                    answer = input(f"\n{_BOLD}Restore? [y/N]{_RESET} ").strip().lower()
                    if answer in ("y", "yes"):
                        from aniond_client import call
                        sid = result.get("snapshot_id")
                        resp = call("time_travel_restore", {"snapshot_id": sid}, timeout=30.0)
                        if resp.get("ok"):
                            _printc("Restored successfully.", _GREEN)
                        else:
                            _printc(f"Restore failed: {resp.get('error', '')}", _YELLOW)
                except Exception as e:
                    _printc(f"Error: {e}", _YELLOW)
            return True

        if cmd == ":status":
            st = shell._super_terminal
            thread = st.get_thread_label()
            suggs = st.get_suggestions()
            _printc(f"Enabled: {shell._phaseT_enabled}", _DIM)
            _printc(f"Thread: {thread or '(none)'}", _DIM)
            _printc(f"Suggestions: {len(suggs)}", _DIM)
            # Also invoke the status intent to show full info
            result = st.handlers.handle_status({})
            _printc(result.get("message", ""), _CYAN)
            return True

        if cmd == ":super" and len(parts) > 1:
            sub = parts[1]
            if sub == "off":
                shell._phaseT_enabled = False
                _printc("Super Terminal disabled", _DIM)
                return True
            if sub == "on":
                if not hasattr(shell, '_super_terminal'):
                    PhaseTMixin.apply(shell)
                else:
                    shell._phaseT_enabled = True
                _printc("Super Terminal enabled", _GREEN)
                return True
            if sub == "status":
                st = shell._super_terminal
                thread = st.get_thread_label()
                suggs = st.get_suggestions()
                _printc(f"Enabled: {shell._phaseT_enabled}", _DIM)
                _printc(f"Thread: {thread or '(none)'}", _DIM)
                _printc(f"Suggestions: {len(suggs)}", _DIM)
                return True

        return False


# ── HTTP Bridge Extension ──

def register_super_terminal_routes(bridge_state):
    """Register Phase T routes with the HTTP bridge.
    
    Call this from anion_http_bridge.py to add Super Terminal endpoints.
    """
    st = SuperTerminal()

    def handle_classify(payload: Dict) -> Dict:
        text = payload.get("text", "")
        intent, params = st.classify(text)
        return {"ok": True, "data": {"intent": intent, "params": params}}

    def handle_intent(payload: Dict) -> Dict:
        text = payload.get("text", "")
        intent, params = st.classify(text)
        if intent in (IntentType.SHELL, IntentType.GENERAL_NL):
            return {"ok": True, "data": {"intent": intent, "passthrough": True}}
        result = st.handle(intent, params)
        return {"ok": True, "data": result}

    def handle_suggestions(payload: Dict) -> Dict:
        suggs = st.get_suggestions()
        return {"ok": True, "data": {"suggestions": suggs}}

    def handle_context(payload: Dict) -> Dict:
        ctx = st.context.build_full_context()
        return {"ok": True, "data": ctx}

    def handle_thread(payload: Dict) -> Dict:
        thread = st.context.get_active_thread()
        return {"ok": True, "data": {"thread": thread}}

    return {
        "classify": handle_classify,
        "intent": handle_intent,
        "suggestions": handle_suggestions,
        "context": handle_context,
        "thread": handle_thread,
    }
