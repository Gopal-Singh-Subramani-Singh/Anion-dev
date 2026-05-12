import QtQuick 2.15
import QtQuick.Window 2.15
import QtQuick.Controls 2.15
import QtQuick.Layouts 1.15
import "."

Window {
    id: win
    width: 1180
    height: 780
    visible: true
    title: "ANION · Intelligent OS"
    color: "transparent"
    flags: Qt.Window | Qt.FramelessWindowHint

    readonly property var tokens: DesignTokens

    function toggleVisibility() {
        if (win.visible) {
            win.hide()
        } else {
            win.show()
            win.requestActivate()
            backend.openAssistantChat()
        }
    }

    Rectangle {
        anchors.fill: parent
        radius: tokens.radiusWindow
        color: tokens.windowBg
        border.color: tokens.windowBorder
        border.width: tokens.borderThin
        clip: true

        DragHandler {
            onActiveChanged: if (active) win.startSystemMove()
        }
    }

    // Resize handle
    Rectangle {
        width: 20
        height: 20
        anchors.right: parent.right
        anchors.bottom: parent.bottom
        color: "transparent"
        
        Canvas {
            anchors.fill: parent
            anchors.margins: 4
            onPaint: {
                var ctx = getContext("2d")
                ctx.strokeStyle = "#4a6090"
                ctx.lineWidth = 2
                ctx.beginPath()
                ctx.moveTo(width, 0)
                ctx.lineTo(0, height)
                ctx.moveTo(width, height/2)
                ctx.lineTo(width/2, height)
                ctx.stroke()
            }
        }
        
        DragHandler {
            onActiveChanged: if (active) win.startSystemResize(Qt.RightEdge | Qt.BottomEdge)
        }
        MouseArea {
            anchors.fill: parent
            cursorShape: Qt.SizeFDiagCursor
            acceptedButtons: Qt.NoButton
        }
    }

    // ── Shortcuts ──
    Shortcut { sequence: "Ctrl+L"; onActivated: inputBar.forceActiveFocus() }
    Shortcut { sequence: "Esc"; onActivated: { win.toggleVisibility() } }
    Shortcut { sequence: "Ctrl+P"; onActivated: backend.pinSelected() }
    Shortcut { sequence: "Ctrl+Shift+P"; onActivated: backend.clearPins() }
    Shortcut { sequence: "Ctrl+["; onActivated: leftDrawer.isOpen = !leftDrawer.isOpen }
    Shortcut { sequence: "Ctrl+]"; onActivated: rightDrawer.isOpen = !rightDrawer.isOpen }

    // ══════════════════════════════════════
    // TOAST
    // ══════════════════════════════════════
    Rectangle {
        id: toast
        anchors.horizontalCenter: parent.horizontalCenter
        y: tokens.spaceSM; z: 999; opacity: 0.0
        width: Math.min(parent.width - 40, 560)
        height: toastLabel.implicitHeight + tokens.spaceXXL
        radius: tokens.radiusXL
        color: tokens.bgOverlay
        border.color: tokens.accentPrimary
        property string message: ""
        Text { id: toastLabel; anchors.fill: parent; anchors.margins: tokens.panelPadding; text: toast.message; color: "#d0e0ff"; wrapMode: Text.Wrap; font.pixelSize: tokens.fontBody }
        Behavior on opacity { NumberAnimation { duration: tokens.motionNormal } }
        function show(msg) { toast.message = msg; toast.opacity = 1.0; hideTimer.restart() }
        Timer { id: hideTimer; interval: 2200; onTriggered: toast.opacity = 0.0 }
        Connections { target: backend; function onErrorToast(msg) { toast.show(msg) } }
    }

    // ══════════════════════════════════════
    // PHASE E: AMBIENT PRESENCE BAR
    // ══════════════════════════════════════
    AmbientPresenceBar {
        id: ambientPresenceBar
        anchors.horizontalCenter: parent.horizontalCenter
        anchors.top: parent.top
        anchors.topMargin: 6
        z: 800

        anionStatus: backend.ambientAnionStatus
        workspaceLabel: backend.ambientWorkspaceLabel
        sessionDuration: backend.ambientSessionDuration
        focusContext: backend.ambientFocusContext
        hasNudge: backend.ambientHasNudge
        nudgePreview: backend.ambientNudgePreview
        isThinking: backend.ambientIsThinking
        presenceColor: backend.ambientPresenceColor

        onBarClicked: backend.ambientBarClicked()
        onNudgeDismissed: backend.dismissAmbientNudge()
    }

    // ══════════════════════════════════════
    // TOP CONTROLS (Collapsible Panel Toggles)
    // ══════════════════════════════════════
    Row {
        anchors.top: parent.top
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.margins: tokens.spaceLG
        spacing: tokens.spaceSM
        z: 100
        
        Rectangle {
            width: 32; height: 32; radius: 16
            color: leftDrawer.isOpen ? tokens.accentPrimaryBg : "transparent"
            border.color: leftDrawer.isOpen ? tokens.accentPrimary : tokens.borderThin
            Text { anchors.centerIn: parent; text: "☰"; color: tokens.textMuted; font.pixelSize: 14 }
            MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: leftDrawer.isOpen = !leftDrawer.isOpen }
        }
        
        Item { width: parent.width - 80 } // spacer
        
        Rectangle {
            width: 32; height: 32; radius: 16
            color: rightDrawer.isOpen ? tokens.accentPrimaryBg : "transparent"
            border.color: rightDrawer.isOpen ? tokens.accentPrimary : tokens.borderThin
            Text { anchors.centerIn: parent; text: "◩"; color: tokens.textMuted; font.pixelSize: 14 }
            MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: rightDrawer.isOpen = !rightDrawer.isOpen }
        }
    }

    // ══════════════════════════════════════
    // MAIN LAYOUT
    // ══════════════════════════════════════
    RowLayout {
        anchors.fill: parent
        anchors.topMargin: tokens.space3XL
        anchors.bottomMargin: tokens.footerHeight + tokens.spaceLG
        anchors.leftMargin: tokens.spaceLG
        anchors.rightMargin: tokens.spaceLG
        spacing: tokens.spaceLG

        // LEFT PANEL (System Context)
        ContextDrawer {
            id: leftDrawer
            Layout.fillHeight: true
            title: "System Context"
            
            ColumnLayout {
                anchors.fill: parent
                spacing: tokens.spaceLG
                
                Text { text: "Active Goals"; color: tokens.accentGoals; font.pixelSize: tokens.fontCaption; font.bold: true }
                ListView {
                    Layout.fillWidth: true; Layout.fillHeight: true
                    model: goalsModel; spacing: 4; clip: true
                    delegate: Text { text: "• " + title; color: tokens.textSecondary; font.pixelSize: tokens.fontBody; elide: Text.ElideRight; width: ListView.view.width }
                }
                
                Rectangle { Layout.fillWidth: true; height: 1; color: tokens.borderThin }
                
                Text { text: "Recent Memory"; color: tokens.accentMemory; font.pixelSize: tokens.fontCaption; font.bold: true }
                ListView {
                    Layout.fillWidth: true; Layout.fillHeight: true
                    model: memoryModel; spacing: 4; clip: true
                    delegate: Text { text: "• " + key + ": " + value; color: tokens.textSecondary; font.pixelSize: tokens.fontBody; elide: Text.ElideRight; width: ListView.view.width }
                }
            }
        }

        // CENTER (Assistant Surface)
        Item {
            Layout.fillWidth: true
            Layout.fillHeight: true

            ColumnLayout {
                anchors.centerIn: parent
                width: Math.min(800, parent.width)
                height: parent.height
                spacing: tokens.spaceLG

                AssistantView {
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    chatModel: assistantChatModel
                    pendingPlanId: backend.assistantPendingPlanId
                    // Let AssistantView access the global context property directly
                }

                SuggestionChip {
                    Layout.alignment: Qt.AlignHCenter
                    // Only show first suggestion if it exists
                    text: suggestionFeedModel.rowCount() > 0 ? backend.suggestionFeedData(0, "content") : ""
                    onClicked: {
                        if (text !== "") {
                            backend.sendAssistantMessage(text);
                        }
                    }
                }

                InputBar {
                    id: inputBar
                    Layout.fillWidth: true
                    onAccepted: function(text) {
                        backend.sendAssistantMessage(text)
                    }
                }
            }
        }

        // RIGHT PANEL (Workspace)
        ContextDrawer {
            id: rightDrawer
            Layout.fillHeight: true
            title: "Workspace Context"
            
            ColumnLayout {
                anchors.fill: parent
                spacing: tokens.spaceLG
                
                Text { text: "Recent Activity"; color: tokens.accentPrimary; font.pixelSize: tokens.fontCaption; font.bold: true }
                ListView {
                    Layout.fillWidth: true; Layout.fillHeight: true
                    model: activityModel; spacing: 4; clip: true
                    delegate: Text { text: "[" + timestamp + "] " + event; color: tokens.textSecondary; font.pixelSize: tokens.fontBody; elide: Text.ElideRight; width: ListView.view.width }
                }
            }
        }
    }

    // -------------------------------------------------------------------------
    // DISCONNECTED STATE OVERLAY
    // -------------------------------------------------------------------------
    Rectangle {
        anchors.fill: parent
        color: Qt.rgba(0.04, 0.05, 0.08, 0.85)
        visible: backend.status.indexOf("not reachable") >= 0
        z: 50
        
        ColumnLayout {
            anchors.centerIn: parent
            spacing: tokens.spaceLG
            Text { text: "⚠️"; font.pixelSize: 32; Layout.alignment: Qt.AlignHCenter }
            Text { 
                text: "System Offline" 
                color: tokens.error; font.pixelSize: tokens.fontSubheading; font.bold: true; font.letterSpacing: 1.5 
                Layout.alignment: Qt.AlignHCenter 
            }
            Text { 
                text: "Attempting to reconnect…" 
                color: tokens.textTertiary; font.pixelSize: tokens.fontBody
                Layout.alignment: Qt.AlignHCenter
                SequentialAnimation on opacity {
                    loops: Animation.Infinite
                    NumberAnimation { from: 0.4; to: 1.0; duration: 1200 }
                    NumberAnimation { from: 1.0; to: 0.4; duration: 1200 }
                }
            }
        }
        MouseArea { anchors.fill: parent; onClicked: {} }
    }

    // -------------------------------------------------------------------------
    // PROACTIVE SITUATION BULLETIN
    // -------------------------------------------------------------------------
    Rectangle {
        id: bulletinPill
        anchors.bottom: bottomDiag.top
        anchors.horizontalCenter: parent.horizontalCenter
        anchors.bottomMargin: 12
        width: Math.min(parent.width - 40, bulletinText.implicitWidth + 40)
        height: 32
        radius: 16
        color: Qt.rgba(0.12, 0.15, 0.22, 0.85)
        border.color: Qt.rgba(1, 1, 1, 0.08)
        border.width: 1
        clip: true
        visible: backend.situationBulletin !== ""

        RowLayout {
            anchors.fill: parent
            anchors.leftMargin: 12; anchors.rightMargin: 12
            spacing: 8
            Text { text: "✨"; font.pixelSize: 12; opacity: 0.8 }
            Text {
                id: bulletinText
                text: backend.situationBulletin
                color: "#9ab4e0"
                font.pixelSize: 12
                font.letterSpacing: 0.2
                elide: Text.ElideRight
                Layout.fillWidth: true
            }
        }
        Behavior on width { NumberAnimation { duration: 300; easing.type: Easing.OutCubic } }
    }

    // ══════════════════════════════════════
    // PHASE 13: FLOATING ASSISTANT PRESENCE ORB
    // ══════════════════════════════════════
    AssistantOrb {
        id: assistantOrb
        anchors.right: parent.right
        anchors.rightMargin: 16
        anchors.bottom: bottomDiag.top
        anchors.bottomMargin: 12
        z: 500

        presenceState: backend.presenceState
        accentColor: backend.presenceAccentColor
        glowIntensity: backend.presenceGlowIntensity
        presenceScale: backend.presenceScale
        presenceOpacity: backend.presenceOpacity
        presenceLabel: backend.presenceLabel
        degraded: backend.presenceDegraded

        onOrbClicked: backend.presenceOrbClicked()
    }

    Connections {
        target: backend
        function onPresencePulseTriggered() { assistantOrb.pulseActive = true }
    }

    // ══════════════════════════════════════
    // SUBTLE FOOTER
    // ══════════════════════════════════════
    Rectangle {
        id: bottomDiag
        anchors.left: parent.left; anchors.right: parent.right; anchors.bottom: parent.bottom
        height: tokens.footerHeight
        color: Qt.rgba(0.04, 0.05, 0.08, 0.92)
        z: 99
        border.color: Qt.rgba(1, 1, 1, 0.05)
        border.width: tokens.borderThin
        radius: tokens.radiusWindow
        
        Rectangle {
            anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top
            height: parent.radius
            color: parent.color
        }

        RowLayout {
            anchors.verticalCenter: parent.verticalCenter
            anchors.left: parent.left; anchors.right: parent.right
            anchors.margins: tokens.cardPadding; spacing: tokens.spaceLG

            Item { Layout.preferredWidth: 2; height: tokens.cardPadding }
            Text { text: "👁"; color: tokens.textPlaceholder; font.pixelSize: tokens.fontCaption; opacity: 0.8 }
            Text {
                text: backend.activeWindowContext
                color: tokens.textTertiary
                font.pixelSize: tokens.fontCaption
                maximumLineCount: 1
                elide: Text.ElideRight
                Layout.maximumWidth: 150
            }

            Item { Layout.fillWidth: true }

            Text { text: "🤖"; font.pixelSize: tokens.fontCaption; color: tokens.textPlaceholder }
            ComboBox {
                id: modelBox; Layout.preferredWidth: 150; height: 24
                model: backend.modelList; editable: false
                background: Rectangle { color: "transparent" }
                contentItem: Text { text: modelBox.displayText; color: tokens.textTertiary; font.pixelSize: tokens.fontCaption; verticalAlignment: Text.AlignVCenter }
                Component.onCompleted: { if (backend.currentModel && backend.modelList && backend.modelList.length > 0) { var idx = backend.modelList.indexOf(backend.currentModel); if (idx >= 0) modelBox.currentIndex = idx } }
                Connections {
                    target: backend
                    function onModelListChanged() { if (backend.currentModel && backend.modelList && backend.modelList.length > 0) { var idx = backend.modelList.indexOf(backend.currentModel); if (idx >= 0) modelBox.currentIndex = idx } }
                    function onCurrentModelChanged() { if (backend.currentModel && backend.modelList && backend.modelList.length > 0) { var idx = backend.modelList.indexOf(backend.currentModel); if (idx >= 0) modelBox.currentIndex = idx } }
                }
                onActivated: backend.switchModel(modelBox.textAt(index))
            }
            
            Item { Layout.preferredWidth: tokens.spaceSM; height: tokens.cardPadding }

            Rectangle {
                width: 6; height: 6; radius: 3
                color: backend.status.indexOf("connected") >= 0 ? tokens.success : tokens.error
                Layout.alignment: Qt.AlignVCenter
                SequentialAnimation on opacity {
                    loops: Animation.Infinite
                    NumberAnimation { from: 1; to: 0.3; duration: 1000 }
                    NumberAnimation { from: 0.3; to: 1; duration: 1000 }
                }
            }
            Text {
                visible: backend.systemActivity !== ""
                text: "⟳ " + backend.systemActivity
                color: tokens.accentPrimary
                font.pixelSize: tokens.fontMeta
                opacity: activityPulse.running ? 1.0 : 0.6
                Layout.preferredWidth: 120
                elide: Text.ElideRight
                SequentialAnimation on opacity {
                    id: activityPulse
                    running: backend.systemActivity !== ""
                    loops: Animation.Infinite
                    NumberAnimation { from: 0.4; to: 1.0; duration: 600 }
                    NumberAnimation { from: 1.0; to: 0.4; duration: 600 }
                }
            }
            Text { text: backend.status; color: tokens.textPlaceholder; font.pixelSize: tokens.fontCaption; elide: Text.ElideRight; Layout.preferredWidth: 60; visible: backend.systemActivity === "" }
            MiniSparkline { label: "CPU"; valueText: backend.cpuText; series: backend.cpuSeries }
            MiniSparkline { label: "RAM"; valueText: backend.ramText; series: backend.ramSeries }
            MiniSparkline { visible: backend.hasBattery; label: "BAT"; valueText: backend.batText; series: backend.batSeries }
        }
    }
}
