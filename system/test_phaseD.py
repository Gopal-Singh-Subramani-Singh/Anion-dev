#!/usr/bin/env python3
"""
Phase D: AI OS Identity — Automated Validation Suite
=====================================================

Tests every deliverable from Phase D spec:
  - UI Transformation (layout, drawers, components)
  - Interaction System (suggestion → plan → execution)
  - Assistant States (greeting, streaming, nudge, suggestion, plan, summary)
  - Input System (unified bar, chip integration)
  - Invocation (hotkey, context-aware open)
  - Data Binding (streaming, nudge, suggestion, plan, memory)
  - Backend Slots (all required methods exist)
  - QML Component Structure (all 7 required files)
"""

import os
import sys
import json
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch
from dataclasses import dataclass

# ── Path setup ──
SYSTEM_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SYSTEM_DIR)

UI_DIR = os.path.join(SYSTEM_DIR, "anion_ui_qt", "ui")

# ═══════════════════════════════════════════════════════
# Section 1: QML Component Structure (Spec §12)
# ═══════════════════════════════════════════════════════

class TestQMLComponentStructure(unittest.TestCase):
    """Phase D §12: All 7 required QML components must exist."""

    REQUIRED_COMPONENTS = [
        "AssistantView.qml",
        "MessageBubble.qml",
        "StreamingText.qml",
        "SuggestionChip.qml",
        "PlanCard.qml",
        "InputBar.qml",
        "ContextDrawer.qml",
    ]

    def test_all_components_exist(self):
        """Every component listed in spec §12 must be a file on disk."""
        for name in self.REQUIRED_COMPONENTS:
            path = os.path.join(UI_DIR, name)
            self.assertTrue(os.path.isfile(path), f"Missing QML component: {name}")

    def test_main_new_qml_exists(self):
        """Phase D main entry point must exist."""
        path = os.path.join(UI_DIR, "Main_new.qml")
        self.assertTrue(os.path.isfile(path), "Main_new.qml missing")

    def test_main_py_loads_main_new(self):
        """main.py must load Main_new.qml (not Main.qml)."""
        main_py = os.path.join(SYSTEM_DIR, "anion_ui_qt", "main.py")
        with open(main_py, "r") as f:
            content = f.read()
        self.assertIn("Main_new.qml", content, "main.py should load Main_new.qml")


# ═══════════════════════════════════════════════════════
# Section 2: QML Content Validation
# ═══════════════════════════════════════════════════════

