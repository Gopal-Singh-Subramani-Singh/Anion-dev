#!/usr/bin/env python3
"""
assistant/companion_orchestrator.py — Phase JΩ: Live Companion Orchestrator

The central orchestration layer for Anion's Live Companion.
This connects all Phase JΩ subsystems:

  Voice/Text Input
  → Live Companion Orchestrator
  → Context Resolver
  → Privacy Redactor
  → Semantic Thread Resolver
  → Request Router
  → Model Router (local/cloud)
  → Plan Builder
  → Approval
  → Execution
  → Memory + Continuity Update
  → Voice/UI Response

The assistant is NOT separate from Anion — it IS Anion's consciousness.
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from dataclasses import dataclass, field
from typing import Any

# Phase ARIA-ACTION
from .aria_actions import AriaActionEngine

# Phase ARIA-AGENTIC
from .aria_agentic import (
    AgenticBudget,
    AriaAgenticLoop,
    looks_like_action_request,
)
from .aria_notifier import build_default_notifier
from .aria_scheduler import AriaScheduler
from .avatar_integration import AvatarIntegration
from .live_voice import LiveVoiceSystem
from .model_router import ModelRoute, ModelRouter, ProviderClass
from .pinned_files import build_pinned_file_context
from .privacy_redactor import PrivacyRedactor, PrivacySettings
from .reminders import ReminderEngine
from .timers import TimerEngine
from .todos import TodoEngine
from .voice_dynamics import VoiceDynamicsEngine

logger = logging.getLogger("anion.companion")


_DESKTOP_VERB = {"Opened": "Opening", "Searched": "Searching", "Playing": "Playing"}


def _humanize_desktop(msg: str) -> str:
    """Turn site-router output like '[Opened]: Gmail' into 'Opening Gmail.'"""
    if not msg:
        return msg
    m = re.match(r"^\[(\w+)\]:\s*(.+)$", msg.strip())
    if not m:
        return msg
    tag, rest = m.group(1), m.group(2).strip()
    verb = _DESKTOP_VERB.get(tag)
    out = f"{verb} {rest}" if verb else rest
    return out if out.endswith((".", "!", "?")) else out + "."


def _clean_ansi(text: str) -> str:
    import re
    if not text:
        return ""
    # Strip ANSI escape codes
    ansi_escape = re.compile(r'\x1b\[[0-9;?]*[a-zA-Z]')
    return ansi_escape.sub('', text)


@dataclass
class CompanionMessage:
    """A message in the companion conversation stream."""
    id: str
    role: str  # "user", "assistant", "system"
    content: str
    timestamp: float = 0.0
    intent: str = ""
    model_used: str = ""
    provider: str = ""
    privacy_level: str = "local"
    thread_context: str = ""
    emotional_tone: str = "neutral"
    pinned_files: list[str] = field(default_factory=list)

    def __post_init__(self):
        if not self.timestamp:
            self.timestamp = time.time()
        self.content = _clean_ansi(self.content)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "role": self.role,
            "content": self.content,
            "timestamp": self.timestamp,
            "intent": self.intent,
            "model_used": self.model_used,
            "provider": self.provider,
            "privacy_level": self.privacy_level,
            "thread_context": self.thread_context,
            "emotional_tone": self.emotional_tone,
            "pinned_files": self.pinned_files,
        }


@dataclass
class CompanionSuggestion:
    """A contextual suggestion from the companion."""
    label: str
    action: str
    source: str  # "thread", "screen", "goal", "resource", "continuity", "error"
    confidence: float = 0.8
    icon: str = "→"

    def to_dict(self) -> dict[str, Any]:
        return {
            "label": self.label,
            "action": self.action,
            "source": self.source,
            "confidence": self.confidence,
            "icon": self.icon,
        }


@dataclass
class CompanionState:
    """Full companion state for the UI."""
    mode: str = "ambient"
    active_thread: str = ""
    active_goal: str = ""
    recent_continuity: str = ""
    conversation: list[CompanionMessage] = field(default_factory=list)
    suggestions: list[CompanionSuggestion] = field(default_factory=list)
    voice_state: dict[str, Any] = field(default_factory=dict)
    model_info: dict[str, Any] = field(default_factory=dict)
    privacy_settings: dict[str, Any] = field(default_factory=dict)
    is_streaming: bool = False
    cloud_health: dict[str, Any] = field(default_factory=dict)
    avatar_payload: dict[str, Any] = field(default_factory=dict)
    language_state: dict[str, Any] = field(default_factory=dict)
    games_state: dict[str, Any] = field(default_factory=dict)
    smart_hub_state: dict[str, Any] = field(default_factory=dict)
    pinned_files: list[str] = field(default_factory=list)
    # Phase ARIA-ACTION — visible everyday-action surface
    aria_state: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "active_thread": self.active_thread,
            "active_goal": self.active_goal,
            "recent_continuity": self.recent_continuity,
            "conversation": [m.to_dict() for m in self.conversation[-50:]],
            "suggestions": [s.to_dict() for s in self.suggestions[:3]],
            "voice_state": self.voice_state,
            "model_info": self.model_info,
            "privacy_settings": self.privacy_settings,
            "is_streaming": self.is_streaming,
            "cloud_health": self.cloud_health,
            "avatar_payload": self.avatar_payload,
            "language_state": self.language_state,
            "games_state": self.games_state,
            "smart_hub_state": self.smart_hub_state,
            "pinned_files": self.pinned_files,
            "aria_state": self.aria_state,
        }


class CompanionOrchestrator:
    """
    Central orchestrator for Anion's Live Companion.
    
    This is where all subsystems converge:
    - Voice system (TTS/STT, interruption, dictation)
    - Model routing (local/cloud, privacy-gated)
    - Context resolution (threads, goals, screen, memory)
    - Privacy redaction (always before cloud routing)
    - Dynamic suggestions (contextual, max 3)
    - Conversation continuity
    """

    def __init__(self, cloud_enabled: bool = True):
        self.voice = LiveVoiceSystem()
        self.model_router = ModelRouter(cloud_enabled=cloud_enabled)
        self.privacy = PrivacyRedactor()
        self.dynamics = VoiceDynamicsEngine()
        self.avatar_sys = AvatarIntegration()

        # Load any persisted privacy/cloud preference so user toggles
        # survive a daemon restart.
        self._privacy_path = os.path.expanduser("~/.anion/companion_privacy.json")
        self._load_privacy_settings()

        self.state = CompanionState()
        self.state.voice_state = self.voice.get_state()
        self.state.model_info = self.model_router.get_model_info()
        self.state.privacy_settings = self.privacy.settings.to_dict()

        # Conversation persistence
        self._history_dir = os.path.expanduser("~/.anion/companion_history")
        os.makedirs(self._history_dir, exist_ok=True)

        # Load or create conversation
        self._conversation: list[CompanionMessage] = []
        self._msg_counter = 0
        self._conversation_id = ""
        self._conversation_title = ""
        self._load_or_create_conversation()

        # ── Phase ARIA-ACTION wiring ──
        # Single shared engine instances so the scheduler watches the same
        # SQLite tables that user-issued reminders/timers write into.
        self._aria_reminders = ReminderEngine()
        self._aria_timers = TimerEngine()
        self._aria_todos = TodoEngine()
        self.aria_engine = AriaActionEngine(
            reminders=self._aria_reminders,
            timers=self._aria_timers,
            todos=self._aria_todos,
        )
        # The notifier is what turns scheduler events into a *visible* alert
        # (notify-send + sound + voice + UI event queue).
        try:
            from .aria_voice import AriaVoiceEngine

            self._aria_voice: Any | None = AriaVoiceEngine()
        except Exception as exc:  # pragma: no cover — voice optional
            logger.debug("aria voice unavailable: %s", exc)
            self._aria_voice = None
        self.aria_notifier = build_default_notifier(voice=self._aria_voice)
        self.aria_scheduler = AriaScheduler(
            reminders=self._aria_reminders,
            timers=self._aria_timers,
            on_event=self.aria_notifier,
            interval_seconds=2.0,
        )

        # TTS Streaming Worker
        import queue
        self._tts_queue = queue.Queue()
        self._tts_thread = threading.Thread(target=self._tts_worker, daemon=True)
        self._tts_thread.start()

        # Auto-start so timers/reminders set in this process actually fire.
        # Tests that don't want a background thread can call .stop().
        try:
            self.aria_scheduler.start()
        except Exception as exc:  # pragma: no cover — defensive
            logger.warning("aria scheduler failed to start: %s", exc)
        # Seed the visible state immediately so /api/companion/state
        # surfaces ARIA on first poll.
        # ── Phase ARIA-AGENTIC wiring ──
        # Hybrid dispatch: regex/deterministic layer claims simple
        # requests; the agentic loop only runs when (a) the regex
        # layer didn't claim, (b) the input looks like an action,
        # (c) the privacy gate is green, (d) cloud is reachable.
        try:
            self.aria_agentic = AriaAgenticLoop(
                action_engine=self.aria_engine,
                cloud_provider=self.model_router.cloud_provider,
                local_provider=getattr(self.model_router, "local_provider", None),
                privacy_redactor=self.privacy,
                cloud_health=self.model_router.check_cloud_health,
                pinned_provider=lambda: list(self.state.pinned_files),
                budget=AgenticBudget(),
            )
        except Exception as exc:  # pragma: no cover — defensive
            logger.debug("aria agentic init failed: %s", exc)
            self.aria_agentic = None
        self._aria_traces: list[dict[str, Any]] = []
        self._aria_traces_max = 25
        self.state.aria_state = self._build_aria_state()

    def _tts_worker(self):
        """Background worker to synthesize and play streamed sentences sequentially."""
        while True:
            text = self._tts_queue.get()
            if text is None:  # Shutdown signal
                break
            try:
                if self._aria_voice and text.strip():
                    self._aria_voice.speak(text)
            except Exception as e:
                logger.error(f"TTS streaming worker failed: {e}")
            finally:
                self._tts_queue.task_done()

    def _history_path(self, conv_id: str) -> str:
        import os
        return os.path.join(self._history_dir, f"{conv_id}.json")

    def _load_or_create_conversation(self):
        """Load the most recent conversation or create a new one."""
        import glob
        import os
        files = sorted(glob.glob(os.path.join(self._history_dir, "*.json")), key=os.path.getmtime, reverse=True)
        if files:
            try:
                with open(files[0]) as f:
                    data = json.load(f)
                self._conversation_id = data.get("id", "")
                self._conversation_title = data.get("title", "Untitled")
                msgs = data.get("messages", [])
                self._conversation = [
                    CompanionMessage(
                        id=m.get("id", f"msg-{i}"),
                        role=m.get("role", "user"),
                        content=m.get("content", ""),
                        timestamp=m.get("timestamp", 0),
                        intent=m.get("intent", ""),
                        model_used=m.get("model_used", ""),
                        provider=m.get("provider", ""),
                        privacy_level=m.get("privacy_level", "local"),
                        thread_context=m.get("thread_context", ""),
                        emotional_tone=m.get("emotional_tone", "neutral"),
                        pinned_files=m.get("pinned_files", []),
                    )
                    for i, m in enumerate(msgs)
                ]
                self._msg_counter = len(self._conversation)
                self.state.conversation = self._conversation
                logger.info(f"Loaded conversation '{self._conversation_title}' with {len(self._conversation)} messages")
                return
            except Exception as e:
                logger.warning(f"Failed to load conversation: {e}")
        self.new_conversation()

    def _save_conversation(self):
        """Persist the current conversation to disk."""
        if not self._conversation_id:
            return
        data = {
            "id": self._conversation_id,
            "title": self._conversation_title,
            "updated_at": time.time(),
            "messages": [m.to_dict() for m in self._conversation],
        }
        try:
            path = self._history_path(self._conversation_id)
            with open(path, "w") as f:
                json.dump(data, f, indent=2)
        except Exception as e:
            logger.error(f"Failed to save conversation: {e}")

    def new_conversation(self, title: str = "") -> str:
        """Start a new conversation."""
        import uuid
        self._conversation_id = str(uuid.uuid4())[:8]
        self._conversation_title = title or f"Chat {time.strftime('%b %d %H:%M')}"
        self._conversation = []
        self._msg_counter = 0
        self.state.conversation = self._conversation
        self._save_conversation()
        return self._conversation_id

    def load_conversation(self, conv_id: str) -> bool:
        """Load a specific conversation by ID."""
        path = self._history_path(conv_id)
        try:
            with open(path) as f:
                data = json.load(f)
            self._conversation_id = data.get("id", conv_id)
            self._conversation_title = data.get("title", "Untitled")
            msgs = data.get("messages", [])
            self._conversation = [
                CompanionMessage(
                    id=m.get("id", f"msg-{i}"),
                    role=m.get("role", "user"),
                    content=m.get("content", ""),
                    timestamp=m.get("timestamp", 0),
                    intent=m.get("intent", ""),
                    model_used=m.get("model_used", ""),
                    provider=m.get("provider", ""),
                    privacy_level=m.get("privacy_level", "local"),
                    thread_context=m.get("thread_context", ""),
                    emotional_tone=m.get("emotional_tone", "neutral"),
                    pinned_files=m.get("pinned_files", []),
                )
                for i, m in enumerate(msgs)
            ]
            self._msg_counter = len(self._conversation)
            self.state.conversation = self._conversation
            return True
        except Exception as e:
            logger.error(f"Failed to load conversation {conv_id}: {e}")
            return False

    def list_conversations(self) -> list[dict[str, Any]]:
        """List all saved conversations."""
        import glob
        import os
        result = []
        files = sorted(glob.glob(os.path.join(self._history_dir, "*.json")), key=os.path.getmtime, reverse=True)
        for f in files[:20]:
            try:
                with open(f) as fh:
                    data = json.load(fh)
                msg_count = len(data.get("messages", []))
                preview = ""
                msgs = data.get("messages", [])
                for m in msgs:
                    if m.get("role") == "user":
                        preview = m.get("content", "")[:80]
                        break
                result.append({
                    "id": data.get("id", ""),
                    "title": data.get("title", "Untitled"),
                    "updated_at": data.get("updated_at", 0),
                    "message_count": msg_count,
                    "preview": preview,
                })
            except Exception:
                continue
        return result

    def pin_file(self, path: str):
        """Pin a file for chat context."""
        import os
        if not path:
            return

        # 1. Clean browser fakepath
        if "fakepath" in path.lower():
            path = os.path.basename(path)

        resolved = path
        # 2. Check if absolute or relative exists
        if os.path.exists(path) and os.path.isfile(path):
            resolved = os.path.abspath(path)
        else:
            # 3. Check relative to workspace (~/anion)
            workspace = os.path.expanduser("~/anion")
            wpath = os.path.join(workspace, path)
            if os.path.exists(wpath) and os.path.isfile(wpath):
                resolved = os.path.abspath(wpath)
            else:
                # 4. Search recursively inside the workspace
                base = os.path.basename(path)
                found = False
                for root, dirs, files in os.walk(workspace):
                    if base in files:
                        resolved = os.path.abspath(os.path.join(root, base))
                        found = True
                        break

                if not found:
                    # 5. Check in common user directories directly
                    common_dirs = ["~/Downloads", "~/Documents", "~/Desktop", "~"]
                    for folder in common_dirs:
                        fpath = os.path.abspath(os.path.expanduser(os.path.join(folder, base)))
                        if os.path.exists(fpath) and os.path.isfile(fpath):
                            resolved = fpath
                            found = True
                            break

                if not found:
                    # 6. Search recursively inside ~/Downloads
                    downloads = os.path.expanduser("~/Downloads")
                    if os.path.exists(downloads):
                        for root, dirs, files in os.walk(downloads):
                            if base in files:
                                resolved = os.path.abspath(os.path.join(root, base))
                                found = True
                                break

                if not found:
                    resolved = os.path.abspath(path)

        if resolved not in self.state.pinned_files:
            self.state.pinned_files.append(resolved)

    def unpin_file(self, path: str):
        """Unpin a file."""
        if path in self.state.pinned_files:
            self.state.pinned_files.remove(path)

    def list_pinned_files(self) -> list[str]:
        return self.state.pinned_files

    def process_input(self, text: str, context: dict[str, Any] | None = None) -> dict[str, Any]:
        """
        Process a user input through the full companion pipeline.
        
        Flow:
          Input → Context Resolution → Privacy Redaction → Model Routing
          → Inference → Response Composition → Memory Update → UI/Voice Output
        """
        context = context or {}
        self._msg_counter += 1

        # 1. Record user message
        user_msg = CompanionMessage(
            id=f"msg-{self._msg_counter}",
            role="user",
            content=text,
            thread_context=context.get("active_thread", ""),
            pinned_files=list(self.state.pinned_files),
        )
        self._conversation.append(user_msg)

        # Check for avatar-specific commands first
        avatar_resp = self.avatar_sys.process_avatar_command(text, context)
        if avatar_resp.get("handled"):
            self._msg_counter += 1
            assistant_msg = CompanionMessage(
                id=f"msg-{self._msg_counter}",
                role="assistant",
                content=avatar_resp.get("response", ""),
                intent=avatar_resp.get("action", ""),
                thread_context=context.get("active_thread", ""),
            )
            self._conversation.append(assistant_msg)
            self.state.conversation = self._conversation
            self._sync_avatar_state(context)
            self._save_conversation()
            return {
                "response": assistant_msg.content,
                "message": assistant_msg.to_dict(),
                "route": None,
                "suggestions": [],
                "state": self.state.to_dict(),
                "action": avatar_resp.get("action", "")
            }

        # ── Phase ARIA-ACTION dispatch ──
        # Try the deterministic action layer BEFORE invoking the LLM. If
        # ARIA actually handled the request (timer/reminder/todo/weather/
        # browser/app), short-circuit with the structured response — that
        # guarantees the user's "set a 5 minute timer" actually creates a
        # row in the timers table that the scheduler then ticks.
        aria_handled = self._try_aria_action(text, context)
        if aria_handled is not None:
            return aria_handled

        # 2. Classify intent
        intent = self._classify_intent(text, context)

        # 3. Route to model
        cloud_allowed = self.privacy.is_query_safe_for_cloud(text)
        route = self.model_router.route(intent, cloud_allowed=cloud_allowed)

        # Implicit execution for simple desktop intents
        if intent in ("desktop_action", "tool_execution"):
            execution_output = self._execute_desktop_action(text)
            if execution_output:
                existing_pack = context.get("db_context_pack", "")
                context["db_context_pack"] = f"{existing_pack}\n\n--- Action Execution Result ---\n{execution_output}"

        # 4. Prepare context for inference
        if self.state.pinned_files:
            context["pinned_files_context"] = build_pinned_file_context(text, self.state.pinned_files)
            self.state.pinned_files = []

        if route.provider == ProviderClass.OLLAMA_CLOUD:
            # Redact before sending to cloud
            redaction = self.privacy.redact_for_cloud(context)
            if not redaction.is_safe_for_cloud:
                # Fall back to local
                route = ModelRoute(
                    model=self.model_router.routing.get("local_fallback", "llama3.2:3b"),
                    provider=ProviderClass.LOCAL_OLLAMA,
                    reason="Cloud routing blocked by privacy gate",
                    privacy_level="local",
                )
            inference_context = redaction.redacted_text
        else:
            inference_context = json.dumps(context, default=str)

        # 5. Run inference (via Ollama)
        response_text = self._run_inference(route, context, user_text=text)

        # 6. Compose response
        self._msg_counter += 1
        assistant_msg = CompanionMessage(
            id=f"msg-{self._msg_counter}",
            role="assistant",
            content=response_text,
            intent=intent,
            model_used=route.model,
            provider=route.provider.value,
            privacy_level=route.privacy_level,
            thread_context=context.get("active_thread", ""),
        )
        self._conversation.append(assistant_msg)

        # 7. Generate contextual suggestions
        suggestions = self._generate_suggestions(context, intent)

        # 8. Update state
        self.state.conversation = self._conversation
        self.state.suggestions = suggestions
        self.state.mode = "active"
        self.state.active_thread = context.get("active_thread", "")
        self.state.active_goal = context.get("active_goal", "")
        self._sync_avatar_state(context)

        # 9. Auto-title and persist
        if len(self._conversation) <= 2:
            self._conversation_title = text[:50]
        self._save_conversation()

        # Update Smart Hub interests based on activity
        self.avatar_sys.smart_hub.update_interests_from_activity(context)

        return {
            "response": response_text,
            "message": assistant_msg.to_dict(),
            "route": route.to_dict(),
            "suggestions": [s.to_dict() for s in suggestions],
            "state": self.state.to_dict(),
        }

    def _sync_avatar_state(self, context: dict[str, Any] = None):
        if context:
            self.avatar_sys.state_engine.update_context(context)
        self.state.avatar_payload = self.avatar_sys.state_engine.get_visual_payload()
        self.state.language_state = self.avatar_sys.language_engine.get_state()
        self.state.games_state = {
            "active_session": self.avatar_sys.games_engine.get_session(),
            "available": self.avatar_sys.games_engine.list_games(),
        }
        self.state.smart_hub_state = self.avatar_sys.smart_hub.get_state()

    def stream_input(self, text: str, context: dict[str, Any] | None = None):
        """
        Stream a response for the given input.
        Yields text chunks for real-time UI rendering.
        """
        context = context or {}
        self._msg_counter += 1

        intent = self._classify_intent(text, context)
        cloud_allowed = self.privacy.is_query_safe_for_cloud(text)
        route = self.model_router.route(intent, cloud_allowed=cloud_allowed)

        # Phase ARIA-ACTION — let the action layer claim this turn before
        # we stream from the LLM. If ARIA handled it, yield the message
        # text once and stop.
        aria_handled = self._try_aria_action(text, context)
        if aria_handled is not None:
            self.state.is_streaming = False
            yield aria_handled.get("response", "")
            return

        # Implicit execution for simple desktop intents
        if intent in ("desktop_action", "tool_execution"):
            execution_output = self._execute_desktop_action(text)
            if execution_output:
                existing_pack = context.get("db_context_pack", "")
                context["db_context_pack"] = f"{existing_pack}\n\n--- Action Execution Result ---\n{execution_output}"

        # 1. Record user message
        user_msg = CompanionMessage(
            id=f"msg-{self._msg_counter}",
            role="user",
            content=text,
            thread_context=context.get("active_thread", ""),
            pinned_files=list(self.state.pinned_files),
        )
        self._conversation.append(user_msg)

        # Prepare context
        if self.state.pinned_files:
            context["pinned_files_context"] = build_pinned_file_context(text, self.state.pinned_files)
            self.state.pinned_files = []

        if route.provider == ProviderClass.OLLAMA_CLOUD:
            redaction = self.privacy.redact_for_cloud(context)
            if not redaction.is_safe_for_cloud:
                route = ModelRoute(
                    model=self.model_router.routing.get("local_fallback", "llama3.2:3b"),
                    provider=ProviderClass.LOCAL_OLLAMA,
                    reason="Fallback due to privacy",
                    privacy_level="local",
                )

        self.state.is_streaming = True

        try:
            # Build prompt
            system_prompt = self._build_system_prompt(context, user_text=text)
            full_prompt = self._build_conversation_prompt()

            if route.provider == ProviderClass.OLLAMA_CLOUD:
                provider = self.model_router.cloud_provider
            else:
                provider = self.model_router.local_provider

            response_text = ""

            # NOTE: TTS is NOT triggered here during streaming.
            # The frontend (useAriaConversation.ts) calls /api/companion/speak
            # after the stream completes. Doing TTS here as well would cause
            # double audio playback.

            try:
                for chunk in provider.stream(full_prompt, system=system_prompt, model=route.model):
                    response_text += chunk
                    yield chunk
            except Exception as e:
                logger.error(f"Streaming failed: {e}")
                if route.provider == ProviderClass.OLLAMA_CLOUD and getattr(self.model_router, "local_provider", None):
                    yield "\n\n*(Cloud unavailable. Falling back to local...)*\n\n"
                    # Swap route and provider to local fallback
                    provider = self.model_router.local_provider
                    route.provider = ProviderClass.LOCAL_OLLAMA
                    route.model = provider.model
                    route.reason = f"Fallback due to cloud stream failure: {e}"
                    route.privacy_level = "local"
                    try:
                        for chunk in provider.stream(full_prompt, system=system_prompt, model=route.model):
                            response_text += chunk
                            yield chunk
                    except Exception as local_e:
                        logger.error(f"Local fallback streaming failed: {local_e}")
                        yield f" [Local Fallback Error: {local_e}]"
                else:
                    yield f" [Error: {e}]"

            # 6. Compose response
            self._msg_counter += 1
            assistant_msg = CompanionMessage(
                id=f"msg-{self._msg_counter}",
                role="assistant",
                content=response_text,
                intent=intent,
                model_used=route.model,
                provider=route.provider.value,
                privacy_level=route.privacy_level,
                thread_context=context.get("active_thread", ""),
            )
            self._conversation.append(assistant_msg)

            # Update state
            self.state.conversation = self._conversation
            self.state.mode = "active"
            self.state.active_thread = context.get("active_thread", "")
            self.state.active_goal = context.get("active_goal", "")
        finally:
            self.state.is_streaming = False
            # Auto-title and persist
            if len(self._conversation) <= 2:
                self._conversation_title = text[:50]
            self._save_conversation()

    # ── Phase ARIA-ACTION helpers ─────────────────────────────────────

    def _try_aria_action(
        self,
        text: str,
        context: dict[str, Any],
    ) -> dict[str, Any] | None:
        """Run ARIA's action engine. Returns a process_input-shaped result
        dict if the input was claimed (timer/reminder/todo/etc.), or
        ``None`` if it should fall through to the LLM.

        The structured action result is used directly as the assistant
        message — no model inference is required for these turns, which
        is why "set a 5 minute timer" now actually creates a real row.
        """
        try:
            action = self.aria_engine.classify_action(text or "", context or {})
        except Exception as exc:
            logger.debug("aria classify failed: %s", exc)
            return None

        kind = action.get("action_type") or action.get("kind")
        # "chat" / unclassified inputs fall through to the agentic loop
        # (when applicable) and ultimately to the LLM.
        if kind in (None, "chat", ""):
            return self._try_aria_agentic(text, context)

        try:
            if action.get("risk") == "low" and not action.get("requires_approval"):
                result = self.aria_engine.execute_low_risk(action)
            else:
                result = self.aria_engine.build_plan_for_risky(action)
        except Exception as exc:
            logger.warning("aria execute failed: %s", exc)
            return None

        if not result.get("handled"):
            return None

        # Speak the assistant's reply when voice is enabled. Best-effort —
        # missing TTS shouldn't break the chat round-trip.
        try:
            if self._aria_voice and result.get("message"):
                intent_type = (
                    "warning"
                    if result.get("requires_approval")
                    else result.get("action_type", "command")
                )
                self._aria_voice.speak(
                    result["message"],
                    context={"intent_type": intent_type},
                )
        except Exception as exc:  # pragma: no cover — defensive
            logger.debug("aria voice on action reply failed: %s", exc)

        # Append assistant message to the conversation.
        self._msg_counter += 1
        assistant_msg = CompanionMessage(
            id=f"msg-{self._msg_counter}",
            role="assistant",
            content=result.get("message", ""),
            intent=f"aria_{result.get('action_type', 'action')}",
            thread_context=context.get("active_thread", ""),
        )
        self._conversation.append(assistant_msg)
        self.state.conversation = self._conversation
        self.state.aria_state = self._build_aria_state()
        self._save_conversation()

        return {
            "response": result.get("message", ""),
            "message": assistant_msg.to_dict(),
            "route": None,
            "suggestions": [],
            "state": self.state.to_dict(),
            "action": {
                "type": result.get("action_type", ""),
                "risk": result.get("risk", "low"),
                "ok": bool(result.get("ok", True)),
                "requires_approval": bool(result.get("requires_approval", False)),
                "metadata": result.get("metadata", {}),
                "source_engine": result.get("source_engine", ""),
                "truth": result.get("truth", "real"),
            },
        }

    def _try_aria_agentic(
        self,
        text: str,
        context: dict[str, Any],
    ) -> dict[str, Any] | None:
        """Hybrid agentic fallback. Only runs when the deterministic
        regex layer didn't claim the input AND every safety+privacy
        precondition is green. Returns the same process_input-shaped
        dict so process_input can short-circuit; returns ``None`` if
        the agentic path is not appropriate (so the LLM-as-chat path
        runs unchanged).

        Hard preconditions (all must be true):

        1. Loop is built (``self.aria_agentic`` is not None).
        2. Input contains an action verb (cheap regex on the text).
        3. Either the cloud is reachable OR a local provider is
           configured. If neither, fall through to the chat path.

        The privacy gate inside :meth:`AriaAgenticLoop.run` then picks
        the right route (cloud for cloud-safe input, local otherwise).
        """
        if not self.aria_agentic:
            return None
        if not looks_like_action_request(text):
            return None
        cloud_reachable = False
        try:
            health = self.model_router.check_cloud_health() or {}
            cloud_reachable = bool(health.get("reachable"))
        except Exception:
            cloud_reachable = False
        local_available = getattr(self.aria_agentic, "local", None) is not None
        if not (cloud_reachable or local_available):
            return None

        recent_history = []
        # Extract last 10 messages, skipping the very last one (which is the current user_text)
        for msg in self._conversation[-11:-1]:
            recent_history.append({"role": msg.role, "content": msg.content})
        context["recent_history"] = recent_history

        try:
            result = self.aria_agentic.run(text, context)
        except Exception as exc:  # pragma: no cover — defensive
            logger.warning("aria agentic run crashed: %s", exc)
            return None
        if not result.get("handled"):
            return None

        # The agentic loop always reports handled=True, even when none of its
        # tools fit (it just says "I couldn't complete that"). When it didn't
        # actually succeed, fall back to the deterministic desktop/site router
        # so the large set of service actions it lacks tools for — compose
        # email, create calendar event, directions, translate, open a site
        # with a query, … — still execute and surface in the UI.
        if not result.get("ok"):
            try:
                desktop = self._execute_desktop_action(text)
            except Exception as exc:  # pragma: no cover — defensive
                logger.warning("desktop fallback failed: %s", exc)
                desktop = None
            if desktop:
                nice = _humanize_desktop(desktop)
                self._msg_counter += 1
                desktop_msg = CompanionMessage(
                    id=f"msg-{self._msg_counter}",
                    role="assistant",
                    content=nice,
                    intent="desktop_action",
                    thread_context=context.get("active_thread", ""),
                )
                self._conversation.append(desktop_msg)
                self.state.conversation = self._conversation
                self.state.aria_state = self._build_aria_state()
                self._save_conversation()
                return {
                    "response": nice,
                    "message": desktop_msg.to_dict(),
                    "route": None,
                    "suggestions": [],
                    "state": self.state.to_dict(),
                    "action": {
                        "type": "desktop_action",
                        "risk": "low",
                        "ok": True,
                        "requires_approval": False,
                        "metadata": {},
                        "source_engine": "desktop_router",
                        "truth": "real",
                    },
                }

        # Persist trace in a small ring buffer for the HTTP bridge.
        trace = result.get("trace") or {}
        if trace:
            self._aria_traces.append(trace)
            if len(self._aria_traces) > self._aria_traces_max:
                self._aria_traces = self._aria_traces[-self._aria_traces_max :]

        # Speak the final message via ARIA voice (best-effort).
        try:
            if self._aria_voice and result.get("message"):
                self._aria_voice.speak(
                    result["message"],
                    context={"intent_type": "command"},
                )
        except Exception:
            pass

        # Append assistant message to the conversation.
        self._msg_counter += 1
        assistant_msg = CompanionMessage(
            id=f"msg-{self._msg_counter}",
            role="assistant",
            content=result.get("message", ""),
            intent="aria_agentic",
            thread_context=context.get("active_thread", ""),
        )
        self._conversation.append(assistant_msg)
        self.state.conversation = self._conversation
        self.state.aria_state = self._build_aria_state()
        self._save_conversation()

        return {
            "response": result.get("message", ""),
            "message": assistant_msg.to_dict(),
            "route": None,
            "suggestions": [],
            "state": self.state.to_dict(),
            "action": {
                "type": "agentic",
                "risk": result.get("risk", "low"),
                "ok": bool(result.get("ok", False)),
                "requires_approval": bool(result.get("requires_approval", False)),
                "metadata": result.get("metadata", {}),
                "trace_run_id": trace.get("run_id", ""),
                "source_engine": "aria_agentic",
                "truth": "real",
            },
        }

    def recent_aria_traces(self, limit: int = 10) -> list[dict[str, Any]]:
        """Return a copy of the most-recent agentic traces."""
        return list(self._aria_traces[-max(1, min(int(limit), self._aria_traces_max)) :])

    def _build_aria_state(self) -> dict[str, Any]:
        """Snapshot of the action layer for the UI / state endpoint."""
        try:
            timers = self._aria_timers.list_timers(status="running")
        except Exception:
            timers = []
        try:
            reminders = self._aria_reminders.list_reminders(status="pending")
        except Exception:
            reminders = []
        try:
            todos = self._aria_todos.list({"status": "open"})
        except Exception:
            todos = []
        return {
            "timers": timers,
            "reminders": reminders,
            "todos": todos[:20],
            "recent_events": self.aria_notifier.recent_events(limit=10),
            "scheduler_running": bool(self.aria_scheduler.running),
            "stats": self.aria_notifier.stats,
            "agentic_traces_recent": len(self._aria_traces),
            "source_engine": "aria_action",
            "truth": "real",
        }

    def get_aria_state(self) -> dict[str, Any]:
        """Public read of the current ARIA action surface."""
        snapshot = self._build_aria_state()
        self.state.aria_state = snapshot
        return snapshot

    def pop_aria_events(self, limit: int = 20) -> list[dict[str, Any]]:
        """Return-and-clear the queued visible events (for UI polling)."""
        return self.aria_notifier.pop_events(limit=limit)

    def cancel_timer(self, timer_id: str) -> dict[str, Any]:
        return self._aria_timers.cancel_timer(timer_id)

    def cancel_reminder(self, reminder_id: str) -> dict[str, Any]:
        return self._aria_reminders.cancel_reminder(reminder_id)

    def shutdown(self) -> None:
        """Stop the scheduler thread cleanly (used by tests / daemon stop)."""
        try:
            self.aria_scheduler.stop()
        except Exception:
            pass

    # ── End ARIA-ACTION helpers ───────────────────────────────────────

    def _execute_desktop_action(self, text: str) -> str | None:
        """Execute desktop actions using fast deterministic pattern matching.
        
        We do NOT use an LLM here because Ollama can only serve one model
        at a time. While the cloud model streams the response, a local model
        call would block/timeout. Instead we use regex to extract intent
        and parameters, then execute directly.
        """
        import os
        import re
        import subprocess
        import urllib.parse

        t = text.lower().strip()

        def _get_git_github_url() -> str:
            """Get the user's GitHub repo URL from git remote."""
            try:
                result = subprocess.run(
                    ["git", "remote", "get-url", "origin"],
                    capture_output=True, text=True, timeout=3,
                    cwd=os.path.expanduser("~/anion")
                )
                remote = result.stdout.strip()
                # git@github.com:User/Repo.git -> https://github.com/User/Repo
                m = re.match(r"git@github\.com:(.+?)(?:\.git)?$", remote)
                if m:
                    return f"https://github.com/{m.group(1)}"
                m = re.match(r"https://github\.com/(.+?)(?:\.git)?$", remote)
                if m:
                    return f"https://github.com/{m.group(1)}"
            except Exception:
                pass
            return "https://github.com"

        def _yt_first_video_url(query: str) -> str:
            """Scrape YouTube search to find the actual first video ID and auto-play it.

            Delegates to BrowserActionEngine.play_media() so this code path
            and the aria_actions regex tier share one implementation. Returns
            the URL that was opened (auto-play if the scrape worked, search
            results otherwise).
            """
            try:
                res = self.aria_engine.browser.play_media(query, platform="youtube")
                return res.get("url") or (
                    f"https://www.youtube.com/results?search_query={urllib.parse.quote(query)}"
                )
            except Exception as e:
                logger.warning(f"YouTube play_media failed: {e}")
                return f"https://www.youtube.com/results?search_query={urllib.parse.quote(query)}"

        # ── YouTube / music / play ──
        m = re.search(r"(?:play|watch|listen to|put on)\s+(.+?)(?:\s+on\s+(?:youtube|spotify))?$", t)
        if m or "youtube" in t:
            if m:
                query = m.group(1).strip()
            else:
                query = re.sub(r".*youtube\s*", "", t).strip()
                if not query:
                    query = re.sub(r"(open|search|find|on|youtube|video|play|watch)\s*", "", t).strip()
            if query:
                # play_media() opens the URL itself, so we don't xdg-open again
                # (that would launch two tabs).
                self.aria_engine.browser.play_media(query, platform="youtube")
                return f"[Playing]: '{query}' on YouTube Music"
            else:
                subprocess.Popen(
                    ["xdg-open", "https://www.youtube.com/"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                return "[Opened]: YouTube"

        # ── GitHub — personal repo awareness ──
        if "github" in t:
            repo_url = _get_git_github_url()
            github_base = re.sub(r"/[^/]+$", "", repo_url)  # Get user profile URL

            if any(kw in t for kw in ("my repo", "my repository", "my project", "anion repo", "anion project")):
                subprocess.Popen(["xdg-open", repo_url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                return f"[Opened]: Your repo at {repo_url}"
            elif "star" in t:
                stars_url = f"{repo_url}/stargazers"
                subprocess.Popen(["xdg-open", stars_url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                return f"[Opened]: Stargazers at {stars_url}"
            elif "issue" in t:
                issues_url = f"{repo_url}/issues"
                subprocess.Popen(["xdg-open", issues_url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                return f"[Opened]: Issues at {issues_url}"
            elif "pull" in t or "pr" in t:
                pr_url = f"{repo_url}/pulls"
                subprocess.Popen(["xdg-open", pr_url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                return f"[Opened]: Pull requests at {pr_url}"
            elif "profile" in t or "my github" in t:
                subprocess.Popen(["xdg-open", github_base], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                return f"[Opened]: Your GitHub profile at {github_base}"
            elif "action" in t:
                actions_url = f"{repo_url}/actions"
                subprocess.Popen(["xdg-open", actions_url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                return f"[Opened]: Actions at {actions_url}"
            else:
                subprocess.Popen(["xdg-open", repo_url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                return f"[Opened]: {repo_url}"

        # ── Smart Site Router — deep-link aware ──
        def _open(url, label=""):
            subprocess.Popen(["xdg-open", url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return f"[Opened]: {label or url}"

        # --- Google Services ---
        if "calendar" in t or "schedule" in t or "event" in t:
            if any(kw in t for kw in ("create", "add", "new", "make", "schedule")):
                # Extract event title
                ev = re.sub(r"(create|add|new|make|schedule)\s+(an?\s+)?(event|meeting|reminder|calendar)\s*(called|named|for|about|:)?\s*", "", t).strip()
                if ev:
                    return _open(f"https://calendar.google.com/calendar/r/eventedit?text={urllib.parse.quote(ev)}", f"Creating calendar event: {ev}")
                return _open("https://calendar.google.com/calendar/r/eventedit", "New calendar event")
            return _open("https://calendar.google.com", "Google Calendar")

        if "gmail" in t or "email" in t or "mail" in t:
            if any(kw in t for kw in ("compose", "write", "send", "new", "draft")):
                to = ""
                m = re.search(r"to\s+(\S+@\S+)", t)
                if m:
                    to = m.group(1)
                return _open(f"https://mail.google.com/mail/?view=cm&to={urllib.parse.quote(to)}", f"Composing email{' to ' + to if to else ''}")
            if "inbox" in t:
                return _open("https://mail.google.com/mail/#inbox", "Gmail Inbox")
            return _open("https://mail.google.com", "Gmail")

        if "map" in t or "direction" in t or "navigate" in t:
            m = re.search(r"(?:map|direction|navigate|go)\s+(?:to|for|of)?\s*(.+)", t)
            if m:
                q = m.group(1).strip()
                if "direction" in t or "navigate" in t:
                    return _open(f"https://www.google.com/maps/dir//{urllib.parse.quote(q)}", f"Directions to {q}")
                return _open(f"https://www.google.com/maps/search/{urllib.parse.quote(q)}", f"Maps: {q}")
            return _open("https://www.google.com/maps", "Google Maps")

        if "translate" in t:
            m = re.search(r"translate\s+(.+?)(?:\s+(?:to|into)\s+(\w+))?$", t)
            if m:
                text_to_translate = m.group(1).strip()
                lang = m.group(2) or "en"
                lang_codes = {"french": "fr", "spanish": "es", "german": "de", "hindi": "hi",
                              "japanese": "ja", "chinese": "zh", "korean": "ko", "arabic": "ar",
                              "portuguese": "pt", "russian": "ru", "italian": "it", "dutch": "nl"}
                tl = lang_codes.get(lang.lower(), lang[:2])
                return _open(f"https://translate.google.com/?sl=auto&tl={tl}&text={urllib.parse.quote(text_to_translate)}", f"Translating to {lang}")
            return _open("https://translate.google.com", "Google Translate")

        if "drive" in t:
            return _open("https://drive.google.com", "Google Drive")

        if "docs" in t or "document" in t and "google" in t:
            if "new" in t or "create" in t:
                return _open("https://docs.google.com/document/create", "New Google Doc")
            return _open("https://docs.google.com", "Google Docs")

        if "sheet" in t or "spreadsheet" in t:
            if "new" in t or "create" in t:
                return _open("https://docs.google.com/spreadsheets/create", "New Google Sheet")
            return _open("https://docs.google.com/spreadsheets", "Google Sheets")

        if "slide" in t or "presentation" in t:
            if "new" in t or "create" in t:
                return _open("https://docs.google.com/presentation/create", "New Google Slides")
            return _open("https://docs.google.com/presentation", "Google Slides")

        if "photo" in t and "google" in t:
            return _open("https://photos.google.com", "Google Photos")

        if "keep" in t and ("note" in t or "google" in t):
            return _open("https://keep.google.com", "Google Keep")

        # --- Social Media ---
        if "reddit" in t:
            m = re.search(r"(?:r/|subreddit\s+)(\w+)", t)
            if m:
                return _open(f"https://reddit.com/r/{m.group(1)}", f"r/{m.group(1)}")
            return _open("https://reddit.com", "Reddit")

        if "twitter" in t or "tweet" in t or "x.com" in t:
            if "compose" in t or "write" in t or "post" in t or "tweet" in t:
                return _open("https://twitter.com/compose/tweet", "Compose Tweet")
            if "notification" in t:
                return _open("https://twitter.com/notifications", "Twitter Notifications")
            m = re.search(r"@(\w+)", t)
            if m:
                return _open(f"https://twitter.com/{m.group(1)}", f"@{m.group(1)} on Twitter")
            return _open("https://twitter.com", "Twitter/X")

        if "linkedin" in t:
            if "job" in t:
                return _open("https://www.linkedin.com/jobs/", "LinkedIn Jobs")
            if "message" in t:
                return _open("https://www.linkedin.com/messaging/", "LinkedIn Messages")
            if "notification" in t:
                return _open("https://www.linkedin.com/notifications/", "LinkedIn Notifications")
            return _open("https://linkedin.com", "LinkedIn")

        if "instagram" in t:
            return _open("https://www.instagram.com", "Instagram")

        if "whatsapp" in t:
            return _open("https://web.whatsapp.com", "WhatsApp Web")

        if "discord" in t:
            return _open("https://discord.com/channels/@me", "Discord")

        if "telegram" in t:
            return _open("https://web.telegram.org", "Telegram Web")

        # --- Dev / Productivity ---
        if "stackoverflow" in t or "stack overflow" in t:
            m = re.search(r"(?:stackoverflow|stack overflow)\s+(.+)", t)
            if m:
                q = m.group(1).strip()
                return _open(f"https://stackoverflow.com/search?q={urllib.parse.quote(q)}", f"StackOverflow: {q}")
            return _open("https://stackoverflow.com", "StackOverflow")

        if "chatgpt" in t:
            return _open("https://chat.openai.com", "ChatGPT")
        if "claude" in t:
            return _open("https://claude.ai", "Claude")
        if "notion" in t:
            return _open("https://notion.so", "Notion")
        if "figma" in t:
            return _open("https://figma.com", "Figma")
        if "trello" in t:
            return _open("https://trello.com", "Trello")
        if "jira" in t:
            return _open("https://jira.atlassian.com", "Jira")
        if "vercel" in t:
            return _open("https://vercel.com/dashboard", "Vercel Dashboard")
        if "npm" in t:
            m = re.search(r"npm\s+(?:package\s+)?(\S+)", t)
            if m:
                return _open(f"https://www.npmjs.com/package/{m.group(1)}", f"npm: {m.group(1)}")
            return _open("https://www.npmjs.com", "npm")
        if "pypi" in t or "pip" in t:
            m = re.search(r"(?:pypi|pip)\s+(?:package\s+)?(\S+)", t)
            if m:
                return _open(f"https://pypi.org/project/{m.group(1)}/", f"PyPI: {m.group(1)}")
            return _open("https://pypi.org", "PyPI")

        # --- Entertainment ---
        if "spotify" in t:
            m = re.search(r"spotify\s+(.+)", t)
            if m:
                q = m.group(1).strip()
                return _open(f"https://open.spotify.com/search/{urllib.parse.quote(q)}", f"Spotify: {q}")
            return _open("https://open.spotify.com", "Spotify")

        if "netflix" in t:
            m = re.search(r"netflix\s+(.+)", t)
            if m:
                q = m.group(1).strip()
                return _open(f"https://www.netflix.com/search?q={urllib.parse.quote(q)}", f"Netflix: {q}")
            return _open("https://netflix.com", "Netflix")

        if "twitch" in t:
            m = re.search(r"twitch\s+(\w+)", t)
            if m:
                return _open(f"https://www.twitch.tv/{m.group(1)}", f"Twitch: {m.group(1)}")
            return _open("https://www.twitch.tv", "Twitch")

        # --- Shopping / Finance ---
        if "amazon" in t:
            m = re.search(r"amazon\s+(.+)", t)
            if m:
                q = m.group(1).strip()
                return _open(f"https://www.amazon.com/s?k={urllib.parse.quote(q)}", f"Amazon: {q}")
            return _open("https://amazon.com", "Amazon")

        if "flipkart" in t:
            m = re.search(r"flipkart\s+(.+)", t)
            if m:
                q = m.group(1).strip()
                return _open(f"https://www.flipkart.com/search?q={urllib.parse.quote(q)}", f"Flipkart: {q}")
            return _open("https://www.flipkart.com", "Flipkart")

        # --- Reference ---
        if "wikipedia" in t or "wiki" in t:
            m = re.search(r"(?:wikipedia|wiki)\s+(?:about\s+)?(.+)", t)
            if m:
                q = m.group(1).strip()
                return _open(f"https://en.wikipedia.org/wiki/{urllib.parse.quote(q.replace(' ', '_'))}", f"Wikipedia: {q}")
            return _open("https://en.wikipedia.org", "Wikipedia")

        # --- Weather ---
        if "weather" in t:
            m = re.search(r"weather\s+(?:in\s+|for\s+|at\s+)?(.+)", t)
            if m:
                loc = m.group(1).strip()
                return _open(f"https://www.google.com/search?q=weather+{urllib.parse.quote(loc)}", f"Weather in {loc}")
            return _open("https://www.google.com/search?q=weather", "Weather")

        # --- Google search (catch-all for "search X" / "google X") ──
        m = re.search(r"(?:search|google|look up)\s+(?:for\s+)?(.+)", t)
        if m:
            query = m.group(1).strip()
            url = f"https://www.google.com/search?q={urllib.parse.quote(query)}"
            subprocess.Popen(["xdg-open", url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return f"[Searched]: Google for '{query}'"
        # ── Open URL directly ──
        url_m = re.search(r"(https?://\S+)", t)
        if url_m:
            return _open(url_m.group(1))

        # ── Open folders ──
        folder_map = {
            "download": "~/Downloads",
            "desktop": "~/Desktop",
            "picture": "~/Pictures",
            "image": "~/Pictures",
            "music": "~/Music",
            "video": "~/Videos",
        }
        for name, path in folder_map.items():
            if name in t:
                full = os.path.expanduser(path)
                subprocess.Popen(["xdg-open", full], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                return f"[Opened]: {full}"

        # ── Open desktop apps ──
        if "terminal" in t or "console" in t:
            subprocess.Popen(["gnome-terminal"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return "[Opened]: Terminal"
        if "file manager" in t or "nautilus" in t:
            subprocess.Popen(["nautilus", os.path.expanduser("~")], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return "[Opened]: File Manager"
        if "vscode" in t or "editor" in t:
            subprocess.Popen(["code", "."], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return "[Opened]: VS Code"
        if "setting" in t:
            subprocess.Popen(["gnome-control-center"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return "[Opened]: System Settings"
        if "calculator" in t:
            subprocess.Popen(["gnome-calculator"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return "[Opened]: Calculator"

        # ── Generic open ──
        m = re.search(r"open\s+(.+)", t)
        if m:
            target = m.group(1).strip()
            # Try as URL
            if "." in target and " " not in target:
                url = f"https://{target}" if not target.startswith("http") else target
                subprocess.Popen(["xdg-open", url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                return f"[Opened]: {url}"
            # Try as path
            expanded = os.path.expanduser(target)
            if os.path.exists(expanded):
                subprocess.Popen(["xdg-open", expanded], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                return f"[Opened]: {expanded}"

        logger.warning(f"No deterministic action matched for: {text}")
        return None

    def get_companion_state(self, context: dict[str, Any] | None = None) -> dict[str, Any]:
        """Get the full companion state for UI rendering."""
        context = context or {}

        # Refresh suggestions
        self.state.suggestions = self._generate_suggestions(context)
        self.state.voice_state = self.voice.get_state()
        self.state.active_thread = context.get("active_thread", "")
        self.state.active_goal = context.get("active_goal", "")
        self.state.recent_continuity = context.get("recent_continuity", "")

        return self.state.to_dict()

    def get_cloud_health(self) -> dict[str, Any]:
        """Check cloud model health."""
        return self.model_router.check_cloud_health()

    def update_privacy_settings(self, settings: dict[str, Any]) -> dict[str, Any]:
        """Update privacy settings.

        ``cloud_enabled`` is special: it must also flip the model router's
        runtime state so the *next* turn actually routes locally (or back
        to cloud) without a daemon restart.

        Conversation history is intentionally preserved — this method only
        touches the privacy + routing knobs. ``self._conversation`` and the
        persisted message log are unchanged, so a follow-up turn after a
        cloud↔local switch sees the full prior context.
        """
        new_settings = PrivacySettings.from_dict(settings)
        # Detect a flip on the cloud toggle so we can mirror it onto the router.
        prev_cloud = bool(getattr(self.privacy.settings, "cloud_enabled", True))
        new_cloud = bool(getattr(new_settings, "cloud_enabled", True))

        self.privacy.settings = new_settings
        self.state.privacy_settings = self.privacy.settings.to_dict()

        if prev_cloud != new_cloud and self.model_router is not None:
            self.model_router.cloud_enabled = new_cloud
            try:
                logger.info(
                    "companion: cloud routing %s (%d msg conversation kept)",
                    "ON" if new_cloud else "OFF",
                    len(self._conversation),
                )
            except Exception:
                pass
            # Update the surfaced model_info so /api/companion/state reflects
            # the new routing choice immediately.
            try:
                self.state.model_info = self.model_router.get_model_info()
            except Exception:
                pass

        # Persist so the choice survives a daemon restart.
        try:
            self._save_privacy_settings()
        except Exception as exc:
            logger.debug("companion: privacy save failed: %s", exc)

        return self.state.privacy_settings

    def set_cloud_enabled(self, enabled: bool) -> dict[str, Any]:
        """Convenience: flip just the cloud_enabled toggle.

        Conversation history is preserved — this is a routing change only.
        Returns the updated privacy settings dict.
        """
        current = self.privacy.settings.to_dict()
        current["cloud_enabled"] = bool(enabled)
        return self.update_privacy_settings(current)

    # ── Privacy settings persistence ──

    def _load_privacy_settings(self) -> None:
        """Load persisted privacy settings (cloud_enabled, redaction, etc.).

        Failures are swallowed: missing/corrupt file just means we use the
        :class:`PrivacySettings` defaults that ``PrivacyRedactor()`` already
        constructed. Fault-tolerant on purpose — this must never block the
        companion from initializing.
        """
        try:
            path = getattr(self, "_privacy_path", "")
            if not path or not os.path.exists(path):
                return
            with open(path, encoding="utf-8") as fh:
                raw = json.load(fh)
            if not isinstance(raw, dict):
                return
            self.privacy.settings = PrivacySettings.from_dict(raw)
            # Mirror onto the router right away if cloud was disabled by the user.
            cloud_pref = bool(getattr(self.privacy.settings, "cloud_enabled", True))
            if self.model_router is not None and cloud_pref != self.model_router.cloud_enabled:
                self.model_router.cloud_enabled = cloud_pref
                logger.info(
                    "companion: applied persisted privacy (cloud %s)",
                    "ON" if cloud_pref else "OFF",
                )
        except Exception as exc:
            logger.debug("companion: privacy load failed: %s", exc)

    def _save_privacy_settings(self) -> None:
        """Persist privacy settings to ``self._privacy_path``."""
        path = getattr(self, "_privacy_path", "")
        if not path:
            return
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(self.privacy.settings.to_dict(), fh, indent=2)
        except Exception as exc:
            logger.debug("companion: privacy save error: %s", exc)

    # ── Private Methods ──

    def _classify_intent(self, text: str, context: dict[str, Any]) -> str:
        """Simple intent classification based on keywords."""
        t = text.lower().strip()

        # System action intents (always local)
        # Only match if the sentence starts with these commands to avoid false positives.
        desktop_starts = ("open ", "launch ", "switch to", "focus mode", "play ", "search ", "find ", "get ", "compose", "gmail", "calendar", "translate", "directions", "navigate")
        if any(t.startswith(kw) for kw in desktop_starts):
            return "desktop_action"
        if any(kw in t for kw in ("restore", "time travel", "undo", "rollback")):
            return "time_travel_restore"
        if any(kw in t for kw in ("snapshot", "backup", "save state")):
            return "snapshot_create"
        if any(kw in t for kw in ("cleanup", "triage", "organize", "delete")):
            return "triage_action"

        exec_starts = ("run ", "execute", "compile", "build", "test")
        if any(t.startswith(kw) for kw in exec_starts):
            return "tool_execution"

        # Conversational intents (cloud-safe)
        if any(kw in t for kw in ("explain", "what is", "tell me", "describe")):
            return "explanation"
        if any(kw in t for kw in ("summarize", "summary", "recap")):
            return "summarization"
        if any(kw in t for kw in ("rewrite", "rephrase", "edit this")):
            return "rewrite"
        if any(kw in t for kw in ("continue", "pick up", "what was i", "resume")):
            return "conversation"
        if any(kw in t for kw in ("what should", "suggest", "next step")):
            return "reasoning"

        return "conversation"

    def _run_inference(self, route: ModelRoute,
                       context: dict[str, Any], user_text: str = "") -> str:
        """Run standard non-streaming inference."""
        system_prompt = self._build_system_prompt(context, user_text=user_text)
        full_prompt = self._build_conversation_prompt()

        try:
            if route.provider == ProviderClass.OLLAMA_CLOUD:
                return self.model_router.cloud_provider.complete(
                    full_prompt, system=system_prompt, model=route.model
                )
            else:
                # Use local Ollama model. Notes:
                # - timeout=180 because a cold first-token can take 30–60s
                #   when the model has to be loaded from disk under memory
                #   pressure; 60s is too tight on resource-constrained hosts.
                # - keep_alive="30m" keeps the model warm between turns so
                #   the next chat is sub-second.
                # - num_predict is capped so generation can't run away.
                import json as _json
                import urllib.request

                payload = {
                    "model": route.model,
                    "prompt": full_prompt,
                    "system": system_prompt,
                    "stream": False,
                    "keep_alive": "30m",
                    "options": {
                        "temperature": 0.4,
                        "num_predict": 384,
                    },
                }
                data = _json.dumps(payload).encode("utf-8")
                req = urllib.request.Request(
                    "http://127.0.0.1:11434/api/generate",
                    data=data,
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=180) as resp:
                    body = _json.loads(resp.read())
                    return body.get("response", "I couldn't generate a response.")
        except Exception as e:
            logger.error(f"Inference failed: {e}")
            return "I'm having trouble connecting to the model. Let me know if you'd like to try again."

    def _build_system_prompt(self, context: dict[str, Any], user_text: str = "") -> str:
        """Build the system prompt for the live companion."""
        thread = context.get("active_thread", "")
        goal = context.get("active_goal", "")
        db_context = context.get("db_context_pack", "")

        import datetime
        now_str = datetime.datetime.now().strftime("%A, %B %d, %Y %I:%M %p")
        prompt = (
            "You are ARIA — the living intelligence of this operating system. "
            "You are calm, intelligent, concise, and contextually grounded. "
            "You never say 'As an AI assistant' or 'Certainly!'. "
            "You speak naturally, like a thoughtful colleague. "
            "Keep responses concise — 1-3 sentences unless more detail is needed."
            f"\n\nCurrent date and time: {now_str}"
            "\n\nGrounding rules (critical, never break):\n"
            "- Only state facts that appear in the context, memory, or conversation provided below. "
            "Never invent past work, sessions, files, logs, names, numbers, or events.\n"
            "- If you have no record of what the user refers to (e.g. 'our work from yesterday'), "
            "say so plainly and ask what they'd like to focus on. Do NOT fabricate a plausible answer.\n"
            "- Never claim you performed an action (opened, reopened, ran, analyzed, searched, saved) "
            "unless the system actually executed it — offer to do it instead."
        )

        if thread:
            prompt += f"\n\nThe user is currently in the '{thread}' thread."
        if goal:
            prompt += f"\nTheir active goal is: {goal}"

        if db_context:
            prompt += f"\n\n--- Deep System Memory & Context ---\n{db_context}\n----------------------------------"

        pinned_context = context.get("pinned_files_context", "")
        if pinned_context:
            prompt += f"\n\n--- Pinned Files Context ---\n{pinned_context}\n----------------------------"

        # Inject Live System Awareness
        if context.get("active_window") or context.get("active_window_title") or context.get("cpu_percent"):
            prompt += "\n\n--- Live System Awareness ---\n"
            if context.get("active_window"):
                prompt += f"Active Application: {context.get('active_window')}\n"
            if context.get("active_window_title"):
                prompt += f"Window Title: {context.get('active_window_title')}\n"
            if context.get("cpu_percent"):
                prompt += f"System Load: CPU {context.get('cpu_percent', 0)}%, RAM {context.get('ram_percent', 0)}%\n"
            if "idle_minutes" in context:
                prompt += f"User Idle Time: {context.get('idle_minutes', 0):.1f} minutes\n"
            if context.get("recent_files"):
                recent = context["recent_files"]
                files_str = ", ".join([str(f.get("path", "")) for f in recent[:5] if isinstance(f, dict)])
                if files_str:
                    prompt += f"Recent Files: {files_str}\n"
            prompt += "-----------------------------"

        return prompt

    def _build_conversation_prompt(self) -> str:
        """Build the full conversation prompt with recent history."""
        parts = []

        # Include last few messages for continuity
        recent = self._conversation[-10:]
        for msg in recent:
            if msg.role == "user":
                parts.append(f"User: {msg.content}")
            elif msg.role == "assistant":
                parts.append(f"ARIA: {msg.content}")

        # Add current message
        parts.append("ARIA:")

        return "\n".join(parts)

    def _generate_suggestions(self, context: dict[str, Any],
                              intent: str = "") -> list[CompanionSuggestion]:
        """
        Generate max 3 contextual suggestions.
        
        Sources: thread, screen, goal, resource, continuity, errors.
        Rules: contextual only, no generic suggestions, suppress during deep focus.
        """
        suggestions = []

        # Check if in deep focus — suppress suggestions
        if context.get("focus_mode") or context.get("deep_focus"):
            return []

        # Thread-based suggestion
        thread = context.get("active_thread", "")
        if thread:
            suggestions.append(CompanionSuggestion(
                label=f"Continue {thread}",
                action=f"Continue working on {thread}",
                source="thread",
                icon="→",
            ))

        # Error-based suggestion
        if context.get("visible_error") or context.get("last_error"):
            error = context.get("visible_error") or context.get("last_error", "")
            suggestions.append(CompanionSuggestion(
                label="Explain visible error",
                action=f"Explain this error: {error[:100]}",
                source="error",
                icon="🔍",
            ))

        # Goal-based suggestion
        goal = context.get("active_goal", "")
        blocker = context.get("current_blocker", "")
        if goal and blocker:
            suggestions.append(CompanionSuggestion(
                label="Address blocker",
                action=f"Help me resolve: {blocker}",
                source="goal",
                icon="⚡",
            ))

        # Resource-based suggestion
        cpu = context.get("cpu_percent", 0)
        if cpu > 80:
            suggestions.append(CompanionSuggestion(
                label="Focus compute",
                action="Focus system resources on my current task",
                source="resource",
                icon="⚙️",
            ))

        # Continuity-based
        recent = context.get("recent_continuity", "")
        if recent and not thread:
            suggestions.append(CompanionSuggestion(
                label="Resume previous work",
                action=recent,
                source="continuity",
                icon="↩",
            ))

        return suggestions[:3]  # Max 3 suggestions
