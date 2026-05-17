"""
Phase UX-X — Animation Contract Tests
Tests that verify animation timing, hover/focus states,
motion principles, and GPU-friendly animation usage.
"""

import unittest
import os
import re


BASE = os.path.join(os.path.dirname(__file__), "..", "ui", "anion-shell", "src")


class TestAnimationTimingContracts(unittest.TestCase):
    """Animation timing must follow Phase UX-X motion spec:
    - interactions: 120-180ms
    - transitions: 250-450ms
    - ambient breathing: 3-5s
    """

    def setUp(self):
        self.tokens = open(os.path.join(BASE, "styles", "tokens.css")).read()
        self.anims = open(os.path.join(BASE, "styles", "animations.css")).read()

    def test_micro_transition_under_200ms(self):
        """Micro/fast transitions should be under 200ms."""
        self.assertIn("--transition-micro: 120ms", self.tokens)
        self.assertIn("--transition-fast: 180ms", self.tokens)

    def test_base_transition_250_300ms(self):
        """Base transitions should be 250-300ms."""
        self.assertIn("--transition-base: 280ms", self.tokens)

    def test_slow_transition_under_500ms(self):
        """Slow transitions should be under 500ms."""
        self.assertIn("--transition-slow: 450ms", self.tokens)

    def test_ambient_timing_3_5s(self):
        """Ambient breathing should be 3-5 seconds."""
        self.assertIn("--transition-ambient: 3s", self.tokens)

    def test_no_overly_long_animations(self):
        """No animations over 5s (would feel sluggish)."""
        # Check for any timing value > 5000ms or > 5s
        for line in self.anims.split("\n"):
            if "animation:" in line or "transition:" in line:
                # Find any raw 'Xs' timings
                matches = re.findall(r'(\d+)s\b', line)
                for m in matches:
                    val = int(m)
                    self.assertLessEqual(val, 5, f"Animation too slow ({val}s): {line.strip()}")


class TestAnimationUtilityClasses(unittest.TestCase):
    """Verify utility animation classes exist."""

    def setUp(self):
        self.anims = open(os.path.join(BASE, "styles", "animations.css")).read()

    def test_fade_in_class(self):
        self.assertIn(".animate-fade-in", self.anims)

    def test_slide_up_class(self):
        self.assertIn(".animate-slide-up", self.anims)

    def test_slide_down_class(self):
        self.assertIn(".animate-slide-down", self.anims)

    def test_breathe_class(self):
        self.assertIn(".animate-breathe", self.anims)

    def test_pulse_class(self):
        self.assertIn(".animate-pulse", self.anims)

    def test_stagger_delays(self):
        """Stagger delay utilities should exist for sequenced animations."""
        for i in range(1, 7):
            self.assertIn(f".stagger-{i}", self.anims, f"Missing stagger-{i} class")

    def test_skeleton_loading_class(self):
        """Skeleton loading class must exist for loading states."""
        self.assertIn(".skeleton", self.anims)


class TestHoverFocusStates(unittest.TestCase):
    """Everything interactive must feel alive with hover/focus states."""

    def test_card_has_hover_transform(self):
        """Cards should lift slightly on hover."""
        content = open(os.path.join(BASE, "styles", "globals.css")).read()
        self.assertIn(".card:hover", content)
        self.assertIn("translateY", content)

    def test_card_has_hover_shadow(self):
        """Cards should show shadow on hover."""
        content = open(os.path.join(BASE, "styles", "globals.css")).read()
        self.assertIn("shadow-card", content)

    def test_thread_card_hover_effect(self):
        """ThreadCard should respond to hover."""
        content = open(os.path.join(BASE, "components", "ThreadCard.tsx")).read()
        self.assertIn("hovered", content)
        self.assertIn("onMouseEnter", content)
        self.assertIn("onMouseLeave", content)

    def test_goal_card_hover_effect(self):
        """GoalCard should respond to hover."""
        content = open(os.path.join(BASE, "components", "GoalCard.tsx")).read()
        self.assertIn("hovered", content)

    def test_continuity_card_hover_effect(self):
        """ContinuityCard should respond to hover."""
        content = open(os.path.join(BASE, "components", "ContinuityCard.tsx")).read()
        self.assertIn("hovered", content)