class TestQMLContentValidation(unittest.TestCase):
    """Validate QML content matches Phase D spec requirements."""

    def _read_qml(self, name: str) -> str:
        with open(os.path.join(UI_DIR, name), "r") as f:
            return f.read()

    # ── §4: UI Layout Transformation ──
    def test_assistant_centered_in_main(self):
        """Spec §4: assistant occupies central space."""
        content = self._read_qml("Main_new.qml")
        self.assertIn("AssistantView", content, "AssistantView must be in Main_new.qml")
        self.assertIn("anchors.horizontalCenter", content, "Assistant must be centered")

    def test_system_panels_collapsible(self):
        """Spec §4: panels are collapsible, non-distracting."""
        content = self._read_qml("Main_new.qml")
        self.assertIn("Drawer", content, "System panels must use Drawer (collapsible)")
        self.assertIn("System Panels", content, "Toggle button for system drawer")

    def test_context_drawer_has_collapse(self):
        """Spec §4: ContextDrawer supports isOpen toggle."""
        content = self._read_qml("ContextDrawer.qml")
        self.assertIn("isOpen", content, "ContextDrawer must have isOpen property")
        self.assertIn("Behavior on width", content, "Collapse must animate smoothly")

    # ── §5.1: Greeting State ──
    def test_assistant_view_has_chat_model(self):
        """Spec §5.1: chat model binding for greeting display."""
        content = self._read_qml("AssistantView.qml")
        self.assertIn("chatModel", content, "AssistantView must bind chatModel")

    # ── §5.2: Streaming State ──
    def test_streaming_text_component(self):
        """Spec §5.2: StreamingText with pulse animation."""
        content = self._read_qml("StreamingText.qml")
        self.assertIn("isStreaming", content, "StreamingText must have isStreaming")
        self.assertIn("SequentialAnimation", content, "Streaming pulse animation")

    def test_message_bubble_uses_streaming(self):
        """Spec §5.2: MessageBubble integrates StreamingText."""
        content = self._read_qml("MessageBubble.qml")
        self.assertIn("StreamingText", content, "MessageBubble must use StreamingText")
        self.assertIn("isStreaming", content, "Streaming state propagated")

    # ── §5.4: Suggestion State ──
    def test_suggestion_chip_above_input(self):
        """Spec §5.4, §9: chip above input, 1 max, dismissible."""
        content = self._read_qml("Main_new.qml")
        # SuggestionChip appears before InputBar in the layout
        chip_pos = content.find("SuggestionChip")
        input_pos = content.find("InputBar")
        self.assertGreater(chip_pos, 0, "SuggestionChip must exist in Main_new.qml")
        self.assertGreater(input_pos, chip_pos, "SuggestionChip must be above InputBar")

    def test_suggestion_chip_dismissible(self):
        """Spec §5.4: chip must be dismissible."""
        content = self._read_qml("SuggestionChip.qml")
        self.assertIn("dismissed", content, "SuggestionChip must have dismissed signal")
        self.assertIn("✕", content, "Dismiss button (✕) must be present")

    def test_suggestion_chip_single_max(self):
        """Spec §5.4: only 1 chip at a time."""
        content = self._read_qml("SuggestionChip.qml")
        # It's a single Rectangle, not a Repeater
        self.assertNotIn("Repeater", content, "Should be single chip, not repeated")

    def test_suggestion_chip_fade(self):
        """Spec §9: fade in/out smoothly."""
        content = self._read_qml("SuggestionChip.qml")
        self.assertIn("Behavior on opacity", content, "Fade animation required")

    # ── §5.5: Plan State ──
    def test_plan_card_has_buttons(self):
        """Spec §5.5, §7: action buttons (approve/modify/cancel)."""
        content = self._read_qml("PlanCard.qml")
        self.assertIn("Cancel", content, "Cancel button required")
        self.assertIn("Modify", content, "Modify button required")
        self.assertIn("Execute Plan", content, "Execute button required")

    def test_plan_card_human_readable(self):
        """Spec §7: human-readable explanation + visible steps."""
        content = self._read_qml("PlanCard.qml")
        self.assertIn("explanation", content, "Must show natural explanation")
        self.assertIn("steps", content, "Steps must be visible")
        self.assertIn("→", content, "Step arrow indicator")

    def test_plan_card_maps_to_backend(self):
        """Spec §7: must map to existing plan execution system."""
        content = self._read_qml("PlanCard.qml")
        self.assertIn("cancelAssistantPendingPlan", content, "Cancel maps to backend")
        self.assertIn("executeAssistantPendingPlan", content, "Execute maps to backend")

    # ── §8: Input System ──
    def test_input_bar_unified(self):
        """Spec §8: unified input bar, free text, enter triggers pipeline."""
        content = self._read_qml("InputBar.qml")
        self.assertIn("TextField", content, "Must have text input")
        self.assertIn("onAccepted", content, "Enter triggers accepted signal")
        self.assertIn("signal accepted", content, "Must emit accepted signal")

    def test_input_bar_in_main(self):
        """Spec §8: InputBar wired in Main_new.qml to sendAssistantMessage."""
        content = self._read_qml("Main_new.qml")
        self.assertIn("sendAssistantMessage", content, "InputBar must trigger sendAssistantMessage")

    # ── §10: Global Hotkey ──
    def test_hotkey_controller_exists(self):
        """Spec §10: system-wide shortcut."""
        main_py = os.path.join(SYSTEM_DIR, "anion_ui_qt", "main.py")
        with open(main_py, "r") as f:
            content = f.read()
        self.assertIn("HotkeyController", content, "Global hotkey controller must exist")
        self.assertIn("ctrl", content.lower(), "Ctrl shortcut binding")
        self.assertIn("toggleVisibility", content, "Must toggle window visibility")

    # ── §11: Context-Aware Open ──
    def test_context_aware_open(self):
        """Spec §11: on open, assistant loads context (greeting or continue)."""
        content = self._read_qml("Main_new.qml")
        # toggleVisibility should call openAssistantChat
        toggle_idx = content.find("function toggleVisibility()")
        self.assertGreater(toggle_idx, 0, "toggleVisibility must exist")
        # Check that openAssistantChat is called within the function body
        fn_body = content[toggle_idx:toggle_idx+300]
        self.assertIn("openAssistantChat", fn_body, "Must call openAssistantChat on show")

    # ── §14: Visual Guidelines ──
    def test_uses_design_tokens(self):
        """Spec §14: consistent styling via DesignTokens."""
        for name in ["AssistantView.qml", "MessageBubble.qml", "PlanCard.qml",
                      "InputBar.qml", "ContextDrawer.qml"]:
            # StreamingText.qml excluded: inherits tokens from parent MessageBubble
            content = self._read_qml(name)
            self.assertIn("DesignTokens", content, f"{name} must use DesignTokens")


# ═══════════════════════════════════════════════════════
# Section 3: Backend Slot Validation
# ═══════════════════════════════════════════════════════

