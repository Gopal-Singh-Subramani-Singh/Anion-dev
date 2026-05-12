#!/usr/bin/env python3
"""
Anion Phase K — Subsystem B: Deep Context Awareness

Upgrades context from system telemetry to actual user-visible work context:
  - AT-SPI2 integration for accessible app text / selected text
  - Optional OCR / vision pipeline (disabled by default)
  - Privacy controls with excluded apps
  - Context compression for prompt injection

All processing is local-only. No uploads. No raw screenshot persistence.
"""

import datetime as dt
import json
import os
import sys
import threading
import time
import uuid
from typing import Any, Dict, List, Optional

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from anion_ct import EventLogger

# ── Settings ──

DEFAULT_DEEP_CONTEXT_SETTINGS = {
    "deep_context_enabled": True,
    "accessibility_text_enabled": True,
    "ocr_enabled": False,
    "vision_summary_enabled": False,
    "persist_deep_context": False,
    "excluded_apps": [
        "keepassxc", "keepass", "1password", "bitwarden",
        "gnome-keyring", "seahorse", "password", "banking",
        "gnupg", "gpg", "ssh-agent",
    ],
}

SETTINGS_PATH = os.path.expanduser("~/.anion/deep_context_settings.json")


def _iso_now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def load_deep_context_settings() -> Dict:
    """Load deep context settings, falling back to defaults."""
    settings = dict(DEFAULT_DEEP_CONTEXT_SETTINGS)
    try:
        if os.path.exists(SETTINGS_PATH):
            with open(SETTINGS_PATH, "r") as f:
                user_settings = json.load(f)
            settings.update(user_settings)
    except Exception:
        pass
    return settings


def save_deep_context_settings(settings: Dict) -> bool:
    """Persist deep context settings."""
    try:
        os.makedirs(os.path.dirname(SETTINGS_PATH), exist_ok=True)
        with open(SETTINGS_PATH, "w") as f:
            json.dump(settings, f, indent=2)
        return True
    except Exception:
        return False


# ── AT-SPI2 Integration ──

class ATSPIProvider:
    """Linux accessibility (AT-SPI2) context provider.

    Reads focused application name, focused control role, selected text,
    and visible text from the active window where accessible.

    Falls back gracefully if AT-SPI is not available.
    """

    def __init__(self):
        self._available: Optional[bool] = None
        self._atspi = None

    def is_available(self) -> bool:
        """Check if AT-SPI2 is available."""
        if self._available is not None:
            return self._available
        try:
            import gi
            gi.require_version("Atspi", "2.0")
            from gi.repository import Atspi
            self._atspi = Atspi
            self._available = True
        except (ImportError, ValueError):
            self._available = False
        return self._available

    def get_focused_app(self) -> Dict[str, Any]:
        """Get focused application and its accessible context."""
        result = {
            "source": "atspi",
            "available": False,
            "app": "",
            "focused_role": "",
            "selected_text": None,
            "visible_text_excerpt": None,
            "confidence": 0.0,
        }

        if not self.is_available():
            return result

        try:
            desktop = self._atspi.get_desktop(0)
            if not desktop:
                return result

            # Find focused application
            for i in range(desktop.get_child_count()):
                app = desktop.get_child_at_index(i)
                if not app:
                    continue
                app_name = app.get_name() or ""

                # Walk windows to find focused one
                for j in range(app.get_child_count()):
                    win = app.get_child_at_index(j)
                    if not win:
                        continue
                    try:
                        state_set = win.get_state_set()
                        if state_set and state_set.contains(self._atspi.StateType.ACTIVE):
                            result["available"] = True
                            result["app"] = app_name
                            result["confidence"] = 0.7

                            # Try to get focused role and text
                            focused = self._find_focused_child(win)
                            if focused:
                                result["focused_role"] = str(focused.get_role_name() or "")
                                result["confidence"] = 0.82

                                # Try selected text
                                try:
                                    text_iface = focused.get_text()
                                    if text_iface:
                                        n_sel = text_iface.get_n_selections()
                                        if n_sel > 0:
                                            start, end = text_iface.get_selection(0)
                                            if start >= 0 and end > start:
                                                sel = text_iface.get_text(start, min(end, start + 500))
                                                result["selected_text"] = sel
                                except Exception:
                                    pass

                                # Try visible text excerpt
                                try:
                                    text_iface = focused.get_text()
                                    if text_iface:
                                        char_count = text_iface.get_character_count()
                                        if char_count > 0:
                                            excerpt = text_iface.get_text(0, min(char_count, 300))
                                            result["visible_text_excerpt"] = excerpt
                                except Exception:
                                    pass

                            return result
                    except Exception:
                        continue

        except Exception:
            pass

        return result

    def get_selected_text(self) -> Optional[str]:
        """Get currently selected text, if available."""
        ctx = self.get_focused_app()
        return ctx.get("selected_text")

    def _find_focused_child(self, obj) -> Optional[Any]:
        """Recursively find the focused accessible element."""
        try:
            state_set = obj.get_state_set()
            if state_set and state_set.contains(self._atspi.StateType.FOCUSED):
                return obj
            for i in range(min(obj.get_child_count(), 50)):
                child = obj.get_child_at_index(i)
                if child:
                    result = self._find_focused_child(child)
                    if result:
                        return result
        except Exception:
            pass
        return None


