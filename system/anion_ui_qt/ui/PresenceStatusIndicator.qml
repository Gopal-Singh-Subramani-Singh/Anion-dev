// PresenceStatusIndicator.qml — Phase E: Status Dot/Icon for Ambient Bar
// Minimal visual indicator for Anion's current state.
// Updates only on state change — no continuous animation loops.

import QtQuick 2.15
import "."

Item {
    id: indicator
    width: 20
    height: 20

    // ── Properties bound to backend ambient model ──
    property string anionStatus: "available"   // available | listening | thinking | acting | has nudge | attention | offline
    property string accentColor: "#4a8cff"
    property bool hasNudge: false

    // ── Status dot ──
    Rectangle {
        id: statusDot
        anchors.centerIn: parent
        width: 8
        height: 8
        radius: 4

        color: {
            switch (indicator.anionStatus) {
                case "offline":   return "#555555"
                case "thinking":  return "#a855f7"
                case "acting":    return "#34d399"
                case "listening": return "#22d3ee"
                case "has nudge": return "#ff6a3d"
                case "attention": return "#ff6a3d"
                default:          return "#4a8cff"
            }
        }

        opacity: {
            switch (indicator.anionStatus) {
                case "offline":  return 0.5
                case "thinking": return 1.0
                case "has nudge": return 1.0
                default:         return 0.75
            }
        }

        Behavior on color { ColorAnimation { duration: DesignTokens.motionNormal } }
        Behavior on opacity { NumberAnimation { duration: DesignTokens.motionNormal } }
    }

    // ── Subtle outer ring for attention states ──
    Rectangle {
        id: attentionRing
        anchors.centerIn: parent
        width: 14
        height: 14
        radius: 7
        color: "transparent"
        border.color: statusDot.color
        border.width: 1
        opacity: (indicator.anionStatus === "has nudge" || indicator.anionStatus === "thinking") ? 0.4 : 0
        visible: opacity > 0

        Behavior on opacity { NumberAnimation { duration: DesignTokens.motionNormal } }
    }

    // ── Subtle pulse for "has nudge" — single cycle, not continuous ──
    Rectangle {
        id: nudgePulse
        anchors.centerIn: parent
        width: 14
        height: 14
        radius: 7
        color: "transparent"
        border.color: "#ff6a3d"
        border.width: 1.5
        opacity: 0
        visible: opacity > 0

        SequentialAnimation {
            id: nudgePulseAnim
            ParallelAnimation {
                NumberAnimation { target: nudgePulse; property: "width"; from: 12; to: 22; duration: 400; easing.type: Easing.OutCubic }
                NumberAnimation { target: nudgePulse; property: "height"; from: 12; to: 22; duration: 400; easing.type: Easing.OutCubic }
                NumberAnimation { target: nudgePulse; property: "opacity"; from: 0.5; to: 0.0; duration: 400; easing.type: Easing.OutCubic }
            }
        }
    }

    // ── Thinking slow pulse — subtle, low energy ──
    SequentialAnimation {
        id: thinkingPulse
        running: indicator.anionStatus === "thinking"
        loops: Animation.Infinite
        NumberAnimation { target: statusDot; property: "opacity"; from: 0.6; to: 1.0; duration: 800; easing.type: Easing.InOutSine }
        NumberAnimation { target: statusDot; property: "opacity"; from: 1.0; to: 0.6; duration: 800; easing.type: Easing.InOutSine }
    }

    // Fire nudge pulse once when nudge appears
    onHasNudgeChanged: {
        if (hasNudge) {
            nudgePulseAnim.start()
        }
    }
}