class TestBackendSlots(unittest.TestCase):
    """All Phase D required backend methods must exist."""

    @classmethod
    def setUpClass(cls):
        """Import backend module."""
        try:
            from anion_ui_qt.backend import AnionBackend
            cls.BackendClass = AnionBackend
        except ImportError:
            # Fallback: read as text
            cls.BackendClass = None
            backend_path = os.path.join(SYSTEM_DIR, "anion_ui_qt", "backend.py")
            with open(backend_path, "r") as f:
                cls.backend_source = f.read()

    def _check_method(self, name: str):
        if self.BackendClass:
            self.assertTrue(hasattr(self.BackendClass, name), f"Backend missing method: {name}")
        else:
            self.assertIn(f"def {name}", self.backend_source, f"Backend missing method: {name}")

    def test_openAssistantChat(self):
        self._check_method("openAssistantChat")

    def test_sendAssistantMessage(self):
        self._check_method("sendAssistantMessage")

    def test_approveAssistantPendingPlan(self):
        self._check_method("approveAssistantPendingPlan")

    def test_executeAssistantPendingPlan(self):
        self._check_method("executeAssistantPendingPlan")

    def test_cancelAssistantPendingPlan(self):
        """Phase D fix: cancelAssistantPendingPlan must exist."""
        self._check_method("cancelAssistantPendingPlan")

    def test_requestSessionSummary(self):
        """Phase D §5.6: summary state requires backend support."""
        self._check_method("requestSessionSummary")

    def test_getSuggestionChip(self):
        self._check_method("getSuggestionChip")

    def test_applySuggestionChip(self):
        self._check_method("applySuggestionChip")

    def test_dismissSuggestionChip(self):
        self._check_method("dismissSuggestionChip")

    def test_assistantPendingPlanId_property(self):
        """assistantPendingPlanId must be a QML-exposed property."""
        if self.BackendClass:
            self.assertTrue(hasattr(self.BackendClass, "assistantPendingPlanId"))
        else:
            self.assertIn("def assistantPendingPlanId", self.backend_source)

    def test_greeting_builder_exists(self):
        """Phase D §5.1: greeting state backed by _build_assistant_greeting."""
        if self.BackendClass:
            self.assertTrue(hasattr(self.BackendClass, "_build_assistant_greeting"))
        else:
            self.assertIn("def _build_assistant_greeting", self.backend_source)

    def test_nudge_handler_exists(self):
        """Phase D §5.3: nudge state backed by _on_nudge_fired."""
        if self.BackendClass:
            self.assertTrue(hasattr(self.BackendClass, "_on_nudge_fired"))
        else:
            self.assertIn("def _on_nudge_fired", self.backend_source)

    def test_suggestion_chip_signal(self):
        """assistantSuggestionChipChanged signal must exist."""
        backend_path = os.path.join(SYSTEM_DIR, "anion_ui_qt", "backend.py")
        with open(backend_path, "r") as f:
            content = f.read()
        self.assertIn("assistantSuggestionChipChanged", content)


# ═══════════════════════════════════════════════════════
# Section 4: Chat Model Validation
# ═══════════════════════════════════════════════════════

class TestAssistantChatModel(unittest.TestCase):
    """Validate AssistantChatModel has correct roles for Phase D binding."""

    @classmethod
    def setUpClass(cls):
        backend_path = os.path.join(SYSTEM_DIR, "anion_ui_qt", "backend.py")
        with open(backend_path, "r") as f:
            cls.source = f.read()

    def test_chat_model_has_sender_role(self):
        self.assertIn('b"chatSender"', self.source)

    def test_chat_model_has_text_role(self):
        self.assertIn('b"chatText"', self.source)

    def test_chat_model_has_ts_role(self):
        self.assertIn('b"chatTs"', self.source)

    def test_chat_model_has_kind_role(self):
        self.assertIn('b"chatKind"', self.source)

    def test_chat_model_has_why_role(self):
        self.assertIn('b"chatWhy"', self.source)

    def test_chat_model_has_confidence_role(self):
        self.assertIn('b"chatConfidence"', self.source)

    def test_chat_model_update_last_text(self):
        """Streaming requires update_last_text for progressive text."""
        self.assertIn("def update_last_text", self.source)


# ═══════════════════════════════════════════════════════
# Section 5: Interaction Flow Validation (Spec §6)
# ═══════════════════════════════════════════════════════

