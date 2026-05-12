// DesignTokens.qml — Phase 14: Anion Design System
// Centralized design tokens for consistent visual language across all surfaces.
// All components MUST reference these tokens instead of hardcoded values.

pragma Singleton
import QtQuick 2.15

QtObject {

    // ══════════════════════════════════════
    // SPACING SCALE (4px base unit)
    // ══════════════════════════════════════
    readonly property int spaceXXS: 2
    readonly property int spaceXS: 4
    readonly property int spaceSM: 8
    readonly property int spaceMD: 12
    readonly property int spaceLG: 16
    readonly property int spaceXL: 20
    readonly property int spaceXXL: 24
    readonly property int space3XL: 32

    // Standard panel padding
    readonly property int panelPadding: 12
    readonly property int cardPadding: 10
    readonly property int sectionSpacing: 12
    readonly property int itemSpacing: 4

    // ══════════════════════════════════════
    // CORNER RADII
    // ══════════════════════════════════════
    readonly property int radiusXS: 4
    readonly property int radiusSM: 6
    readonly property int radiusMD: 8
    readonly property int radiusLG: 10
    readonly property int radiusXL: 12
    readonly property int radiusPill: 16
    readonly property int radiusWindow: 14

    // ══════════════════════════════════════
    // COLOR SYSTEM
    // ══════════════════════════════════════

    // -- Backgrounds (dark → light) --
    readonly property color bgDeep: "#040608"
    readonly property color bgBase: "#060810"
    readonly property color bgSurface: "#080c16"
    readonly property color bgElevated: "#0a0f1a"
    readonly property color bgOverlay: "#0c1220"
    readonly property color bgCard: "#0a0f1a"

    // -- Window glass --
    readonly property color windowBg: Qt.rgba(0.04, 0.05, 0.08, 0.88)
    readonly property color windowBorder: Qt.rgba(1, 1, 1, 0.08)

    // -- Borders --
    readonly property color borderSubtle: "#0c1420"
    readonly property color borderDefault: "#141e35"
    readonly property color borderFocus: "#1a3060"
    readonly property color borderActive: Qt.rgba(1, 1, 1, 0.12)

    // -- Primary accent --
    readonly property color accentPrimary: "#4a8cff"
    readonly property color accentPrimaryMuted: "#2a5cff"
    readonly property color accentPrimaryBg: "#0a1a3a"

    // -- Secondary accents --
    readonly property color accentGoals: "#ff6a3d"
    readonly property color accentMemory: "#a855f7"
    readonly property color accentContext: "#00ff88"
    readonly property color accentWorkspace: "#22d3ee"
    readonly property color accentSuggest: "#fbbf24"
    readonly property color accentAssist: "#34d399"

    // -- Semantic colors --
    readonly property color success: "#00ff88"
    readonly property color successBg: "#0a1a10"
    readonly property color successMuted: "#0a2a1a"

    readonly property color warning: "#fbbf24"
    readonly property color warningBg: "#1a1a0a"

    readonly property color error: "#ff4444"
    readonly property color errorBg: "#1a0a0a"
    readonly property color errorMuted: "#ff6666"

    readonly property color info: "#4a8cff"
    readonly property color infoBg: "#0a0a1a"

    // -- Text --
    readonly property color textPrimary: "#e0eaff"
    readonly property color textSecondary: "#b0c8e8"
    readonly property color textTertiary: "#6a8ac0"
    readonly property color textMuted: "#4a6090"
    readonly property color textPlaceholder: "#4a5a7a"
    readonly property color textGhost: "#2a4060"
    readonly property color textEmpty: "#1a2a4a"
    readonly property color textWhite: "#ffffff"

    // ══════════════════════════════════════
    // TYPOGRAPHY SCALE
    // ══════════════════════════════════════

    // -- Size scale --
    readonly property int fontHeading: 24        // Page title / command input
    readonly property int fontSubheading: 14     // Section headers
    readonly property int fontBody: 11           // Primary body text
    readonly property int fontCaption: 10        // Labels, badges, secondary info
    readonly property int fontMeta: 9            // Timestamps, IDs, metadata
    readonly property int fontMicro: 8           // Status pills, counters

    // -- Weights --
    readonly property int fontWeightLight: Font.Light
    readonly property int fontWeightNormal: Font.Normal
    readonly property int fontWeightMedium: Font.Medium
    readonly property int fontWeightBold: Font.Bold

    // -- Letter spacing --
    readonly property real letterSpacingLabel: 1.2
    readonly property real letterSpacingPill: 0.8
    readonly property real letterSpacingNormal: 0.0

    // -- Font families --
    readonly property string fontMono: "monospace"

    // ══════════════════════════════════════
    // MOTION & TRANSITIONS
    // ══════════════════════════════════════

    // Duration tokens (ms)
    readonly property int motionMicro: 120       // Hover, focus, small state
    readonly property int motionFast: 150        // Color changes, opacity
    readonly property int motionNormal: 200      // Standard transitions
    readonly property int motionSlow: 300        // Panel slides, expansions

    // Easing
    readonly property int easingDefault: Easing.OutCubic
    readonly property int easingBounce: Easing.OutBack
    readonly property int easingIn: Easing.InQuad

    // ══════════════════════════════════════
    // ELEVATION / BORDER WIDTH
    // ══════════════════════════════════════
    readonly property int borderThin: 1
    readonly property int borderThick: 2

    // ══════════════════════════════════════
    // COMPONENT SIZES
    // ══════════════════════════════════════
    readonly property int buttonHeight: 28
    readonly property int buttonRadius: 14
    readonly property int pillHeight: 22
    readonly property int pillRadius: 11
    readonly property int badgeHeight: 18
    readonly property int badgeRadius: 9
    readonly property int inputHeight: 32
    readonly property int headerHeight: 56
    readonly property int footerHeight: 38
    readonly property int topBarHeight: 80
    readonly property int tabPillWidth: 110
    readonly property int tabPillHeight: 32

    // ══════════════════════════════════════
    // ICON SIZES
    // ══════════════════════════════════════
    readonly property int iconSM: 10
    readonly property int iconMD: 12
    readonly property int iconLG: 16
    readonly property int iconXL: 18
    readonly property int iconHero: 28

    // ══════════════════════════════════════
    // OPACITY LEVELS (Visual Hierarchy)
    // ══════════════════════════════════════
    readonly property real opacityPrimary: 1.0     // Active execution / critical
    readonly property real opacitySecondary: 0.85  // Assistant responses / plans
    readonly property real opacityTertiary: 0.6    // Suggestions / context
    readonly property real opacityBackground: 0.4  // Passive information
    readonly property real opacityGhost: 0.15      // Disabled / decorative

    // ══════════════════════════════════════
    // LAYOUT CONSTRAINTS
    // ══════════════════════════════════════
    readonly property int maxSuggestions: 8        // Limit visible suggestions
    readonly property int maxActivityItems: 100    // Activity feed cap
    readonly property int maxChatMessages: 50      // Chat history limit
    readonly property int maxCardHeight: 120       // Suggestion card max height

    // ══════════════════════════════════════
    // PHASE E: AMBIENT PRESENCE BAR
    // ══════════════════════════════════════
    readonly property int ambientBarHeight: 30
    readonly property int ambientBarRadius: 15
    readonly property color ambientBarBg: Qt.rgba(0.04, 0.05, 0.08, 0.88)
    readonly property color ambientBarBorder: Qt.rgba(1, 1, 1, 0.06)
    readonly property color ambientNudgeAccent: "#ff6a3d"
    readonly property color ambientThinkingAccent: "#a855f7"
    readonly property color ambientIdleAccent: "#4a8cff"
}