# ── OCR / Vision Provider ──

class OCRVisionProvider:
    """Optional local-only OCR and vision context.

    Hard constraints:
      - Disabled by default
      - Never upload
      - Never persist raw screenshots unless explicit debug mode
      - Store only short text summary
    """

    def __init__(self):
        self._ocr_available: Optional[bool] = None

    def is_ocr_available(self) -> bool:
        """Check if OCR tools are available."""
        if self._ocr_available is not None:
            return self._ocr_available
        try:
            import subprocess
            proc = subprocess.run(["which", "tesseract"],
                                  capture_output=True, timeout=3)
            self._ocr_available = proc.returncode == 0
        except Exception:
            self._ocr_available = False
        return self._ocr_available

    def capture_and_ocr(self) -> Dict[str, Any]:
        """Capture active window screenshot, run OCR, return text summary.

        NEVER persists the screenshot. Only stores text summary.
        """
        result = {
            "source": "ocr",
            "available": False,
            "summary": "",
            "text_excerpt": "",
            "confidence": 0.0,
        }

        if not self.is_ocr_available():
            return result

        import subprocess
        import tempfile

        tmp_path = None
        try:
            # Capture active window (low resolution)
            with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tmp:
                tmp_path = tmp.name

            # Use import (ImageMagick) to grab active window
            proc = subprocess.run(
                ["import", "-window", "root", "-resize", "800x600",
                 "-quality", "50", tmp_path],
                capture_output=True, timeout=10,
            )
            if proc.returncode != 0:
                return result

            # Run OCR
            proc = subprocess.run(
                ["tesseract", tmp_path, "stdout", "--psm", "6"],
                capture_output=True, text=True, timeout=15,
            )
            if proc.returncode != 0:
                return result

            text = proc.stdout.strip()
            if text:
                result["available"] = True
                result["text_excerpt"] = text[:500]
                # Generate short summary (first meaningful line)
                lines = [l.strip() for l in text.split("\n") if l.strip() and len(l.strip()) > 3]
                result["summary"] = " ".join(lines[:3])[:200] if lines else ""
                result["confidence"] = min(0.75, 0.3 + len(lines) * 0.05)

        except Exception:
            pass
        finally:
            # NEVER persist the screenshot
            if tmp_path and os.path.exists(tmp_path):
                try:
                    os.unlink(tmp_path)
                except Exception:
                    pass

        return result


# ── Context Compression ──

