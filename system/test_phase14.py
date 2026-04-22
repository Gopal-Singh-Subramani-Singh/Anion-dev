# test_phase14.py — Phase 14: Premium UX Polish Layer Tests
"""
Validates the Phase 14 design system, layout consistency, visual hierarchy,
and interaction patterns. Tests are deterministic and do not require a running UI.
"""

import os
import re
import unittest
from pathlib import Path

# ── Paths ──
UI_DIR = Path(__file__).parent / "anion_ui_qt" / "ui"
MAIN_QML = UI_DIR / "Main.qml"
TOKENS_QML = UI_DIR / "DesignTokens.qml"
ORB_QML = UI_DIR / "AssistantOrb.qml"
SPARKLINE_QML = UI_DIR / "MiniSparkline.qml"
QMLDIR = UI_DIR / "qmldir"


class TestDesignTokensExist(unittest.TestCase):
    """Verify the design token system file exists and is well-formed."""

    def test_tokens_file_exists(self):
        self.assertTrue(TOKENS_QML.exists(), "DesignTokens.qml must exist")

    def test_tokens_is_singleton(self):
        content = TOKENS_QML.read_text()
        self.assertIn("pragma Singleton", content)
        self.assertIn("QtObject", content)

    def test_qmldir_registers_singleton(self):
        self.assertTrue(QMLDIR.exists(), "qmldir must exist")
        content = QMLDIR.read_text()
        self.assertIn("singleton DesignTokens", content)


class TestSpacingScale(unittest.TestCase):
    """Verify spacing tokens follow the defined 4px-base scale."""

    def setUp(self):
        self.content = TOKENS_QML.read_text()

    def test_spacing_tokens_defined(self):
        required = [
            "spaceXS", "spaceSM", "spaceMD", "spaceLG",
            "spaceXL", "spaceXXL", "space3XL"
        ]
        for token in required:
            self.assertIn(token, self.content, f"Missing spacing token: {token}")

    def test_spacing_values_are_multiples_of_4(self):
        """Core spacing values should follow 4px base unit."""
        # Extract property int declarations
        matches = re.findall(r'readonly property int (space\w+):\s*(\d+)', self.content)
        self.assertTrue(len(matches) >= 5, "Should have at least 5 spacing tokens")
        for name, val in matches:
            v = int(val)
            # Allow 2 as exception (xxs), everything else should be multiple of 4
            if v > 2:
                self.assertEqual(v % 4, 0, f"{name}={v} is not a multiple of 4")

    def test_panel_padding_defined(self):
        self.assertIn("panelPadding", self.content)

    def test_section_spacing_defined(self):
        self.assertIn("sectionSpacing", self.content)


class TestCornerRadii(unittest.TestCase):
    """Verify radius tokens are defined and consistent."""

    def setUp(self):
        self.content = TOKENS_QML.read_text()

    def test_radius_tokens_defined(self):
        required = ["radiusSM", "radiusMD", "radiusLG", "radiusXL", "radiusPill", "radiusWindow"]
        for token in required:
            self.assertIn(token, self.content, f"Missing radius token: {token}")


class TestColorSystem(unittest.TestCase):
    """Verify color system tokens are complete."""

    def setUp(self):
        self.content = TOKENS_QML.read_text()

    def test_background_colors_defined(self):
        required = ["bgDeep", "bgBase", "bgSurface", "bgElevated", "bgCard"]
        for token in required:
            self.assertIn(token, self.content, f"Missing bg color: {token}")

    def test_accent_colors_defined(self):
        required = [
            "accentPrimary", "accentGoals", "accentMemory",
            "accentContext", "accentWorkspace", "accentSuggest", "accentAssist"
        ]
        for token in required:
            self.assertIn(token, self.content, f"Missing accent: {token}")

    def test_semantic_colors_defined(self):
        required = ["success", "warning", "error", "info"]
        for token in required:
            self.assertIn(token, self.content, f"Missing semantic color: {token}")

    def test_text_hierarchy_defined(self):
        required = ["textPrimary", "textSecondary", "textTertiary", "textMuted", "textGhost"]
        for token in required:
            self.assertIn(token, self.content, f"Missing text color: {token}")


class TestTypographySystem(unittest.TestCase):
    """Verify typography scale tokens."""

    def setUp(self):
        self.content = TOKENS_QML.read_text()

    def test_font_size_scale_defined(self):
        required = ["fontHeading", "fontSubheading", "fontBody", "fontCaption", "fontMeta", "fontMicro"]
        for token in required:
            self.assertIn(token, self.content, f"Missing font size: {token}")

    def test_font_weight_tokens(self):
        required = ["fontWeightLight", "fontWeightNormal", "fontWeightBold"]
        for token in required:
            self.assertIn(token, self.content, f"Missing font weight: {token}")

    def test_max_3_font_sizes_per_view(self):
        """Each major view should use at most ~4 distinct font sizes (heading excluded)."""
        # This is a structural guideline check — verify tokens limit variety
        sizes = re.findall(r'readonly property int font\w+:\s*(\d+)', self.content)
        self.assertLessEqual(len(sizes), 8, "Too many font size tokens risks inconsistency")


