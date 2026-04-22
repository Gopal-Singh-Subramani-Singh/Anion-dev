// AssistantOrb.qml — Phase 13: Floating Presence Capsule
// Minimal, always-visible assistant presence indicator.
// Updates ONLY on state change — no continuous animation loops.

import QtQuick 2.15

Item {
    id: orbRoot
    width: 52
    height: 52
    z: 1000  // Always above other content

    // ── Signals ──
    signal orbClicked()

    // ── Properties bound to backend ──
    property string presenceState: "idle"
    property string accentColor: "#4a8cff"
    property real glowIntensity: 0.15
    property real presenceScale: 1.0
    property real presenceOpacity: 0.7
    property string presenceLabel: "idle"
    property bool degraded: false

    // ── Pulse trigger (fires once, then fades) ──
    property bool pulseActive: false

    // ── Orb visual ──
    Rectangle {
        id: orbGlow
        anchors.centerIn: parent
        width: 48 * orbRoot.presenceScale
        height: width
        radius: width / 2
        color: "transparent"
        border.color: orbRoot.accentColor
        border.width: 2
        opacity: orbRoot.glowIntensity * orbRoot.presenceOpacity

        Behavior on width { NumberAnimation { duration: 200; easing.type: Easing.OutCubic } }
        Behavior on opacity { NumberAnimation { duration: 200; easing.type: Easing.OutCubic } }
        Behavior on border.color { ColorAnimation { duration: 250 } }
    }

    // Main orb body
    Rectangle {
        id: orbBody
        anchors.centerIn: parent
        width: 36 * orbRoot.presenceScale
        height: width
        radius: width / 2

        // Gradient from accent color
        gradient: Gradient {
            GradientStop { position: 0.0; color: Qt.lighter(orbRoot.accentColor, 1.15) }
            GradientStop { position: 1.0; color: orbRoot.accentColor }
        }

        opacity: orbRoot.presenceOpacity

        // Smooth transitions on state change only
        Behavior on width { NumberAnimation { duration: 200; easing.type: Easing.OutCubic } }
        Behavior on opacity { NumberAnimation { duration: 200; easing.type: Easing.OutCubic } }

        // Inner icon / indicator
        Text {
            anchors.centerIn: parent
            text: orbRoot.degraded ? "⚠" : "✦"
            font.pixelSize: 14
            color: "#ffffff"
            opacity: 0.9
        }
    }

    // ── Pulse ring (triggered once, then fades) ──
    Rectangle {
        id: pulseRing
        anchors.centerIn: parent
        width: 48
        height: 48
        radius: 24
        color: "transparent"
        border.color: orbRoot.accentColor
        border.width: 2
        opacity: 0
        visible: opacity > 0

        SequentialAnimation {
            id: pulseAnim
            // Scale up and fade out
            ParallelAnimation {
                NumberAnimation { target: pulseRing; property: "width"; from: 40; to: 64; duration: 300; easing.type: Easing.OutCubic }
                NumberAnimation { target: pulseRing; property: "height"; from: 40; to: 64; duration: 300; easing.type: Easing.OutCubic }
                NumberAnimation { target: pulseRing; property: "opacity"; from: 0.6; to: 0.0; duration: 300; easing.type: Easing.OutCubic }
            }
        }
    }

    // ── State label (shown on hover) ──
    Rectangle {
        id: labelPill
        anchors.right: orbBody.left
        anchors.rightMargin: 8
        anchors.verticalCenter: orbBody.verticalCenter
        width: labelText.implicitWidth + 16
        height: 22
        radius: 11
        color: Qt.rgba(0.04, 0.05, 0.08, 0.92)
        border.color: Qt.rgba(1, 1, 1, 0.1)
        border.width: 1
        opacity: 0
        visible: opacity > 0

        Text {
            id: labelText
            anchors.centerIn: parent
            text: orbRoot.presenceLabel
            color: orbRoot.accentColor
            font.pixelSize: 9
            font.bold: true
            font.letterSpacing: 0.8
            textFormat: Text.PlainText
        }

        Behavior on opacity { NumberAnimation { duration: 150 } }
    }

    // ── Interaction ──
    MouseArea {
        id: orbMouse
        anchors.fill: parent
        anchors.margins: -4 // Slightly larger hit area
        cursorShape: Qt.PointingHandCursor
        hoverEnabled: true

        onEntered: {
            orbBody.scale = 1.08
            labelPill.opacity = 1.0
        }
        onExited: {
            orbBody.scale = 1.0
            labelPill.opacity = 0.0
        }
        onClicked: {
            // Brief scale feedback
            clickAnim.start()
            orbRoot.orbClicked()
        }
    }

    // Brief click feedback animation (NOT continuous)
    SequentialAnimation {
        id: clickAnim
        NumberAnimation { target: orbBody; property: "scale"; to: 0.92; duration: 80; easing.type: Easing.InQuad }
        NumberAnimation { target: orbBody; property: "scale"; to: 1.0; duration: 120; easing.type: Easing.OutBack }
    }

    // ── Pulse trigger ──
    onPulseActiveChanged: {
        if (pulseActive) {
            pulseAnim.start()
            // Auto-reset after animation
            pulseResetTimer.start()
        }
    }

    Timer {
        id: pulseResetTimer
        interval: 350
        repeat: false
        onTriggered: orbRoot.pulseActive = false
    }

    // Hover scale behavior
    Behavior on scale { NumberAnimation { duration: 150; easing.type: Easing.OutCubic } }
}
