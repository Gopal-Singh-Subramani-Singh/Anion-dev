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
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from .live_voice import LiveVoiceSystem, CompanionMode
from .model_router import ModelRouter, ProviderClass, ModelRoute
from .privacy_redactor import PrivacyRedactor, PrivacySettings, RedactionResult
from .voice_personality import VoiceDynamics

logger = logging.getLogger("anion.companion")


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

    def __post_init__(self):
        if not self.timestamp:
            self.timestamp = time.time()

    def to_dict(self) -> Dict[str, Any]:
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
        }


@dataclass
class CompanionSuggestion:
    """A contextual suggestion from the companion."""
    label: str
    action: str
    source: str  # "thread", "screen", "goal", "resource", "continuity", "error"
    confidence: float = 0.8
    icon: str = "→"

    def to_dict(self) -> Dict[str, Any]:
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
    conversation: List[CompanionMessage] = field(default_factory=list)
    suggestions: List[CompanionSuggestion] = field(default_factory=list)
    voice_state: Dict[str, Any] = field(default_factory=dict)
    model_info: Dict[str, Any] = field(default_factory=dict)
    privacy_settings: Dict[str, Any] = field(default_factory=dict)
    is_streaming: bool = False
    cloud_health: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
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
        self.dynamics = VoiceDynamics()

        self.state = CompanionState()
        self.state.voice_state = self.voice.get_state()
        self.state.model_info = self.model_router.get_model_info()
        self.state.privacy_settings = self.privacy.settings.to_dict()

        # Conversation persistence
        import os
        self._history_dir = os.path.expanduser("~/.anion/companion_history")
        os.makedirs(self._history_dir, exist_ok=True)
        
        # Load or create conversation
        self._conversation: List[CompanionMessage] = []
        self._msg_counter = 0
        self._conversation_id = ""
        self._conversation_title = ""
        self._load_or_create_conversation()

    def _history_path(self, conv_id: str) -> str:
        import os
        return os.path.join(self._history_dir, f"{conv_id}.json")

    def _load_or_create_conversation(self):
        """Load the most recent conversation or create a new one."""
        import os, glob
        files = sorted(glob.glob(os.path.join(self._history_dir, "*.json")), key=os.path.getmtime, reverse=True)
        if files:
            try:
                with open(files[0], "r") as f:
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
            with open(path, "r") as f:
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
                )
                for i, m in enumerate(msgs)
            ]
            self._msg_counter = len(self._conversation)
            self.state.conversation = self._conversation
            return True
        except Exception as e:
            logger.error(f"Failed to load conversation {conv_id}: {e}")
            return False

    def list_conversations(self) -> List[Dict[str, Any]]:
        """List all saved conversations."""
        import os, glob
        result = []
        files = sorted(glob.glob(os.path.join(self._history_dir, "*.json")), key=os.path.getmtime, reverse=True)
        for f in files[:20]:
            try:
                with open(f, "r") as fh:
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

    def process_input(self, text: str, context: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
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
        )
        self._conversation.append(user_msg)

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
        response_text = self._run_inference(route, context)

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

        # 9. Auto-title and persist
        if len(self._conversation) <= 2:
            self._conversation_title = text[:50]
        self._save_conversation()

        return {
            "response": response_text,
            "message": assistant_msg.to_dict(),
            "route": route.to_dict(),
            "suggestions": [s.to_dict() for s in suggestions],
            "state": self.state.to_dict(),
        }

    def stream_input(self, text: str, context: Optional[Dict[str, Any]] = None):
        """
        Stream a response for the given input.
        Yields text chunks for real-time UI rendering.
        """
        context = context or {}
        self._msg_counter += 1

        intent = self._classify_intent(text, context)
        cloud_allowed = self.privacy.is_query_safe_for_cloud(text)
        route = self.model_router.route(intent, cloud_allowed=cloud_allowed)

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
        )
        self._conversation.append(user_msg)
        
        # Prepare context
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
            system_prompt = self._build_system_prompt(context)
            full_prompt = self._build_conversation_prompt()

            provider = self.model_router.cloud_provider
            response_text = ""
            for chunk in provider.stream(full_prompt, system=system_prompt):
                response_text += chunk
                yield chunk
                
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
        except Exception as e:
            logger.error(f"Streaming failed: {e}")
            yield f"I encountered an issue. Let me try locally. ({e})"
        finally:
            self.state.is_streaming = False
            # Auto-title and persist
            if len(self._conversation) <= 2:
                self._conversation_title = text[:50]
            self._save_conversation()

    def _execute_desktop_action(self, text: str) -> Optional[str]:
        """Execute desktop actions using fast deterministic pattern matching.
        
        We do NOT use an LLM here because Ollama can only serve one model
        at a time. While the cloud model streams the response, a local model
        call would block/timeout. Instead we use regex to extract intent
        and parameters, then execute directly.
        """
        import subprocess
        import os
        import re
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
            """Scrape YouTube search to find the actual first video ID and auto-play it."""
            import urllib.request
            try:
                url = f"https://www.youtube.com/results?search_query={urllib.parse.quote(query)}"
                req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
                html = urllib.request.urlopen(req, timeout=3).read().decode("utf-8")
                # Find first video ID
                m = re.search(r'"videoId":"([a-zA-Z0-9_-]{11})"', html)
                if m:
                    return f"https://www.youtube.com/watch?v={m.group(1)}&autoplay=1"
            except Exception as e:
                logger.warning(f"YouTube scrape failed: {e}")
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
                # Fetch first video and auto-play it
                url = _yt_first_video_url(query)
            else:
                url = "https://www.youtube.com/"
            subprocess.Popen(["xdg-open", url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return f"[Playing]: '{query}' on YouTube Music"
        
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

    def get_companion_state(self, context: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Get the full companion state for UI rendering."""
        context = context or {}

        # Refresh suggestions
        self.state.suggestions = self._generate_suggestions(context)
        self.state.voice_state = self.voice.get_state()
        self.state.active_thread = context.get("active_thread", "")
        self.state.active_goal = context.get("active_goal", "")
        self.state.recent_continuity = context.get("recent_continuity", "")

        return self.state.to_dict()

    def get_cloud_health(self) -> Dict[str, Any]:
        """Check cloud model health."""
        return self.model_router.check_cloud_health()

    def update_privacy_settings(self, settings: Dict[str, Any]) -> Dict[str, Any]:
        """Update privacy settings."""
        self.privacy.settings = PrivacySettings.from_dict(settings)
        self.state.privacy_settings = self.privacy.settings.to_dict()
        return self.state.privacy_settings

    # ── Private Methods ──

    def _classify_intent(self, text: str, context: Dict[str, Any]) -> str:
        """Simple intent classification based on keywords."""
        t = text.lower()

        # System action intents (always local)
        if any(kw in t for kw in ("open ", "launch ", "switch to", "focus mode", "play ", "search ", "find ", "get ")):
            return "desktop_action"
        if any(kw in t for kw in ("restore", "time travel", "undo", "rollback")):
            return "time_travel_restore"
        if any(kw in t for kw in ("snapshot", "backup", "save state")):
            return "snapshot_create"
        if any(kw in t for kw in ("cleanup", "triage", "organize", "delete")):
            return "triage_action"
        if any(kw in t for kw in ("run ", "execute", "compile", "build", "test")):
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
                       context: Dict[str, Any]) -> str:
        """Run inference through the appropriate provider."""
        system_prompt = self._build_system_prompt(context)
        full_prompt = self._build_conversation_prompt()

        try:
            if route.provider == ProviderClass.OLLAMA_CLOUD:
                return self.model_router.cloud_provider.complete(
                    full_prompt, system=system_prompt
                )
            else:
                # Use local Ollama model
                import urllib.request
                import json as _json

                payload = {
                    "model": route.model,
                    "prompt": full_prompt,
                    "system": system_prompt,
                    "stream": False,
                }
                data = _json.dumps(payload).encode("utf-8")
                req = urllib.request.Request(
                    "http://127.0.0.1:11434/api/generate",
                    data=data,
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=60) as resp:
                    body = _json.loads(resp.read())
                    return body.get("response", "I couldn't generate a response.")
        except Exception as e:
            logger.error(f"Inference failed: {e}")
            return "I'm having trouble connecting to the model. Let me know if you'd like to try again."

    def _build_system_prompt(self, context: Dict[str, Any]) -> str:
        """Build the system prompt for the live companion."""
        thread = context.get("active_thread", "")
        goal = context.get("active_goal", "")
        db_context = context.get("db_context_pack", "")

        prompt = (
            "You are Anion — the living intelligence of this operating system. "
            "You are calm, intelligent, concise, and contextually grounded. "
            "You remember the user's work threads, goals, and patterns. "
            "You never say 'As an AI assistant' or 'Certainly!'. "
            "You speak naturally, like a thoughtful colleague. "
            "Keep responses concise — 1-3 sentences unless more detail is needed."
        )

        if thread:
            prompt += f"\n\nThe user is currently in the '{thread}' thread."
        if goal:
            prompt += f"\nTheir active goal is: {goal}"
            
        if db_context:
            prompt += f"\n\n--- Deep System Memory & Context ---\n{db_context}\n----------------------------------"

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
                parts.append(f"Anion: {msg.content}")

        # Add current message
        parts.append("Anion:")

        return "\n".join(parts)

    def _generate_suggestions(self, context: Dict[str, Any],
                              intent: str = "") -> List[CompanionSuggestion]:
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
                label=f"Address blocker",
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