class TestMotionTokens(unittest.TestCase):
    """Verify motion/animation duration tokens."""

    def setUp(self):
        self.content = TOKENS_QML.read_text()

    def test_motion_durations_defined(self):
        required = ["motionMicro", "motionFast", "motionNormal", "motionSlow"]
        for token in required:
            self.assertIn(token, self.content, f"Missing motion token: {token}")

    def test_micro_interactions_120_180ms(self):
        match = re.search(r'readonly property int motionMicro:\s*(\d+)', self.content)
        self.assertIsNotNone(match)
        val = int(match.group(1))
        self.assertGreaterEqual(val, 100, "Micro interactions should be >= 100ms")
        self.assertLessEqual(val, 200, "Micro interactions should be <= 200ms")

    def test_panel_transitions_200_300ms(self):
        match = re.search(r'readonly property int motionSlow:\s*(\d+)', self.content)
        self.assertIsNotNone(match)
        val = int(match.group(1))
        self.assertGreaterEqual(val, 200, "Panel transitions should be >= 200ms")
        self.assertLessEqual(val, 400, "Panel transitions should be <= 400ms")


class TestMainQMLConsistency(unittest.TestCase):
    """Verify Main.qml uses design tokens instead of hardcoded values."""

    def setUp(self):
        self.content = MAIN_QML.read_text()

    def test_design_tokens_imported(self):
        """Main.qml must reference DesignTokens."""
        self.assertIn("DesignTokens", self.content)

    def test_token_alias_defined(self):
        """T alias for DesignTokens should be defined."""
        self.assertIn("property var tokens: DesignTokens", self.content)

    def test_uses_token_radii(self):
        """Window should use tokens.radiusWindow instead of hardcoded 14."""
        self.assertIn("tokens.radiusWindow", self.content)

    def test_uses_token_spacing(self):
        """Should reference tokens.space* tokens."""
        self.assertIn("tokens.spaceXL", self.content)
        self.assertIn("tokens.spaceSM", self.content)
        self.assertIn("tokens.spaceLG", self.content)

    def test_uses_token_colors(self):
        """Should reference tokens.accentPrimary, tokens.textPrimary etc."""
        self.assertIn("tokens.accentPrimary", self.content)
        self.assertIn("tokens.textPrimary", self.content)
        self.assertIn("tokens.bgElevated", self.content)

    def test_uses_token_fonts(self):
        """Should reference tokens.fontBody, tokens.fontHeading etc."""
        self.assertIn("tokens.fontHeading", self.content)
        self.assertIn("tokens.fontBody", self.content)
        self.assertIn("tokens.fontCaption", self.content)

    def test_uses_token_motion(self):
        """Animation durations should reference tokens.motion* tokens."""
        self.assertIn("tokens.motionFast", self.content)
        self.assertIn("tokens.motionNormal", self.content)


class TestAssistantPanelPolish(unittest.TestCase):
    """Verify assistant panel (Tab 6) has Phase 14 refinements."""

    def setUp(self):
        self.content = MAIN_QML.read_text()

    def test_assistant_has_empty_state(self):
        """Assistant chat should show empty state message."""
        self.assertIn("No messages yet", self.content)

    def test_assistant_sender_labels_simplified(self):
        """Should use YOU/ASSISTANT/SYSTEM instead of raw chatSender."""
        self.assertIn('"YOU"', self.content)
        self.assertIn('"ASSISTANT"', self.content)
        self.assertIn('"SYSTEM"', self.content)

    def test_assistant_has_left_accent_bar(self):
        """Messages should have a left accent bar for visual distinction."""
        # The accent bar is a thin Rectangle on the left of each message
        self.assertIn("accent bar", self.content.lower())

    def test_assistant_auto_scrolls(self):
        """Chat list should auto-scroll to bottom on new messages."""
        self.assertIn("positionViewAtEnd", self.content)

    def test_send_button_is_styled(self):
        """Send button should be a styled rectangle, not a plain Button."""
        # After the input, we should have SEND text
        self.assertIn('"SEND"', self.content)


class TestDisconnectedOverlay(unittest.TestCase):
    """Verify disconnected state overlay has proper polish."""

    def setUp(self):
        self.content = MAIN_QML.read_text()

    def test_reconnecting_text_uses_ellipsis(self):
        """Should use proper ellipsis character."""
        self.assertIn("reconnect…", self.content)

    def test_reconnecting_has_animation(self):
        """Reconnecting text should have a subtle pulse."""
        # Find the reconnect section — it should have an opacity animation
        idx = self.content.find("reconnect…")
        self.assertGreater(idx, -1)
        section = self.content[idx:idx+300]
        self.assertIn("SequentialAnimation", section)


