// AmbientPresenceBar.qml — Phase E: Persistent Ambient Presence Surface
//
// A slim, floating top capsule that provides continuous Anion presence
// while the full assistant is closed. Shows concise state: status,
// workspace, session duration, focus context, and nudge indicator.
//
// Design principles:
//   - Does NOT steal focus or keyboard
//   - Does NOT behave like a notification
//   - Updates only on backend signal change
//   - Lightweight: no heavy animations, no continuous redraws
//   - Feels like part of the system, not a widget

import QtQuick 2.15
import QtQuick.Layouts 1.15
import "."

Rectangle {
    id: ambientBar

    // ── Geometry ──
    width: barContent.implicitWidth + 32
    height: 30
    radius: 15
    z: 900  // Below modal overlays, above normal content

    // ── Visual ──
    color: Qt.rgba(0.04, 0.05, 0.08, 0.88)
    border.color: Qt.rgba(1, 1, 1, 0.06)
    border.width: 1

    // ── Subtle drop shadow via outer glow ──
    Rectangle {
        anchors.fill: parent
        anchors.margins: -1
        radius: parent.radius + 1
        color: "transparent"
        border.color: Qt.rgba(0, 0, 0, 0.3)
        border.width: 1
        z: -1
    }

    // ── Signals ──
    signal barClicked()
    signal nudgeDismissed()

    // ── Properties bound from backend ──
    property string anionStatus: "available"
    property string workspaceLabel: "default"
    property string sessionDuration: "just now"
    property string focusContext: "Desktop"
    property bool hasNudge: false
    property string nudgePreview: ""
    property bool isThinking: false
    property string presenceColor: "#4a8cff"

    // ── Hover state ──
    property bool isHovered: false

    // Smooth transitions on property changes
    Behavior on width { NumberAnimation { duration: DesignTokens.motionNormal; easing.type: Easing.OutCubic } }
    Behavior on opacity { NumberAnimation { duration: DesignTokens.motionFast } }

    // ── Content Row ──
    RowLayout {
        id: barContent
        anchors.centerIn: parent
        spacing: 10

        // 1. Status indicator dot
        PresenceStatusIndicator {
            id: statusDot
            anionStatus: ambientBar.anionStatus
            accentColor: ambientBar.presenceColor
            hasNudge: ambientBar.hasNudge
            Layout.alignment: Qt.AlignVCenter
        }

        // 2. "Anion" label + status
        Text {
            text: "Anion"
            color: Qt.rgba(1, 1, 1, 0.7)
            font.pixelSize: DesignTokens.fontMeta
            font.bold: true
            font.letterSpacing: 0.6
            Layout.alignment: Qt.AlignVCenter
        }

        // Separator
        Rectangle {
            width: 1; height: 12
            color: Qt.rgba(1, 1, 1, 0.08)
            Layout.alignment: Qt.AlignVCenter
        }

        // 3. Workspace label
        PresenceContextLabel {
            icon: "◫"
            label: ambientBar.workspaceLabel
            labelColor: DesignTokens.accentWorkspace
            maxLabelWidth: 90
            Layout.alignment: Qt.AlignVCenter
        }

        // Separator
        Rectangle {
            width: 1; height: 12
            color: Qt.rgba(1, 1, 1, 0.08)
            Layout.alignment: Qt.AlignVCenter
        }

        // 4. Session duration
        PresenceContextLabel {
            icon: "⏱"
            label: ambientBar.sessionDuration
            labelColor: DesignTokens.textMuted
            maxLabelWidth: 60
            Layout.alignment: Qt.AlignVCenter
        }

        // Separator
        Rectangle {
            width: 1; height: 12
            color: Qt.rgba(1, 1, 1, 0.08)
            Layout.alignment: Qt.AlignVCenter
        }

        // 5. Focus context (active file/app)
        PresenceContextLabel {
            icon: "◉"
            label: ambientBar.focusContext
            labelColor: DesignTokens.textTertiary
            maxLabelWidth: 130
            Layout.alignment: Qt.AlignVCenter
        }

        // 6. Nudge preview (only when a nudge is active)
        Rectangle {
            visible: ambientBar.hasNudge && ambientBar.nudgePreview !== ""
            width: nudgeRow.implicitWidth + 12
            height: 18
            radius: 9
            color: Qt.rgba(1.0, 0.42, 0.24, 0.12)
            border.color: Qt.rgba(1.0, 0.42, 0.24, 0.25)
            border.width: 1
            Layout.alignment: Qt.AlignVCenter

            RowLayout {
                id: nudgeRow
                anchors.centerIn: parent
                spacing: 4

                Text {
                    text: "✦"
                    font.pixelSize: 8
                    color: "#ff6a3d"
                    opacity: 0.9
                }

                Text {
                    text: ambientBar.nudgePreview
                    font.pixelSize: DesignTokens.fontMicro
                    color: "#ff9a6d"
                    elide: Text.ElideRight
                    maximumLineCount: 1
                    Layout.maximumWidth: 160
                }
            }

            // Dismiss nudge on right-click
            MouseArea {
                anchors.fill: parent
                acceptedButtons: Qt.RightButton
                cursorShape: Qt.PointingHandCursor
                onClicked: ambientBar.nudgeDismissed()
            }

            Behavior on opacity { NumberAnimation { duration: DesignTokens.motionNormal } }
        }

        // 7. Thinking indicator
        Text {
            visible: ambientBar.isThinking
            text: "⟳"
            font.pixelSize: DesignTokens.fontMeta
            color: "#a855f7"
            Layout.alignment: Qt.AlignVCenter

            SequentialAnimation on opacity {
                running: ambientBar.isThinking
                loops: Animation.Infinite
                NumberAnimation { from: 0.4; to: 1.0; duration: 600; easing.type: Easing.InOutSine }
                NumberAnimation { from: 1.0; to: 0.4; duration: 600; easing.type: Easing.InOutSine }
            }
        }
    }

    // ── Hover glow border ──
    Rectangle {
        anchors.fill: parent
        radius: parent.radius
        color: "transparent"
        border.color: ambientBar.presenceColor
        border.width: ambientBar.isHovered ? 1 : 0
        opacity: ambientBar.isHovered ? 0.3 : 0

        Behavior on opacity { NumberAnimation { duration: DesignTokens.motionMicro } }
        Behavior on border.width { NumberAnimation { duration: DesignTokens.motionMicro } }
    }

    // ── Interaction ──
    MouseArea {
        anchors.fill: parent
        cursorShape: Qt.PointingHandCursor
        hoverEnabled: true
        acceptedButtons: Qt.LeftButton

        onEntered: ambientBar.isHovered = true
        onExited: ambientBar.isHovered = false

        onClicked: {
            clickFeedback.start()
            ambientBar.barClicked()
        }
    }

    // Brief click feedback
    SequentialAnimation {
        id: clickFeedback
        NumberAnimation { target: ambientBar; property: "scale"; to: 0.97; duration: 60; easing.type: Easing.InQuad }
        NumberAnimation { target: ambientBar; property: "scale"; to: 1.0; duration: 100; easing.type: Easing.OutBack }
    }

    // ── Tooltip on hover ──
    Rectangle {
        id: tooltip
        anchors.top: ambientBar.bottom
        anchors.topMargin: 6
        anchors.horizontalCenter: ambientBar.horizontalCenter
        width: tooltipText.implicitWidth + 16
        height: tooltipText.implicitHeight + 10
        radius: 6
        color: Qt.rgba(0.06, 0.08, 0.12, 0.95)
        border.color: Qt.rgba(1, 1, 1, 0.08)
        border.width: 1
        opacity: ambientBar.isHovered ? 1.0 : 0.0
        visible: opacity > 0

        Text {
            id: tooltipText
            anchors.centerIn: parent
            text: "Click to open Anion assistant"
            color: DesignTokens.textTertiary
            font.pixelSize: DesignTokens.fontMicro
        }

        Behavior on opacity { NumberAnimation { duration: DesignTokens.motionFast } }
    }
}