def compress_deep_context(raw_context: Dict[str, Any]) -> Dict[str, Any]:
    """Compress raw deep context into a clean, prompt-safe summary.

    Never dumps raw app text into prompts.
    Produces a compact card suitable for prompt builder injection.
    """
    compressed = {
        "current_visible_task": "",
        "selected_text_summary": "",
        "app_context": "",
        "confidence": 0.0,
    }

    atspi = raw_context.get("atspi", {})
    ocr = raw_context.get("ocr", {})

    # App context
    app = atspi.get("app", "") or ocr.get("app", "")
    if app:
        compressed["app_context"] = app

    # Visible task (from AT-SPI text or OCR summary)
    visible_text = atspi.get("visible_text_excerpt", "") or ""
    ocr_summary = ocr.get("summary", "") or ""

    if visible_text:
        # Extract task-relevant summary from visible text
        lines = [l.strip() for l in visible_text.split("\n") if l.strip() and len(l.strip()) > 3]
        if lines:
            # Look for error-like patterns across ALL lines
            error_keywords = ["error", "fail", "exception", "traceback", "assert",
                              "denied", "not found", "segfault", "panic", "warning"]
            error_lines = [l for l in lines if any(
                w in l.lower() for w in error_keywords
            )]
            # Also check the full text blob for error signals
            full_lower = visible_text.lower()
            has_error_signal = any(w in full_lower for w in error_keywords)
            if error_lines:
                # Pick the most informative error line (prefer actual error over traceback header)
                best = error_lines[-1] if len(error_lines) > 1 else error_lines[0]
                compressed["current_visible_task"] = f"{app or 'Terminal'} showing error: {best[:120]}"
            elif has_error_signal:
                compressed["current_visible_task"] = f"{app or 'Terminal'} showing error: {lines[0][:120]}"
            else:
                compressed["current_visible_task"] = f"{app or 'App'} showing: {lines[0][:120]}"
    elif ocr_summary:
        compressed["current_visible_task"] = ocr_summary[:150]

    # Selected text summary
    selected = atspi.get("selected_text", "")
    if selected:
        # Compress selected text to key phrases
        if len(selected) > 100:
            compressed["selected_text_summary"] = selected[:100].strip() + "…"
        else:
            compressed["selected_text_summary"] = selected.strip()

    # Confidence (average of available sources)
    confidences = []
    if atspi.get("confidence", 0) > 0:
        confidences.append(atspi["confidence"])
    if ocr.get("confidence", 0) > 0:
        confidences.append(ocr["confidence"])
    if confidences:
        compressed["confidence"] = round(sum(confidences) / len(confidences), 2)

    return compressed


# ── Deep Context Engine ──