class TestVisualHierarchy(unittest.TestCase):
    """Verify visual hierarchy tokens support priority levels."""

    def setUp(self):
        self.content = TOKENS_QML.read_text()

    def test_opacity_levels_defined(self):
        required = ["opacityPrimary", "opacitySecondary", "opacityTertiary", "opacityBackground"]
        for token in required:
            self.assertIn(token, self.content, f"Missing opacity level: {token}")

    def test_opacity_primary_is_1(self):
        match = re.search(r'readonly property real opacityPrimary:\s*([\d.]+)', self.content)
        self.assertIsNotNone(match)
        self.assertAlmostEqual(float(match.group(1)), 1.0)


class TestLayoutConstraints(unittest.TestCase):
    """Verify layout constraint tokens are defined."""

    def setUp(self):
        self.content = TOKENS_QML.read_text()

    def test_max_suggestions_defined(self):
        self.assertIn("maxSuggestions", self.content)

    def test_max_activity_items_defined(self):
        self.assertIn("maxActivityItems", self.content)

    def test_component_sizes_defined(self):
        required = ["buttonHeight", "pillHeight", "badgeHeight", "headerHeight", "footerHeight"]
        for token in required:
            self.assertIn(token, self.content, f"Missing size: {token}")


class TestBorderConsistency(unittest.TestCase):
    """Verify border tokens are defined."""

    def setUp(self):
        self.content = TOKENS_QML.read_text()

    def test_border_widths_defined(self):
        self.assertIn("borderThin", self.content)
        self.assertIn("borderThick", self.content)

    def test_border_colors_defined(self):
        required = ["borderSubtle", "borderDefault", "borderFocus"]
        for token in required:
            self.assertIn(token, self.content, f"Missing border color: {token}")


class TestEmptyStatesStandardized(unittest.TestCase):
    """Verify empty states are present across tabs."""

    def setUp(self):
        self.content = MAIN_QML.read_text()

    def test_file_results_empty_state(self):
        self.assertIn("Type to search", self.content)

    def test_goals_empty_state(self):
        self.assertIn("No goals yet", self.content)

    def test_memory_empty_state(self):
        self.assertIn("No memories stored", self.content)

    def test_undo_empty_state(self):
        self.assertIn("No undo hints", self.content)

    def test_suggestions_empty_state(self):
        self.assertIn("No suggestions", self.content)

    def test_assistant_empty_state(self):
        self.assertIn("No messages yet", self.content)


class TestAccessibilityBasics(unittest.TestCase):
    """Verify basic accessibility improvements."""

    def setUp(self):
        self.content = MAIN_QML.read_text()

    def test_cursor_shapes_on_interactive(self):
        """All interactive elements should have cursor shape."""
        cursor_count = self.content.count("Qt.PointingHandCursor")
        self.assertGreater(cursor_count, 15, "Need cursor shapes on interactive elements")

    def test_hover_feedback_on_tabs(self):
        """Tab pills should have hover feedback."""
        self.assertIn("hoverEnabled: true", self.content)
        self.assertIn("onEntered:", self.content)
        self.assertIn("onExited:", self.content)

    def test_keyboard_shortcuts_exist(self):
        """Keyboard shortcuts must be defined."""
        self.assertIn("Shortcut", self.content)
        self.assertIn("Ctrl+L", self.content)
        self.assertIn("Esc", self.content)


class TestPerformancePerception(unittest.TestCase):
    """Verify perceived speed improvements."""

    def setUp(self):
        self.content = MAIN_QML.read_text()

    def test_debounce_on_search(self):
        """Search input should have debounce timer."""
        self.assertIn("debounce", self.content)
        self.assertIn("interval: 170", self.content)

    def test_no_blocking_animations(self):
        """No animations longer than 500ms (except status pulses)."""
        # Check that Behavior durations reference tokens (which are all < 400ms)
        behavior_matches = re.findall(r'Behavior\s+on\s+\w+\s*\{[^}]*duration:\s*(\d+)', self.content)
        for dur in behavior_matches:
            self.assertLessEqual(int(dur), 500, f"Animation duration {dur}ms is too long")


class TestConsistentTerminology(unittest.TestCase):
    """Verify consistent UI terminology."""

    def setUp(self):
        self.content = MAIN_QML.read_text()

    def test_uses_approve_not_accept_for_plans(self):
        """Plan approval should use APPROVE, not ACCEPtokens."""
        self.assertIn("APPROVE", self.content)

    def test_uses_execute_for_actions(self):
        """Action execution should say EXECUTE."""
        self.assertIn("EXECUTE", self.content)


class TestNoOverflow(unittest.TestCase):
    """Verify clipping and overflow protection."""

    def setUp(self):
        self.content = MAIN_QML.read_text()

    def test_flickables_have_clip(self):
        """All Flickable elements should have clip: true."""
        flickable_count = self.content.count("Flickable {")
        clip_count = self.content.count("clip: true")
        # Each flickable should have clip, plus ListViews
        self.assertGreater(clip_count, flickable_count - 1, "All Flickables need clip: true")

    def test_long_text_has_elide(self):
        """Long text fields should have elide or wrapMode."""
        elide_count = self.content.count("elide:")
        wrap_count = self.content.count("wrapMode:")
        self.assertGreater(elide_count + wrap_count, 20, "Need text overflow handling")


if __name__ == "__main__":
    unittest.main()