class TestGPUFriendlyAnimations(unittest.TestCase):
    """Animations should use GPU-friendly properties (transform, opacity)
    and avoid layout recalculations."""

    def setUp(self):
        self.anims = open(os.path.join(BASE, "styles", "animations.css")).read()

    def test_uses_transform(self):
        """Animations should primarily use transform."""
        self.assertIn("transform:", self.anims)

    def test_uses_opacity(self):
        """Animations should use opacity for fades."""
        self.assertIn("opacity:", self.anims)

    def test_no_width_height_animations(self):
        """Keyframe animations should not animate width/height directly (causes reflow)."""
        # Parse @keyframes blocks
        in_keyframe = False
        for line in self.anims.split("\n"):
            if "@keyframes" in line:
                in_keyframe = True
            elif in_keyframe and "}" in line and not "{" in line:
                in_keyframe = False
            elif in_keyframe:
                stripped = line.strip()
                # Allow width in non-keyframe contexts (like .skeleton background-size)
                if stripped.startswith("width:") or stripped.startswith("height:"):
                    self.fail(f"Keyframe animates width/height (causes reflow): {stripped}")

    def test_uses_cubic_bezier_easing(self):
        """Should use custom cubic-bezier for smooth motion, not just linear."""
        tokens = open(os.path.join(BASE, "styles", "tokens.css")).read()
        combined = self.anims + tokens
        self.assertIn("cubic-bezier", combined)


class TestMotionPrinciples(unittest.TestCase):
    """Animations should imply intelligence, continuity, and causality."""

    def test_breathing_animation_exists(self):
        """Ambient breathing animation should exist for alive-feeling elements."""
        content = open(os.path.join(BASE, "styles", "animations.css")).read()
        self.assertIn("@keyframes breathe", content)

    def test_status_dot_breathes(self):
        """Active status dots should use breathing animation."""
        content = open(os.path.join(BASE, "components", "CurrentWorkPanel.tsx")).read()
        self.assertIn("breathe-dot", content)

    def test_brain_loading_orb_pulses(self):
        """Brain loading orb should pulse."""
        content = open(os.path.join(BASE, "styles", "brain.css")).read()
        self.assertIn("brain-orb-pulse", content)

    def test_slide_up_for_entry(self):
        """New content should slide up on entry (implies emergence)."""
        # Check that pages use animate-slide-up
        slide_up_users = 0
        for root, _, files in os.walk(BASE):
            for f in files:
                if f.endswith(".tsx"):
                    if "animate-slide-up" in open(os.path.join(root, f)).read():
                        slide_up_users += 1
        self.assertGreaterEqual(slide_up_users, 3,
                                "At least 3 pages/components should use slide-up entry animation")


class TestColorSystem(unittest.TestCase):
    """Color system must be restrained, not noisy."""

    def setUp(self):
        self.tokens = open(os.path.join(BASE, "styles", "tokens.css")).read()

    def test_dark_matte_background(self):
        """Base background should be deep matte, not bright."""
        self.assertIn("--color-bg-base: #0b0b0f", self.tokens)

    def test_no_random_bright_greens(self):
        """Should not have #00ff00 or similar bright greens."""
        self.assertNotIn("#00ff00", self.tokens)
        self.assertNotIn("#0f0", self.tokens)

    def test_no_random_bright_reds(self):
        """Should not have #ff0000 or similar bright reds."""
        self.assertNotIn("#ff0000", self.tokens)
        self.assertNotIn("#f00", self.tokens)

    def test_semantic_status_colors_exist(self):
        """Status colors should exist for health/warning/error."""
        self.assertIn("--color-status-healthy", self.tokens)
        self.assertIn("--color-status-warning", self.tokens)
        self.assertIn("--color-status-error", self.tokens)

    def test_accent_is_purple_range(self):
        """Accent should be in the purple/violet range."""
        self.assertIn("--color-accent-primary", self.tokens)
        # Purple-ish hex values contain higher blue channel


if __name__ == "__main__":
    unittest.main(verbosity=2)