class DeepContextEngine:
    """Core deep context awareness engine.

    Orchestrates AT-SPI, OCR/vision, privacy, and compression.
    """

    def __init__(self, logger: Optional[EventLogger] = None):
        self.logger = logger
        self.settings = load_deep_context_settings()
        self._atspi = ATSPIProvider()
        self._ocr = OCRVisionProvider()
        self._lock = threading.Lock()
        self._last_snapshot: Dict = {}
        self._last_snapshot_ts: float = 0.0
        self._snapshot_ttl: float = 5.0  # Cache for 5 seconds

    def snapshot(self) -> Dict[str, Any]:
        """Take a full deep context snapshot.

        Returns raw context dict with atspi and ocr sub-dicts.
        """
        now = time.time()
        with self._lock:
            if now - self._last_snapshot_ts < self._snapshot_ttl and self._last_snapshot:
                return self._last_snapshot.copy()

        if not self.settings.get("deep_context_enabled", True):
            return {"enabled": False, "ts": _iso_now()}

        result = {
            "enabled": True,
            "ts": _iso_now(),
            "atspi": {},
            "ocr": {},
        }

        # AT-SPI context
        if self.settings.get("accessibility_text_enabled", True):
            atspi_ctx = self._atspi.get_focused_app()

            # Check excluded apps
            app_name = (atspi_ctx.get("app", "") or "").lower()
            if self._is_excluded_app(app_name):
                atspi_ctx = {
                    "source": "atspi",
                    "available": True,
                    "app": atspi_ctx.get("app", ""),
                    "excluded": True,
                    "confidence": 0.0,
                }

            result["atspi"] = atspi_ctx

        # OCR / Vision context (disabled by default)
        if self.settings.get("ocr_enabled", False):
            app_name = result.get("atspi", {}).get("app", "").lower()
            if not self._is_excluded_app(app_name):
                ocr_ctx = self._ocr.capture_and_ocr()
                result["ocr"] = ocr_ctx

        # Cache
        with self._lock:
            self._last_snapshot = result
            self._last_snapshot_ts = now

        # Optionally log (no raw text, just metadata)
        if self.logger and self.settings.get("persist_deep_context", False):
            try:
                self.logger.log_event("system", "deep_context.snapshot", {
                    "atspi_available": result.get("atspi", {}).get("available", False),
                    "atspi_app": result.get("atspi", {}).get("app", ""),
                    "ocr_available": result.get("ocr", {}).get("available", False),
                    "has_selected_text": bool(result.get("atspi", {}).get("selected_text")),
                })
            except Exception:
                pass

        return result

    def get_accessibility_context(self) -> Dict[str, Any]:
        """Get just the AT-SPI accessibility context."""
        if not self.settings.get("accessibility_text_enabled", True):
            return {"available": False, "reason": "disabled"}
        ctx = self._atspi.get_focused_app()
        app_name = (ctx.get("app", "") or "").lower()
        if self._is_excluded_app(app_name):
            return {"available": True, "excluded": True, "app": ctx.get("app", "")}
        return ctx

    def get_selected_text(self) -> Optional[str]:
        """Get currently selected text, respecting privacy."""
        if not self.settings.get("accessibility_text_enabled", True):
            return None
        atspi_ctx = self._atspi.get_focused_app()
        app_name = (atspi_ctx.get("app", "") or "").lower()
        if self._is_excluded_app(app_name):
            return None
        return atspi_ctx.get("selected_text")

    def get_window_text_summary(self) -> Dict[str, Any]:
        """Get a summary of visible window text."""
        ctx = self.snapshot()
        return compress_deep_context(ctx)

    def get_visual_context(self) -> Optional[Dict[str, Any]]:
        """Get OCR/vision context if enabled."""
        if not self.settings.get("ocr_enabled", False):
            return None
        return self._ocr.capture_and_ocr()

    def build_context_card(self) -> Dict[str, Any]:
        """Build a compressed context card for UI display and prompt injection."""
        raw = self.snapshot()
        compressed = compress_deep_context(raw)

        # Build user-friendly card
        card = {
            "deep_context_available": compressed["confidence"] > 0,
            "app": compressed["app_context"],
            "visible_task": compressed["current_visible_task"],
            "selected_text": compressed["selected_text_summary"],
            "confidence": compressed["confidence"],
        }

        return card

    def get_prompt_context(self) -> str:
        """Get compressed deep context formatted for prompt builder injection."""
        card = self.build_context_card()
        if not card.get("deep_context_available"):
            return ""

        lines = []
        if card.get("visible_task"):
            lines.append(f"Visible: {card['visible_task']}")
        if card.get("selected_text"):
            lines.append(f"Selected: {card['selected_text']}")
        if card.get("app") and not card.get("visible_task"):
            lines.append(f"App: {card['app']}")

        if not lines:
            return ""

        return "Deep context:\n" + "\n".join(f"- {l}" for l in lines)

    def update_settings(self, new_settings: Dict) -> bool:
        """Update deep context settings."""
        self.settings.update(new_settings)
        return save_deep_context_settings(self.settings)

    def _is_excluded_app(self, app_name: str) -> bool:
        """Check if an app is excluded from deep context."""
        if not app_name:
            return False
        excluded = self.settings.get("excluded_apps", [])
        app_lower = app_name.lower()
        return any(excl.lower() in app_lower for excl in excluded)


# ── DB Table Init ──

def ensure_deep_context_tables(logger: EventLogger):
    """Create Phase K deep context tables."""
    try:
        with logger._lock:
            cur = logger._conn.cursor()
            cur.execute("""
                CREATE TABLE IF NOT EXISTS deep_context_events (
                    id TEXT PRIMARY KEY,
                    source TEXT NOT NULL,
                    app TEXT DEFAULT '',
                    summary TEXT DEFAULT '',
                    confidence REAL DEFAULT 0.0,
                    created_at TEXT NOT NULL,
                    persisted INTEGER DEFAULT 0
                )
            """)
            cur.execute("CREATE INDEX IF NOT EXISTS idx_dce_source ON deep_context_events(source);")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_dce_created ON deep_context_events(created_at);")
            logger._conn.commit()
    except Exception:
        pass