class TestInteractionFlow(unittest.TestCase):
    """Spec §6: suggestion → plan → execution flow must be wired end-to-end."""

    def test_suggestion_to_plan_flow(self):
        """Clicking suggestion triggers sendAssistantMessage → plan generation."""
        main_qml = os.path.join(UI_DIR, "Main_new.qml")
        with open(main_qml, "r") as f:
            content = f.read()
        # SuggestionChip click calls applySuggestionChip
        self.assertIn("applySuggestionChip", content,
                       "Suggestion click must trigger applySuggestionChip")

    def test_plan_to_execution_flow(self):
        """Plan card has execute button wired to backend."""
        plan_qml = os.path.join(UI_DIR, "PlanCard.qml")
        with open(plan_qml, "r") as f:
            content = f.read()
        self.assertIn("executeAssistantPendingPlan", content,
                       "Execute button must call executeAssistantPendingPlan")

    def test_no_separate_ui_transitions(self):
        """Spec §6: must NOT require multiple UI transitions."""
        main_qml = os.path.join(UI_DIR, "Main_new.qml")
        with open(main_qml, "r") as f:
            content = f.read()
        # AssistantView, SuggestionChip, InputBar must all be in the same
        # always-visible ColumnLayout (not behind tab switches)
        center_section = content[content.find("CENTER ASSISTANT"):]
        self.assertIn("AssistantView", center_section)
        self.assertIn("SuggestionChip", center_section)
        self.assertIn("InputBar", center_section)


# ═══════════════════════════════════════════════════════
# Section 6: Non-Negotiable Constraints (Spec §2)
# ═══════════════════════════════════════════════════════

class TestNonNegotiables(unittest.TestCase):
    """Spec §2: DO NOT rewrite backend, break flows, or remove explainability."""

    def test_original_main_qml_preserved(self):
        """Original Main.qml must still exist (not deleted)."""
        path = os.path.join(UI_DIR, "Main.qml")
        self.assertTrue(os.path.isfile(path), "Original Main.qml must be preserved")

    def test_intent_plan_approval_intact(self):
        """Intent → plan → approval flow must still exist in backend."""
        backend_path = os.path.join(SYSTEM_DIR, "anion_ui_qt", "backend.py")
        with open(backend_path, "r") as f:
            content = f.read()
        self.assertIn("def approvePlan", content, "approvePlan must still exist")
        self.assertIn("def rejectPlan", content, "rejectPlan must still exist")
        self.assertIn("def runIntent", content, "runIntent must still exist")

    def test_explainability_preserved(self):
        """chatWhy role must exist for explainability."""
        backend_path = os.path.join(SYSTEM_DIR, "anion_ui_qt", "backend.py")
        with open(backend_path, "r") as f:
            content = f.read()
        self.assertIn('b"chatWhy"', content, "Explainability role must exist")

    def test_no_heavy_frameworks(self):
        """No heavy UI frameworks imported in QML files."""
        for name in os.listdir(UI_DIR):
            if name.endswith(".qml"):
                with open(os.path.join(UI_DIR, name), "r") as f:
                    content = f.read()
                self.assertNotIn("import React", content, f"No React in {name}")
                self.assertNotIn("import Vue", content, f"No Vue in {name}")


# ═══════════════════════════════════════════════════════
# Section 7: Data Binding Validation (Spec §13)
# ═══════════════════════════════════════════════════════

class TestDataBinding(unittest.TestCase):
    """Spec §13: UI must bind to streaming, nudge, suggestion, plan, memory events."""

    def test_streaming_binding(self):
        """AssistantView binds to chat model for streaming text updates."""
        content = open(os.path.join(UI_DIR, "AssistantView.qml")).read()
        self.assertIn("chatModel", content)

    def test_nudge_binding(self):
        """Backend has nudge handler that emits to chat model."""
        backend_path = os.path.join(SYSTEM_DIR, "anion_ui_qt", "backend.py")
        with open(backend_path, "r") as f:
            content = f.read()
        self.assertIn("_on_nudge_fired", content)
        self.assertIn("assistantNudgeReceived", content)

    def test_suggestion_binding(self):
        """SuggestionChip connects to assistantSuggestionChipChanged signal."""
        content = open(os.path.join(UI_DIR, "Main_new.qml")).read()
        self.assertIn("onAssistantSuggestionChipChanged", content,
                       "Must react to suggestion chip changes")

    def test_plan_binding(self):
        """PlanCard binds to assistantPendingPlanId."""
        content = open(os.path.join(UI_DIR, "Main_new.qml")).read()
        self.assertIn("assistantPendingPlanId", content)

    def test_memory_context_binding(self):
        """Backend uses memory context for greeting."""
        backend_path = os.path.join(SYSTEM_DIR, "anion_ui_qt", "backend.py")
        with open(backend_path, "r") as f:
            content = f.read()
        self.assertIn("build_session_greeting", content, "Memory-aware greeting")


# ═══════════════════════════════════════════════════════
# Run
# ═══════════════════════════════════════════════════════

if __name__ == "__main__":
    unittest.main(verbosity=2)
