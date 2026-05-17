// ui/Main.qml — Anion OS · Phase 14: Premium UX Polish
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

    // ── Phase 14: Design token aliases for readability ──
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

    // ── Resizing Logic ──
    // Resize handle
    Rectangle {
        width: 20
        height: 20
        anchors.right: parent.right
        anchors.bottom: parent.bottom
        color: "transparent"
        
        // Visual indicator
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
            acceptedButtons: Qt.NoButton // let DragHandler handle the drag
        }
    }

    // ── Shortcuts ──
    Shortcut { sequence: "Ctrl+L"; onActivated: q.forceActiveFocus() }
    Shortcut { sequence: "Esc"; onActivated: { 
        if (q.text !== "") {
            q.text = ""
            q.forceActiveFocus()
        } else {
            win.toggleVisibility()
        }
    } }
    Shortcut { sequence: "Ctrl+P"; onActivated: backend.pinSelected() }
    Shortcut { sequence: "Ctrl+Shift+P"; onActivated: backend.clearPins() }
    Shortcut { sequence: "Ctrl+1"; onActivated: { tabStack.currentIndex = 0; backend.setActiveTab(0) } }
    Shortcut { sequence: "Ctrl+2"; onActivated: { tabStack.currentIndex = 1; backend.setActiveTab(1); backend.refreshGoals() } }
    Shortcut { sequence: "Ctrl+3"; onActivated: { tabStack.currentIndex = 2; backend.setActiveTab(2); backend.refreshMemory() } }
    Shortcut { sequence: "Ctrl+4"; onActivated: { tabStack.currentIndex = 3; backend.setActiveTab(3); backend.refreshEvents(); backend.refreshSummaries() } }
    Shortcut { sequence: "Ctrl+5"; onActivated: { tabStack.currentIndex = 4; backend.setActiveTab(4); backend.refreshWorkspaces() } }
    Shortcut { sequence: "Ctrl+6"; onActivated: { tabStack.currentIndex = 5; backend.setActiveTab(5); backend.refreshSuggestionFeed() } }
    Shortcut { sequence: "Ctrl+7"; onActivated: { tabStack.currentIndex = 6; backend.setActiveTab(6); backend.openAssistantChat() } }
    Shortcut { sequence: "Ctrl+8"; onActivated: { tabStack.currentIndex = 7; backend.setActiveTab(7); backend.refreshModelHub() } }
    Shortcut { sequence: "Ctrl+9"; onActivated: { tabStack.currentIndex = 8; backend.setActiveTab(8) } }

    // ── Removed Background Grid ──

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
    // MASSIVE COMMAND INPUT
    // ══════════════════════════════════════
    Rectangle {
        id: topBar
        anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top
        height: tokens.topBarHeight
        color: "transparent"
        z: 10

        RowLayout {
            anchors.fill: parent
            anchors.margins: tokens.spaceXL
            spacing: tokens.spaceLG

            Text { 
                text: "✨"
                color: tokens.accentPrimary
                font.pixelSize: tokens.iconHero
                opacity: 0.8 
                Layout.alignment: Qt.AlignVCenter
            }
            
            TextField {
                id: q
                Layout.fillWidth: true
                Layout.fillHeight: true
                placeholderText: "Ask Anion or search files… (Ctrl+L)"
                color: tokens.textWhite
                selectionColor: tokens.accentPrimaryMuted
                placeholderTextColor: tokens.textPlaceholder
                background: null
                focus: true
                font.pixelSize: tokens.fontHeading
                font.weight: tokens.fontWeightLight
                verticalAlignment: TextInput.AlignVCenter
                
                Keys.onDownPressed: { if (results.count > 0) { results.currentIndex = Math.min(results.currentIndex + 1, results.count - 1); results.forceActiveFocus() } }
                Keys.onUpPressed: { if (results.count > 0) { results.currentIndex = Math.max(results.currentIndex - 1, 0); results.forceActiveFocus() } }
                Keys.onEscapePressed: { q.text = ""; q.forceActiveFocus() }
                
                onAccepted: {
                    debounce.stop()
                    if (Qt.inputModifiers & Qt.ControlModifier)
                        backend.searchFilesSemantic(q.text)
                    else
                        backend.runIntent(q.text)
                }
                
                Timer { id: debounce; interval: 170; repeat: false; onTriggered: backend.searchFiles(q.text) }
                onTextChanged: debounce.restart()
            }
        }
        
        // Subtle divider separating search from content
        Rectangle {
            anchors.left: parent.left; anchors.right: parent.right; anchors.bottom: parent.bottom; height: 1
            anchors.leftMargin: tokens.spaceXL; anchors.rightMargin: tokens.spaceXL
            color: Qt.rgba(1, 1, 1, 0.05)
        }
    }



    // ══════════════════════════════════════

    // ══════════════════════════════════════
    // PHASE D: ASSISTANT-FIRST MAIN LAYOUT
    // ══════════════════════════════════════
    
    Button {
        id: toggleTabsBtn
        anchors.top: topBar.bottom
        anchors.left: parent.left
        anchors.margins: tokens.spaceLG
        text: "☰ System Panels"
        z: 100
        onClicked: systemDrawer.open()
    }

    Drawer {
        id: systemDrawer
        width: parent.width * 0.85
        height: parent.height - topBar.height - bottomDiag.height
        y: topBar.height
        edge: Qt.LeftEdge
        background: Rectangle {
            color: tokens.bgElevated
            border.color: tokens.borderThin
        }
        
        ColumnLayout {
            anchors.fill: parent
            anchors.margins: tokens.spaceLG
            
            // Re-inserted Tabs
    // FLOATING TAB PILLS
    // ══════════════════════════════════════
    Row {
        id: tabStrip
        Layout.alignment: Qt.AlignHCenter
        
        
        spacing: tokens.spaceSM
        z: 10

        Repeater {
            model: [
                { icon: "⚡", label: "SPOTLIGHT", accent: "#4a8cff" },
                { icon: "🎯", label: "GOALS", accent: "#ff6a3d" },
                { icon: "🧠", label: "MEMORY", accent: "#a855f7" },
                { icon: "🔍", label: "CONTEXT", accent: "#00ff88" },
                { icon: "📂", label: "WORKSPACE", accent: "#22d3ee" },
                { icon: "💡", label: "SUGGEST", accent: "#fbbf24" },
                { icon: "💬", label: "ASSIST", accent: "#34d399" },
                { icon: "🧩", label: "MODELS", accent: "#e879f9" },
                { icon: "🧬", label: "BRAIN", accent: "#06b6d4" }
            ]
            delegate: Rectangle {
                width: tokens.tabPillWidth; height: tokens.tabPillHeight; radius: tokens.radiusPill
                
                // Helper properties to handle accent color decomposition
                property real aR: modelData.accent === "#4a8cff" ? 0.29 : (modelData.accent === "#ff6a3d" ? 1 : (modelData.accent === "#00ff88" ? 0 : 0.66))
                property real aG: modelData.accent === "#4a8cff" ? 0.55 : (modelData.accent === "#ff6a3d" ? 0.42 : (modelData.accent === "#00ff88" ? 1 : 0.33))
                property real aB: modelData.accent === "#4a8cff" ? 1 : (modelData.accent === "#ff6a3d" ? 0.24 : (modelData.accent === "#00ff88" ? 0.53 : 0.97))
                
                property bool isActive: tabStack.currentIndex === index
                
                color: isActive ? Qt.rgba(aR, aG, aB, 0.15) : Qt.rgba(1, 1, 1, 0.03)
                border.width: tokens.borderThin
                border.color: isActive ? Qt.rgba(aR, aG, aB, 0.4) : "transparent"

                Behavior on color { ColorAnimation { duration: tokens.motionFast } }
                Behavior on border.color { ColorAnimation { duration: tokens.motionFast } }

                Row {
                    anchors.centerIn: parent; spacing: tokens.spaceSM
                    Text { text: modelData.icon; font.pixelSize: tokens.iconMD; anchors.verticalCenter: parent.verticalCenter; opacity: isActive ? 1.0 : 0.6 }
                    Text {
                        text: modelData.label; font.pixelSize: tokens.fontCaption; font.bold: true; font.letterSpacing: tokens.letterSpacingLabel
                        color: isActive ? tokens.textWhite : tokens.textMuted
                        anchors.verticalCenter: parent.verticalCenter
                        Behavior on color { ColorAnimation { duration: tokens.motionFast } }
                    }
                }
                MouseArea {
                    anchors.fill: parent; cursorShape: Qt.PointingHandCursor
                    hoverEnabled: true
                    onEntered: if (!isActive) parent.color = Qt.rgba(1, 1, 1, 0.08)
                    onExited: if (!isActive) parent.color = Qt.rgba(1, 1, 1, 0.03)
                    onClicked: { 
                        tabStack.currentIndex = index; backend.setActiveTab(index); 
                        if (index === 1) backend.refreshGoals(); 
                        if (index === 2) backend.refreshMemory();
                        if (index === 3) { backend.refreshEvents(); backend.refreshSummaries() }
                        if (index === 4) backend.refreshWorkspaces();
                        if (index === 5) backend.refreshSuggestionFeed();
                        if (index === 6) backend.openAssistantChat();
                        if (index === 7) backend.refreshModelHub();
                        // No specific refresh needed for Brain tab (8) yet
                    }
                }
            }
        }
    }

    // ══════════════════════════════════════
    // CONTENT STACK  (each tab scrollable)
    // ══════════════════════════════════════
    StackLayout {
        id: tabStack
        Layout.fillWidth: true; Layout.fillHeight: true
        currentIndex: 0

        // ════════════════════════════════
        // TAB 0: SPOTLIGHT
        // ════════════════════════════════
        Flickable {
            contentHeight: spotlightCol.implicitHeight + 40
            clip: true
            boundsBehavior: Flickable.StopAtBounds
            ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }

            ColumnLayout {
                id: spotlightCol
                width: parent.width - 40
                x: 20
                y: 16
                spacing: 12

                // ── Pinned Context (compact bar) ──
                Rectangle {
                    Layout.fillWidth: true
                    Layout.preferredHeight: pinnedContent.implicitHeight + 20
                    radius: 12; color: "#0a0f1a"; border.color: "#141e35"

                    ColumnLayout {
                        id: pinnedContent
                        anchors.fill: parent; anchors.margins: 10
                        spacing: 6

                        RowLayout {
                            Layout.fillWidth: true; spacing: 8
                            Text { text: "📌 PINNED CONTEXT"; color: "#4a8cff"; font.pixelSize: 10; font.bold: true; font.letterSpacing: 1.2 }
                            Item { Layout.fillWidth: true }
                            Text {
                                text: backend.selectedPath.length > 0 ? backend.selectedPath.split("/").slice(-1)[0] : "(no selection)"
                                color: "#3a5a8a"; font.pixelSize: 10; elide: Text.ElideRight
                            }
                            Button {
                                text: "Pin"
                                onClicked: {
                                    if (results && results.currentIndex >= 0)
                                        backend.pinResultAt(results.currentIndex)
                                    else
                                        backend.pinSelected()
                                }
                                enabled: backend.selectedPath.length > 0 || (results && results.currentIndex >= 0)
                            }
                            Button { text: "Clear"; onClicked: backend.clearPins() }
                        }

                        // Horizontal flow of pinned items
                        Flow {
                            Layout.fillWidth: true
                            spacing: 6
                            visible: backend.pinnedModel ? backend.pinnedModel.rowCount() > 0 : false

                            Repeater {
                                model: backend.pinnedModel
                                delegate: Rectangle {
                                    width: pinText.implicitWidth + 40
                                    height: 26; radius: 13
                                    color: "#0a1a30"
                                    border.color: "#1a2a4a"

                                    Row {
                                        anchors.centerIn: parent; spacing: 4
                                        Text { text: "📌"; font.pixelSize: 9 }
                                        Text { id: pinText; text: (path || "").split("/").slice(-1)[0]; color: "#6a9ad0"; font.pixelSize: 10; elide: Text.ElideRight }
                                        Text {
                                            text: "✕"; color: "#4a6090"; font.pixelSize: 10
                                            MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: backend.unpinAt(index) }
                                        }
                                    }
                                }
                            }
                        }
                    }
                }

                // ── Two-column: Results + Preview ──
                RowLayout {
                    Layout.fillWidth: true
                    Layout.preferredHeight: 380
                    spacing: 12

                    // FILE RESULTS
                    Rectangle {
                        Layout.fillWidth: true; Layout.fillHeight: true
                        Layout.preferredWidth: 1
                        radius: 12; color: "#0a0f1a"; border.color: "#141e35"

                        ColumnLayout {
                            anchors.fill: parent; anchors.margins: 12; spacing: 8

                            RowLayout {
                                Layout.fillWidth: true
                                Text { text: "FILE RESULTS"; color: "#4a8cff"; font.pixelSize: 10; font.bold: true; font.letterSpacing: 1.2 }
                                Item { Layout.fillWidth: true }
                                Text { text: results.count > 0 ? results.count + " hits" : ""; color: "#2a4060"; font.pixelSize: 10 }
                            }

                            Item {
                                Layout.fillWidth: true; Layout.fillHeight: true

                                Text { anchors.centerIn: parent; visible: results.count === 0; text: q.text.length > 0 ? "No results" : "Type to search…"; color: "#1a2a4a"; font.pixelSize: 12 }

                                ListView {
                                    id: results; anchors.fill: parent; clip: true
                                    model: resultsModel; spacing: 3; focus: true
                                    Keys.onReturnPressed: { if (currentIndex >= 0) backend.openResultAt(currentIndex) }
                                    onCurrentIndexChanged: { if (currentIndex >= 0) backend.openResultAt(currentIndex) }

                                    delegate: Rectangle {
                                        width: results.width; height: 44; radius: 8
                                        color: ListView.isCurrentItem ? "#0c1628" : "#080c16"
                                        border.color: ListView.isCurrentItem ? "#1a3060" : "#0c1020"
                                        MouseArea { anchors.fill: parent; onClicked: results.currentIndex = index }
                                        ColumnLayout {
                                            anchors.fill: parent; anchors.margins: 8; spacing: 2
                                            Text { text: path; color: "#a0bae0"; elide: Text.ElideMiddle; font.pixelSize: 11; Layout.fillWidth: true }
                                            RowLayout {
                                                spacing: 10
                                                Text { text: Number(score).toFixed(3); color: "#2a4060"; font.pixelSize: 9; font.family: "monospace" }
                                                Text { text: role + (language ? "/" + language : ""); color: "#2a4060"; font.pixelSize: 9 }
                                            }
                                        }
                                    }
                                }
                            }
                        }
                    }

                    // PREVIEW
                    Rectangle {
                        Layout.fillWidth: true; Layout.fillHeight: true
                        Layout.preferredWidth: 1
                        radius: 12; color: "#0a0f1a"; border.color: "#141e35"

                        ColumnLayout {
                            anchors.fill: parent; anchors.margins: 12; spacing: 8

                            RowLayout {
                                Layout.fillWidth: true
                                Text { text: "PREVIEW"; color: "#4a8cff"; font.pixelSize: 10; font.bold: true; font.letterSpacing: 1.2 }
                                Item { Layout.fillWidth: true }
                                Button { text: "Reveal"; enabled: backend.selectedPath.length > 0; onClicked: backend.revealSelectedFile() }
                                Button { text: "Open"; enabled: backend.selectedPath.length > 0; onClicked: backend.openSelectedFile() }
                            }

                            ScrollView {
                                Layout.fillWidth: true; Layout.fillHeight: true
                                TextArea {
                                    text: backend.preview; readOnly: true; wrapMode: TextArea.Wrap
                                    color: "#7a98c0"; font.pixelSize: 11; font.family: "monospace"
                                    background: Rectangle { color: "#060810"; radius: 8 }
                                    selectByMouse: true
                                }
                            }
                        }
                    }
                }

                // ── Ask AI bar ──
                Rectangle {
                    Layout.fillWidth: true; height: 44; radius: 12
                    color: "#0a0f1a"; border.color: "#141e35"

                    RowLayout {
                        anchors.fill: parent; anchors.margins: 10; spacing: 8
                        Text { text: "✨ ASK AI"; color: "#a855f7"; font.pixelSize: 10; font.bold: true; font.letterSpacing: 1.2 }
                        Text { text: "(type a question in the search bar above, then click)"; color: "#2a3a5a"; font.pixelSize: 10 }
                        Item { Layout.fillWidth: true }
                        Button { text: "Ask (with Pinned Context)"; enabled: q && q.text && q.text.trim().length > 0; onClicked: backend.runIntent(q.text) }
                    }
                }

                // ── Intent result ──
                Rectangle {
                    Layout.fillWidth: true
                    Layout.preferredHeight: 100
                    radius: 12; color: "#0a0f1a"; border.color: "#141e35"
                    visible: backend.intentText.length > 0

                    ColumnLayout {
                        anchors.fill: parent; anchors.margins: 12; spacing: 6
                        Text { text: "INTENT RESULT"; color: "#ff6a3d"; font.pixelSize: 10; font.bold: true; font.letterSpacing: 1.2 }
                        ScrollView {
                            Layout.fillWidth: true; Layout.fillHeight: true
                            TextArea {
                                text: backend.intentText; readOnly: true; wrapMode: TextArea.Wrap
                                color: "#7a98c0"; font.pixelSize: 11; font.family: "monospace"
                                background: Rectangle { color: "#060810"; radius: 8 }
                                selectByMouse: true
                            }
                        }
                    }
                }

                // ── Two-column: Activity + Undo ──
                RowLayout {
                    Layout.fillWidth: true
                    Layout.preferredHeight: 200
                    spacing: 12

                    // ACTIVITY
                    Rectangle {
                        Layout.fillWidth: true; Layout.fillHeight: true
                        Layout.preferredWidth: 1
                        radius: 12; color: "#0a0f1a"; border.color: "#141e35"

                        ColumnLayout {
                            anchors.fill: parent; anchors.margins: 12; spacing: 6

                            RowLayout {
                                Layout.fillWidth: true
                                Text { text: "ACTIVITY FEED"; color: "#4a8cff"; font.pixelSize: 10; font.bold: true; font.letterSpacing: 1.2 }
                                Item { Layout.fillWidth: true }
                                Button { text: "↻"; onClicked: backend.refreshActivity() }
                            }

                            ListView {
                                id: activity
                                Layout.fillWidth: true; Layout.fillHeight: true; clip: true
                                model: activityModel; spacing: 2

                                delegate: Rectangle {
                                    width: activity.width; height: 32; radius: 6
                                    color: "#080c16"; border.color: "#0c1420"
                                    ColumnLayout {
                                        anchors.fill: parent; anchors.margins: 6; spacing: 1
                                        Text { text: "[" + timestamp + "] " + source + ": " + event; color: "#6a8ac0"; elide: Text.ElideRight; font.pixelSize: 9; Layout.fillWidth: true }
                                        Text { text: meta; color: "#2a4060"; elide: Text.ElideRight; font.pixelSize: 8; Layout.fillWidth: true }
                                    }
                                }
                            }
                        }
                    }

                    // UNDO
                    Rectangle {
                        Layout.fillWidth: true; Layout.fillHeight: true
                        Layout.preferredWidth: 1
                        radius: 12; color: "#0a0f1a"; border.color: "#141e35"

                        ColumnLayout {
                            anchors.fill: parent; anchors.margins: 12; spacing: 6

                            RowLayout {
                                Layout.fillWidth: true
                                Text { text: "UNDO HISTORY"; color: "#ff6a3d"; font.pixelSize: 10; font.bold: true; font.letterSpacing: 1.2 }
                                Item { Layout.fillWidth: true }
                                Button { text: "↻"; onClicked: backend.refreshUndo() }
                            }

                            ListView {
                                id: undoList
                                Layout.fillWidth: true; Layout.fillHeight: true; clip: true
                                model: undoModel; spacing: 2

                                Text { anchors.centerIn: parent; visible: undoList.count === 0; text: "No undo hints"; color: "#1a2a4a"; font.pixelSize: 10 }

                                delegate: Rectangle {
                                    width: undoList.width; height: 30; radius: 6
                                    color: "#080c16"; border.color: "#0c1420"
                                    RowLayout {
                                        anchors.fill: parent; anchors.margins: 6; spacing: 6
                                        Text { Layout.fillWidth: true; text: command; color: "#6a8ac0"; elide: Text.ElideRight; font.pixelSize: 9; font.family: "monospace" }
                                        Button { text: "Copy"; onClicked: { Qt.application.clipboard.setText(command); toast.show("Copied") } }
                                    }
                                }
                            }
                        }
                    }
                }

                // Bottom spacer
                Item { Layout.fillWidth: true; height: 50 } // Extra space for footer
            }
        }

        // ════════════════════════════════
        // TAB 1: GOALS & PLANNING
        // ════════════════════════════════
        Flickable {
            contentHeight: goalsCol.implicitHeight + 40
            clip: true
            boundsBehavior: Flickable.StopAtBounds
            ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }

            ColumnLayout {
                id: goalsCol
                width: parent.width - 40
                x: 20
                y: 16
                spacing: 12

                // ── Add Goal ──
                Rectangle {
                    Layout.fillWidth: true; height: 56; radius: 12
                    color: "#0a0f1a"; border.color: "#1a1410"

                    RowLayout {
                        anchors.fill: parent; anchors.margins: 10; spacing: 8
                        Text { text: "🎯"; font.pixelSize: 16 }
                        TextField {
                            id: goalInput; Layout.fillWidth: true
                            placeholderText: "New goal…"; color: "#d0e0ff"; placeholderTextColor: "#2a3a5a"; font.pixelSize: 12
                            background: Rectangle { color: "#080c18"; radius: 8; border.color: "#141e35" }
                            onAccepted: { if (goalInput.text.trim().length > 0) { backend.addGoal(goalInput.text.trim(), goalPriority.value); goalInput.text = "" } }
                        }
                        SpinBox { id: goalPriority; from: 1; to: 10; value: 5; editable: true }
                        Rectangle {
                            width: 70; height: 32; radius: 8
                            color: goalInput.text.trim().length > 0 ? "#ff6a3d" : "#1a1410"
                            Behavior on color { ColorAnimation { duration: 200 } }
                            Text { anchors.centerIn: parent; text: "ADD"; color: "#fff"; font.pixelSize: 10; font.bold: true; font.letterSpacing: 1 }
                            MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: { if (goalInput.text.trim().length > 0) { backend.addGoal(goalInput.text.trim(), goalPriority.value); goalInput.text = "" } } }
                        }
                    }
                }

                // ── Two-column: Goals list + Plan steps ──
                RowLayout {
                    Layout.fillWidth: true
                    Layout.preferredHeight: 500
                    spacing: 12

                    // GOALS
                    Rectangle {
                        Layout.fillWidth: true; Layout.fillHeight: true
                        Layout.preferredWidth: 1
                        radius: 12; color: "#0a0f1a"; border.color: "#141e35"

                        ColumnLayout {
                            anchors.fill: parent; anchors.margins: 12; spacing: 8

                            RowLayout {
                                Layout.fillWidth: true
                                Text { text: "GOALS"; color: "#ff6a3d"; font.pixelSize: 10; font.bold: true; font.letterSpacing: 1.2 }
                                Item { Layout.fillWidth: true }
                                Text { text: goalsList.count > 0 ? goalsList.count + " total" : ""; color: "#2a4060"; font.pixelSize: 10 }
                                Button { text: "↻"; onClicked: backend.refreshGoals() }
                            }

                            Item {
                                Layout.fillWidth: true; Layout.fillHeight: true
                                Text { anchors.centerIn: parent; visible: goalsList.count === 0; text: "No goals yet"; color: "#1a2a4a"; font.pixelSize: 12 }

                                ListView {
                                    id: goalsList; anchors.fill: parent; clip: true
                                    model: goalsModel; spacing: 4

                                    delegate: Rectangle {
                                        width: goalsList.width; height: 58; radius: 10
                                        color: goalsList.currentIndex === index ? "#0c1628" : "#080c16"
                                        border.color: status === "done" ? "#0a3a1a" : (goalsList.currentIndex === index ? "#1a3060" : "#0c1420")
                                        MouseArea { anchors.fill: parent; onClicked: goalsList.currentIndex = index }

                                        RowLayout {
                                            anchors.fill: parent; anchors.margins: 10; spacing: 8

                                            Rectangle {
                                                width: 8; height: 8; radius: 4
                                                color: status === "done" ? "#00ff88" : "#ff6a3d"
                                                SequentialAnimation on opacity {
                                                    loops: status === "active" ? Animation.Infinite : 1
                                                    running: status === "active"
                                                    NumberAnimation { from: 1; to: 0.3; duration: 800 }
                                                    NumberAnimation { from: 0.3; to: 1; duration: 800 }
                                                }
                                            }

                                            ColumnLayout {
                                                Layout.fillWidth: true; spacing: 3
                                                Text { text: title; color: "#b0c8e8"; font.pixelSize: 12; font.bold: true; elide: Text.ElideRight; Layout.fillWidth: true }
                                                RowLayout {
                                                    spacing: 10
                                                    Text { text: "P" + priority; color: "#ff6a3d"; font.pixelSize: 9; font.bold: true }
                                                    Text { text: status.toUpperCase(); color: status === "done" ? "#00ff88" : "#4a6090"; font.pixelSize: 9 }
                                                    Text { text: "#" + goalId; color: "#1a2a4a"; font.pixelSize: 9 }
                                                }
                                            }

                                            Rectangle {
                                                width: 44; height: 24; radius: 6; visible: status !== "done"
                                                color: "#0a2a1a"
                                                Text { anchors.centerIn: parent; text: "✓"; color: "#00ff88"; font.pixelSize: 11 }
                                                MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: backend.markGoalDone(goalId) }
                                            }
                                            Rectangle {
                                                width: 44; height: 24; radius: 6
                                                color: "#0a0a2a"
                                                Text { anchors.centerIn: parent; text: "Plan"; color: "#a855f7"; font.pixelSize: 10 }
                                                MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: backend.planGoal(goalId) }
                                            }
                                        }
                                    }
                                }
                            }
                        }
                    }

                    // PLAN STEPS
                    Rectangle {
                        Layout.fillWidth: true; Layout.fillHeight: true
                        Layout.preferredWidth: 1
                        radius: 12; color: "#0a0f1a"; border.color: "#141e35"

                        ColumnLayout {
                            anchors.fill: parent; anchors.margins: 12; spacing: 8

                            RowLayout {
                                Layout.fillWidth: true
                                Text { text: "PLAN STEPS"; color: "#a855f7"; font.pixelSize: 10; font.bold: true; font.letterSpacing: 1.2 }
                                Item { Layout.fillWidth: true }
                                Text { text: planStepsList.count > 0 ? planStepsList.count + " steps" : ""; color: "#2a4060"; font.pixelSize: 10 }
                            }

                            Item {
                                Layout.fillWidth: true; Layout.fillHeight: true
                                Text { anchors.centerIn: parent; visible: planStepsList.count === 0; text: "Select goal → Plan"; color: "#1a2a4a"; font.pixelSize: 12 }

                                ListView {
                                    id: planStepsList; anchors.fill: parent; clip: true
                                    model: planModel; spacing: 6

                                    delegate: Rectangle {
                                        width: planStepsList.width; height: stepCol.implicitHeight + 20; radius: 10
                                        color: "#080c16"; border.color: stepStatus === "done" ? "#0a3a1a" : "#0c1420"

                                        ColumnLayout {
                                            id: stepCol
                                            anchors.fill: parent; anchors.margins: 10; spacing: 4

                                            RowLayout {
                                                spacing: 6
                                                Rectangle {
                                                    width: 24; height: 24; radius: 12
                                                    color: stepStatus === "done" ? "#00ff88" : (stepStatus === "running" ? "#ff9800" : "#4a8cff")
                                                    Text { anchors.centerIn: parent; text: (seq + 1).toString(); color: "#060810"; font.pixelSize: 10; font.bold: true }
                                                }
                                                Text { text: actionType; color: "#6a8ac0"; font.pixelSize: 10; font.bold: true }
                                                Rectangle {
                                                    width: sLbl.width + 12; height: 18; radius: 9
                                                    color: stepStatus === "done" ? "#0a2a1a" : "#0a1020"
                                                    Text { id: sLbl; anchors.centerIn: parent; text: stepStatus.toUpperCase(); color: stepStatus === "done" ? "#00ff88" : "#4a6090"; font.pixelSize: 8; font.letterSpacing: 0.8 }
                                                }
                                                Item { Layout.fillWidth: true }
                                            }

                                            Rectangle {
                                                Layout.fillWidth: true; height: cTxt.implicitHeight + 10; radius: 6
                                                color: "#060810"; visible: command.length > 0
                                                Text { id: cTxt; anchors.fill: parent; anchors.margins: 5; text: "$ " + command; color: "#00ff88"; font.pixelSize: 10; font.family: "monospace"; wrapMode: Text.Wrap }
                                            }

                                            Text { Layout.fillWidth: true; text: result; color: "#3a5a80"; font.pixelSize: 9; wrapMode: Text.Wrap; visible: result.length > 0; maximumLineCount: 3; elide: Text.ElideRight }
                                        }
                                    }
                                }
                            }
                        }
                    }
                }

                Item { Layout.fillWidth: true; height: 20 }
            }
        }

        // ════════════════════════════════
        // TAB 2: MEMORY BANK
        // ════════════════════════════════
        Flickable {
            contentHeight: memCol.implicitHeight + 40
            clip: true
            boundsBehavior: Flickable.StopAtBounds
            ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }

            ColumnLayout {
                id: memCol
                width: parent.width - 40
                x: 20
                y: 16
                spacing: 12

                // ── Add Memory ──
                Rectangle {
                    Layout.fillWidth: true; height: 56; radius: 12
                    color: "#0a0f1a"; border.color: "#140a20"

                    RowLayout {
                        anchors.fill: parent; anchors.margins: 10; spacing: 8
                        Text { text: "🧠"; font.pixelSize: 16 }
                        TextField {
                            id: memKeyInput; Layout.preferredWidth: 150
                            placeholderText: "Key"; color: "#d0e0ff"; placeholderTextColor: "#2a3a5a"; font.pixelSize: 12
                            background: Rectangle { color: "#080c18"; radius: 8; border.color: "#141e35" }
                        }
                        TextField {
                            id: memValueInput; Layout.fillWidth: true
                            placeholderText: "Value"; color: "#d0e0ff"; placeholderTextColor: "#2a3a5a"; font.pixelSize: 12
                            background: Rectangle { color: "#080c18"; radius: 8; border.color: "#141e35" }
                            onAccepted: {
                                if (memKeyInput.text.trim().length > 0 && memValueInput.text.trim().length > 0) {
                                    backend.addMemory(memKeyInput.text.trim(), memValueInput.text.trim(), memCatInput.text.trim() || "general")
                                    memKeyInput.text = ""; memValueInput.text = ""
                                }
                            }
                        }
                        TextField {
                            id: memCatInput; Layout.preferredWidth: 100
                            placeholderText: "Category"; color: "#d0e0ff"; placeholderTextColor: "#2a3a5a"; text: "general"; font.pixelSize: 12
                            background: Rectangle { color: "#080c18"; radius: 8; border.color: "#141e35" }
                        }
                        Rectangle {
                            width: 64; height: 32; radius: 8
                            color: (memKeyInput.text.trim().length > 0 && memValueInput.text.trim().length > 0) ? "#a855f7" : "#140a20"
                            Behavior on color { ColorAnimation { duration: 200 } }
                            Text { anchors.centerIn: parent; text: "SAVE"; color: "#fff"; font.pixelSize: 10; font.bold: true; font.letterSpacing: 1 }
                            MouseArea {
                                anchors.fill: parent; cursorShape: Qt.PointingHandCursor
                                onClicked: {
                                    if (memKeyInput.text.trim().length > 0 && memValueInput.text.trim().length > 0) {
                                        backend.addMemory(memKeyInput.text.trim(), memValueInput.text.trim(), memCatInput.text.trim() || "general")
                                        memKeyInput.text = ""; memValueInput.text = ""
                                    }
                                }
                            }
                        }
                    }
                }

                // ── Memory list ──
                Rectangle {
                    Layout.fillWidth: true
                    Layout.preferredHeight: 500
                    radius: 12; color: "#0a0f1a"; border.color: "#141e35"

                    ColumnLayout {
                        anchors.fill: parent; anchors.margins: 12; spacing: 8

                        RowLayout {
                            Layout.fillWidth: true
                            Text { text: "MEMORY BANK"; color: "#a855f7"; font.pixelSize: 10; font.bold: true; font.letterSpacing: 1.2 }
                            Item { Layout.fillWidth: true }
                            Text { text: memoryList.count > 0 ? memoryList.count + " entries" : ""; color: "#2a4060"; font.pixelSize: 10 }
                            Button { text: "↻"; onClicked: backend.refreshMemory() }
                        }

                        Item {
                            Layout.fillWidth: true; Layout.fillHeight: true
                            Text { anchors.centerIn: parent; visible: memoryList.count === 0; text: "No memories stored"; color: "#1a2a4a"; font.pixelSize: 12 }

                            ListView {
                                id: memoryList; anchors.fill: parent; clip: true
                                model: memoryModel; spacing: 4

                                delegate: Rectangle {
                                    width: memoryList.width; height: mDel.implicitHeight + 20; radius: 10
                                    color: "#080c16"; border.color: "#0c1420"

                                    ColumnLayout {
                                        id: mDel
                                        anchors.fill: parent; anchors.margins: 10; spacing: 4

                                        RowLayout {
                                            Layout.fillWidth: true; spacing: 6

                                            Rectangle {
                                                width: kLbl.width + 14; height: 22; radius: 11; color: "#0a1a3a"
                                                Text { id: kLbl; anchors.centerIn: parent; text: memKey; color: "#4a8cff"; font.pixelSize: 10; font.bold: true }
                                            }

                                            Rectangle {
                                                width: cLbl.width + 10; height: 18; radius: 9; color: "#0a2a1a"; visible: category.length > 0
                                                Text { id: cLbl; anchors.centerIn: parent; text: category; color: "#00ff88"; font.pixelSize: 8 }
                                            }

                                            Item { Layout.fillWidth: true }
                                            Text { text: updatedAt; color: "#1a2a4a"; font.pixelSize: 8; visible: updatedAt.length > 0 }

                                            Rectangle {
                                                width: 24; height: 24; radius: 12; color: "#1a0a0a"
                                                Text { anchors.centerIn: parent; text: "✕"; color: "#ff4444"; font.pixelSize: 10 }
                                                MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: backend.deleteMemory(memKey) }
                                            }
                                        }

                                        Rectangle {
                                            Layout.fillWidth: true; height: vTxt.implicitHeight + 10; radius: 6; color: "#060810"
                                            Text { id: vTxt; anchors.fill: parent; anchors.margins: 5; text: memValue; color: "#6a8ac0"; font.pixelSize: 10; wrapMode: Text.Wrap }
                                        }
                                    }
                                }
                            }
                        }
                    }
                }

                Item { Layout.fillWidth: true; height: 20 }
            }
        } // end Memory Tab Flickable

        // ════════════════════════════════
        // TAB 3: CONTEXT TREE
        // ════════════════════════════════
        Flickable {
            contentHeight: ctxCol.implicitHeight + 40
            clip: true
            boundsBehavior: Flickable.StopAtBounds
            ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }

            ColumnLayout {
                id: ctxCol
                width: parent.width - 40
                x: 20
                y: 16
                spacing: 12

                // ── CT Search Bar ──
                Rectangle {
                    Layout.fillWidth: true; height: 56; radius: 12
                    color: "#0a0f1a"; border.color: "#0a1a14"

                    RowLayout {
                        anchors.fill: parent; anchors.margins: 10; spacing: 8
                        Text { text: "🔍"; font.pixelSize: 16 }
                        TextField {
                            id: ctSearchInput; Layout.fillWidth: true
                            placeholderText: "Search context tree..."; color: "#d0e0ff"; placeholderTextColor: "#2a3a5a"; font.pixelSize: 12
                            background: Rectangle { color: "#080c18"; radius: 8; border.color: "#141e35" }
                            onAccepted: { 
                                if (ctSearchInput.text.trim().length > 0) {
                                    backend.searchCT(ctSearchInput.text.trim(), ctModeKw.checked ? "keyword" : "hybrid")
                                    tabStack.currentIndex = 0 // jump back to spotlight to see results
                                    backend.setActiveTab(0)
                                } 
                            }
                        }
                        
                        // Mode toggles
                        RadioButton {
                            id: ctModeKw; text: "Keyword"
                            checked: true
                            contentItem: Text { text: parent.text; color: parent.checked ? "#00ff88" : "#4a6090"; font.pixelSize: 10 }
                        }
                        RadioButton {
                            id: ctModeHyb; text: "Hybrid"
                            contentItem: Text { text: parent.text; color: parent.checked ? "#00ff88" : "#4a6090"; font.pixelSize: 10 }
                        }
                        
                        Rectangle {
                            width: 64; height: 32; radius: 8
                            color: ctSearchInput.text.trim().length > 0 ? "#00ff88" : "#0a1a14"
                            Text { anchors.centerIn: parent; text: "SEARCH"; color: "#060810"; font.pixelSize: 10; font.bold: true; font.letterSpacing: 1 }
                            MouseArea {
                                anchors.fill: parent; cursorShape: Qt.PointingHandCursor
                                onClicked: {
                                    if (ctSearchInput.text.trim().length > 0) {
                                        backend.searchCT(ctSearchInput.text.trim(), ctModeKw.checked ? "keyword" : "hybrid")
                                        tabStack.currentIndex = 0 // jump back to spotlight to see results
                                        backend.setActiveTab(0)
                                    }
                                }
                            }
                        }
                    }
                }

                // ── Two-column: Events + context Preview ──
                RowLayout {
                    Layout.fillWidth: true
                    Layout.preferredHeight: 380
                    spacing: 12

                    // EVENTS
                    Rectangle {
                        Layout.fillWidth: true; Layout.fillHeight: true
                        Layout.preferredWidth: 1.5
                        radius: 12; color: "#0a0f1a"; border.color: "#141e35"

                        ColumnLayout {
                            anchors.fill: parent; anchors.margins: 12; spacing: 8

                            RowLayout {
                                Layout.fillWidth: true
                                Text { text: "EVENTS LOGGER"; color: "#00ff88"; font.pixelSize: 10; font.bold: true; font.letterSpacing: 1.2 }
                                Item { Layout.fillWidth: true }
                                Text { text: eventsList.count > 0 ? eventsList.count + " events" : ""; color: "#2a4060"; font.pixelSize: 10 }
                                Button { text: "↻"; onClicked: backend.refreshEvents() }
                            }

                            Item {
                                Layout.fillWidth: true; Layout.fillHeight: true

                                ListView {
                                    id: eventsList; anchors.fill: parent; clip: true
                                    model: eventsModel; spacing: 4

                                    delegate: Rectangle {
                                        width: eventsList.width; height: evCol.implicitHeight + 16; radius: 8
                                        color: "#080c16"; border.color: "#0c1420"
                                        
                                        ColumnLayout {
                                            id: evCol
                                            anchors.fill: parent; anchors.margins: 8; spacing: 4
                                            
                                            RowLayout {
                                                Layout.fillWidth: true; spacing: 6
                                                Rectangle {
                                                    width: srcLbl.width + 12; height: 16; radius: 8
                                                    color: source === "terminal" ? "#0a1a10" : (source === "system" ? "#1a0a0a" : (source === "ai" ? "#0a0a1a" : "#1a1a0full"))
                                                    Text { 
                                                        id: srcLbl; anchors.centerIn: parent; text: source.toUpperCase()
                                                        color: source === "terminal" ? "#00ff88" : (source === "system" ? "#ff4444" : (source === "ai" ? "#4a8cff" : "#a855f7"))
                                                        font.pixelSize: 8; font.bold: true
                                                    }
                                                }
                                                Text { text: timestamp; color: "#2a4060"; font.pixelSize: 9 }
                                                Text { text: "• " + event; color: "#e0eaff"; font.pixelSize: 10; elide: Text.ElideRight; Layout.fillWidth: true; font.bold: true }
                                            }
                                            
                                            Text { visible: meta.length > 0; Layout.fillWidth: true; text: meta; color: "#6a8ac0"; font.pixelSize: 9; wrapMode: Text.Wrap; maximumLineCount: 3; elide: Text.ElideRight; font.family: "monospace" }
                                        }
                                    }
                                }
                            }
                        }
                    }

                    // CONTEXT PREVIEW
                    Rectangle {
                        Layout.fillWidth: true; Layout.fillHeight: true
                        Layout.preferredWidth: 1
                        radius: 12; color: "#0a0f1a"; border.color: "#141e35"

                        ColumnLayout {
                            anchors.fill: parent; anchors.margins: 12; spacing: 8

                            RowLayout {
                                Layout.fillWidth: true
                                Text { text: "AI RECENT CONTEXT"; color: "#4a8cff"; font.pixelSize: 10; font.bold: true; font.letterSpacing: 1.2 }
                                Item { Layout.fillWidth: true }
                                Button { text: "Refresh"; onClicked: backend.previewContext() }
                            }

                            ScrollView {
                                Layout.fillWidth: true; Layout.fillHeight: true
                                TextArea {
                                    text: backend.preview; readOnly: true; wrapMode: TextArea.Wrap
                                    color: "#a0bae0"; font.pixelSize: 10; font.family: "monospace"
                                    background: Rectangle { color: "#060810"; radius: 8 }
                                    selectByMouse: true
                                }
                            }
                        }
                    }
                } // End Rows

                // ── Context Snapshots Timeline ──
                Rectangle {
                    Layout.fillWidth: true
                    Layout.preferredHeight: Math.min(300, Math.max(100, snapList.count * 48 + 50))
                    radius: 12; color: "#0a0f1a"; border.color: "#141e35"

                    ColumnLayout {
                        anchors.fill: parent; anchors.margins: 12; spacing: 8

                        RowLayout {
                            Layout.fillWidth: true
                            Text { text: "CONTEXT SNAPSHOTS"; color: "#00ff88"; font.pixelSize: 10; font.bold: true; font.letterSpacing: 1.2 }
                            Item { Layout.fillWidth: true }
                            Text { text: snapList.count > 0 ? snapList.count + " snapshots" : ""; color: "#2a4060"; font.pixelSize: 10 }
                            Button { text: "↻"; onClicked: backend.refreshContextSnapshots() }
                        }

                        Item {
                            Layout.fillWidth: true; Layout.fillHeight: true
                            Text { anchors.centerIn: parent; visible: snapList.count === 0; text: "No context snapshots captured"; color: "#1a2a4a"; font.pixelSize: 12 }

                            ListView {
                                id: snapList; anchors.fill: parent; clip: true
                                model: contextSnapshotModel; spacing: 4

                                delegate: Rectangle {
                                    width: snapList.width; height: 44; radius: 8
                                    color: "#080c16"; border.color: "#0c1420"

                                    RowLayout {
                                        anchors.fill: parent; anchors.margins: 8; spacing: 8

                                        Rectangle {
                                            width: 6; height: 6; radius: 3
                                            color: snapApp.length > 0 ? "#00ff88" : "#2a3a5a"
                                        }

                                        ColumnLayout {
                                            Layout.fillWidth: true; spacing: 2
                                            Text { text: snapApp + (snapTitle.length > 0 ? " — " + snapTitle : ""); color: "#d0e0ff"; font.pixelSize: 10; elide: Text.ElideRight; Layout.fillWidth: true }
                                            Text { text: snapTs; color: "#3a5a80"; font.pixelSize: 8 }
                                        }

                                        Text { visible: snapFile.length > 0; text: "📎"; font.pixelSize: 10 }

                                        Rectangle {
                                            width: 50; height: 22; radius: 11
                                            color: "#0a0a1a"
                                            Text { anchors.centerIn: parent; text: "INSPECT"; color: "#4a8cff"; font.pixelSize: 8; font.bold: true }
                                            MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: backend.inspectSnapshot(snapId) }
                                        }
                                    }
                                }
                            }
                        }
                    }
                }

                // ── Summaries List ──
                Rectangle {
                    Layout.fillWidth: true
                    Layout.preferredHeight: 300
                    radius: 12; color: "#0a0f1a"; border.color: "#141e35"

                    ColumnLayout {
                        anchors.fill: parent; anchors.margins: 12; spacing: 8

                        RowLayout {
                            Layout.fillWidth: true
                            Text { text: "STORED SUMMARIES"; color: "#a855f7"; font.pixelSize: 10; font.bold: true; font.letterSpacing: 1.2 }
                            Item { Layout.fillWidth: true }
                            Button { text: "↻"; onClicked: backend.refreshSummaries() }
                        }

                        Item {
                            Layout.fillWidth: true; Layout.fillHeight: true
                            Text { anchors.centerIn: parent; visible: summaryList.count === 0; text: "No summaries stored"; color: "#1a2a4a"; font.pixelSize: 12 }

                            ListView {
                                id: summaryList; anchors.fill: parent; clip: true
                                model: summaryModel; spacing: 6

                                delegate: Rectangle {
                                    width: summaryList.width; height: sumCol.implicitHeight + 16; radius: 10
                                    color: "#080c16"; border.color: "#0c1420"

                                    ColumnLayout {
                                        id: sumCol
                                        anchors.fill: parent; anchors.margins: 10; spacing: 6

                                        Text { text: "[" + createdAt + "]"; color: "#3a5a80"; font.pixelSize: 9 }
                                        Text { Layout.fillWidth: true; text: summary; color: "#b0c8e8"; font.pixelSize: 11; wrapMode: Text.Wrap }
                                    }
                                }
                            }
                        }
                    }
                }

                Item { Layout.fillWidth: true; height: 20 }
            }
        } // End of Context Tab

        // ════════════════════════════════════════
        // TAB 4: WORKSPACE
        // ════════════════════════════════════════
        Flickable {
            contentHeight: wsCol.implicitHeight + 40
            clip: true
            boundsBehavior: Flickable.StopAtBounds
            ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }

            ColumnLayout {
                id: wsCol
                width: parent.width - 40
                x: 20
                y: 16
                spacing: 12

                // ── Active Workspace Header ──
                Rectangle {
                    Layout.fillWidth: true; height: 72; radius: 12
                    color: "#0a0f1a"; border.color: "#0e2a3a"

                    RowLayout {
                        anchors.fill: parent; anchors.margins: 14; spacing: 12

                        Rectangle {
                            width: 44; height: 44; radius: 22
                            color: "#22d3ee"; opacity: 0.15
                            Text { anchors.centerIn: parent; text: "📂"; font.pixelSize: 20 }
                        }

                        ColumnLayout {
                            Layout.fillWidth: true; spacing: 2
                            Text {
                                text: backend.activeWorkspaceName || "No Active Workspace"
                                color: "#e0eaff"; font.pixelSize: 14; font.bold: true
                            }
                            Text {
                                text: backend.activeWorkspaceId > 0 ? "ID: " + backend.activeWorkspaceId : "Detection running…"
                                color: "#4a6090"; font.pixelSize: 10
                            }
                        }

                        Rectangle {
                            width: 64; height: 28; radius: 14
                            color: "#0a1a2a"; border.color: "#22d3ee"; border.width: 1
                            Text { anchors.centerIn: parent; text: "REFRESH"; color: "#22d3ee"; font.pixelSize: 9; font.bold: true; font.letterSpacing: 0.8 }
                            MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: backend.refreshWorkspaces() }
                        }
                    }
                }

                // ── Workspace List ──
                Rectangle {
                    Layout.fillWidth: true
                    Layout.preferredHeight: Math.min(280, Math.max(120, wsList.count * 56 + 50))
                    radius: 12; color: "#0a0f1a"; border.color: "#141e35"

                    ColumnLayout {
                        anchors.fill: parent; anchors.margins: 12; spacing: 8

                        RowLayout {
                            Layout.fillWidth: true
                            Text { text: "ALL WORKSPACES"; color: "#22d3ee"; font.pixelSize: 10; font.bold: true; font.letterSpacing: 1.2 }
                            Item { Layout.fillWidth: true }
                            Text { text: wsList.count > 0 ? wsList.count + " total" : ""; color: "#2a4060"; font.pixelSize: 10 }
                        }

                        Item {
                            Layout.fillWidth: true; Layout.fillHeight: true
                            Text { anchors.centerIn: parent; visible: wsList.count === 0; text: "No workspaces detected"; color: "#1a2a4a"; font.pixelSize: 12 }

                            ListView {
                                id: wsList; anchors.fill: parent; clip: true
                                model: workspaceListModel; spacing: 4

                                delegate: Rectangle {
                                    width: wsList.width; height: 52; radius: 10
                                    color: wsActive ? "#0a1a2a" : "#080c16"
                                    border.color: wsActive ? "#22d3ee" : "#0c1420"
                                    border.width: wsActive ? 1 : 0

                                    RowLayout {
                                        anchors.fill: parent; anchors.margins: 10; spacing: 8

                                        Rectangle {
                                            width: 8; height: 8; radius: 4
                                            color: wsActive ? "#22d3ee" : (wsStatus === "active" ? "#00ff88" : "#2a3a5a")
                                        }

                                        ColumnLayout {
                                            Layout.fillWidth: true; spacing: 2
                                            Text { text: wsName; color: "#d0e0ff"; font.pixelSize: 11; font.bold: wsActive; elide: Text.ElideRight; Layout.fillWidth: true }
                                            RowLayout {
                                                spacing: 8
                                                Text { text: wsStatus.toUpperCase(); color: wsStatus === "active" ? "#00ff88" : "#4a6090"; font.pixelSize: 8; font.bold: true }
                                                Text { text: "Score: " + wsScore.toFixed(1); color: "#3a5a80"; font.pixelSize: 8 }
                                                Text { visible: wsPinned; text: "📌"; font.pixelSize: 8 }
                                                Text { text: wsEntityCount + " entities"; color: "#3a5a80"; font.pixelSize: 8 }
                                            }
                                        }

                                        Rectangle {
                                            width: 50; height: 24; radius: 12
                                            color: wsActive ? "#1a0a0a" : "#0a1a2a"
                                            Text { anchors.centerIn: parent; text: wsActive ? "ACTIVE" : "SWITCH"; color: wsActive ? "#4a6090" : "#22d3ee"; font.pixelSize: 8; font.bold: true }
                                            MouseArea {
                                                anchors.fill: parent; cursorShape: Qt.PointingHandCursor
                                                onClicked: {
                                                    if (!wsActive) {
                                                        backend.switchWorkspace(wsId)
                                                    }
                                                    backend.selectWorkspace(wsId)
                                                }
                                            }
                                        }

                                        Rectangle {
                                            width: 24; height: 24; radius: 12
                                            color: wsPinned ? "#1a1a0a" : "#0a0a1a"
                                            Text { anchors.centerIn: parent; text: wsPinned ? "📌" : "📍"; font.pixelSize: 10 }
                                            MouseArea {
                                                anchors.fill: parent; cursorShape: Qt.PointingHandCursor
                                                onClicked: wsPinned ? backend.unpinWorkspace() : backend.pinWorkspace(wsId)
                                            }
                                        }
                                    }
                                }
                            }
                        }
                    }
                }

                // ── Workspace Entities ──
                Rectangle {
                    Layout.fillWidth: true
                    Layout.preferredHeight: Math.min(300, Math.max(100, entList.count * 40 + 50))
                    radius: 12; color: "#0a0f1a"; border.color: "#141e35"

                    ColumnLayout {
                        anchors.fill: parent; anchors.margins: 12; spacing: 8

                        RowLayout {
                            Layout.fillWidth: true
                            Text { text: "WORKSPACE ENTITIES"; color: "#4a8cff"; font.pixelSize: 10; font.bold: true; font.letterSpacing: 1.2 }
                            Item { Layout.fillWidth: true }
                            Text { text: entList.count > 0 ? entList.count + " files" : ""; color: "#2a4060"; font.pixelSize: 10 }
                        }

                        Item {
                            Layout.fillWidth: true; Layout.fillHeight: true
                            Text { anchors.centerIn: parent; visible: entList.count === 0; text: "Select a workspace to view entities"; color: "#1a2a4a"; font.pixelSize: 12 }

                            ListView {
                                id: entList; anchors.fill: parent; clip: true
                                model: workspaceEntityModel; spacing: 3

                                delegate: Rectangle {
                                    width: entList.width; height: 36; radius: 8
                                    color: "#080c16"; border.color: "#0c1420"

                                    RowLayout {
                                        anchors.fill: parent; anchors.margins: 8; spacing: 6

                                        Rectangle {
                                            width: roleLbl2.width + 10; height: 18; radius: 9
                                            color: entityRole === "primary_file" ? "#0a1a10" : "#0a0a1a"
                                            Text { id: roleLbl2; anchors.centerIn: parent; text: entityRole; color: entityRole === "primary_file" ? "#00ff88" : "#4a8cff"; font.pixelSize: 8; font.bold: true }
                                        }

                                        Text { Layout.fillWidth: true; text: entityId; color: "#b0c8e8"; font.pixelSize: 10; elide: Text.ElideMiddle; font.family: "monospace" }
                                        Text { text: entityScore.toFixed(1); color: "#3a5a80"; font.pixelSize: 9 }
                                    }
                                }
                            }
                        }
                    }
                }

                Item { Layout.fillWidth: true; height: 20 }
            }
        } // End Workspace Tab

        // ════════════════════════════════════════
        // TAB 5: SUGGESTIONS (Phase 8B+8C)
        // ════════════════════════════════════════
        Flickable {
            contentHeight: sugCol.implicitHeight + 40
            clip: true
            boundsBehavior: Flickable.StopAtBounds
            ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }

            ColumnLayout {
                id: sugCol
                width: parent.width - 40
                x: 20
                y: 16
                spacing: 12

                // ── Header ──
                Rectangle {
                    Layout.fillWidth: true; height: 56; radius: 12
                    color: "#0a0f1a"; border.color: "#2a1a0a"

                    RowLayout {
                        anchors.fill: parent; anchors.margins: 14; spacing: 10

                        Text { text: "💡"; font.pixelSize: 18 }
                        Text { text: "INTELLIGENT SUGGESTIONS"; color: "#fbbf24"; font.pixelSize: 12; font.bold: true; font.letterSpacing: 1 }
                        Item { Layout.fillWidth: true }
                        Text { text: sugFeedList.count > 0 ? sugFeedList.count + " suggestions" : "None"; color: "#4a6090"; font.pixelSize: 10 }

                        Rectangle {
                            width: 64; height: 28; radius: 14
                            color: "#1a1a0a"; border.color: "#fbbf24"; border.width: 1
                            Text { anchors.centerIn: parent; text: "REFRESH"; color: "#fbbf24"; font.pixelSize: 9; font.bold: true; font.letterSpacing: 0.8 }
                            MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: backend.refreshSuggestionFeed() }
                        }
                    }
                }

                // ── Suggestion List ──
                Rectangle {
                    Layout.fillWidth: true
                    Layout.preferredHeight: Math.min(500, Math.max(120, sugFeedList.count * 110 + 50))
                    radius: 12; color: "#0a0f1a"; border.color: "#141e35"
                    
                    // Quiet Mode Priority Check: suppress visual focus if an intent is actively executing
                    opacity: backend.systemActivity.length > 0 || backend.pendingPlanId.length > 0 ? 0.4 : 1.0
                    Behavior on opacity { NumberAnimation { duration: 300 } }

                    Item {
                        anchors.fill: parent; anchors.margins: 12
                        Text { anchors.centerIn: parent; visible: sugFeedList.count === 0; text: "No suggestions — system is observing"; color: "#1a2a4a"; font.pixelSize: 12 }

                        ListView {
                            id: sugFeedList; anchors.fill: parent; clip: true
                            model: suggestionFeedModel; spacing: 8

                            delegate: Rectangle {
                                id: sugDelegateRoot
                                width: sugFeedList.width; height: sugDel.implicitHeight + 22; radius: 12
                                color: "#080c16"
                                border.color: sugType === "idle_workspace_resume" || sugType === "resume_workspace" ? "#0a2a3a"
                                    : (sugType === "clipboard_available" ? "#2a1a0a"
                                    : (sugType === "suggest_snapshot" ? "#1a0a2a"
                                    : "#0c1420"))
                                border.width: sugConfidence > 0.6 ? 1 : 0

                                property bool sugShowExplain: false

                                ColumnLayout {
                                    id: sugDel
                                    anchors.fill: parent; anchors.margins: 12; spacing: 8

                                    // ── Row 1: Type Badge + Confidence + Timestamp + Actions ──
                                    RowLayout {
                                        Layout.fillWidth: true; spacing: 8

                                        // Type badge
                                        Rectangle {
                                            width: sugTypeLbl.width + 14; height: 22; radius: 11
                                            color: sugType === "idle_workspace_resume" || sugType === "resume_workspace" ? "#0a1a2a"
                                                : (sugType === "clipboard_available" ? "#1a1a0a"
                                                : (sugType === "suggest_snapshot" ? "#1a0a1a"
                                                : (sugType === "suggest_cleanup" ? "#0a1a0a"
                                                : "#0a0a1a")))
                                            Text {
                                                id: sugTypeLbl; anchors.centerIn: parent
                                                text: sugType.toUpperCase().replace(/_/g, " ")
                                                color: sugType === "idle_workspace_resume" || sugType === "resume_workspace" ? "#22d3ee"
                                                    : (sugType === "clipboard_available" ? "#fbbf24"
                                                    : (sugType === "suggest_snapshot" ? "#a855f7"
                                                    : (sugType === "suggest_cleanup" ? "#00ff88"
                                                    : "#6a8ac0")))
                                                font.pixelSize: 7; font.bold: true; font.letterSpacing: 0.3
                                            }
                                        }

                                        // Confidence badge
                                        Rectangle {
                                            width: 56; height: 22; radius: 11
                                            color: sugConfidence >= 0.7 ? "#0a1a10" : (sugConfidence >= 0.4 ? "#1a1a0a" : "#0a0a0a")
                                            border.color: sugConfidence >= 0.7 ? "#00ff88" : (sugConfidence >= 0.4 ? "#fbbf24" : "#4a6090")
                                            border.width: 1

                                            RowLayout {
                                                anchors.centerIn: parent; spacing: 3
                                                Rectangle {
                                                    width: 6; height: 6; radius: 3
                                                    color: sugConfidence >= 0.7 ? "#00ff88" : (sugConfidence >= 0.4 ? "#fbbf24" : "#4a6090")
                                                }
                                                Text {
                                                    text: (sugConfidence * 100).toFixed(0) + "%"
                                                    color: sugConfidence >= 0.7 ? "#00ff88" : (sugConfidence >= 0.4 ? "#fbbf24" : "#4a6090")
                                                    font.pixelSize: 8; font.bold: true
                                                }
                                            }
                                        }

                                        Text { text: sugTs; color: "#2a4060"; font.pixelSize: 9 }
                                        Item { Layout.fillWidth: true }

                                        // ── Action Buttons ──

                                        // Accept
                                        Rectangle {
                                            width: 28; height: 28; radius: 14; color: "#0a1a10"
                                            border.color: "#00ff88"; border.width: 1; opacity: 0.8
                                            Text { anchors.centerIn: parent; text: "✓"; color: "#00ff88"; font.pixelSize: 12; font.bold: true }
                                            MouseArea {
                                                anchors.fill: parent; cursorShape: Qt.PointingHandCursor
                                                hoverEnabled: true
                                                onEntered: parent.opacity = 1.0
                                                onExited: parent.opacity = 0.8
                                                onClicked: backend.acceptSuggestion(index)
                                            }
                                            Behavior on opacity { NumberAnimation { duration: 150 } }
                                        }

                                        // Snooze
                                        Rectangle {
                                            width: 28; height: 28; radius: 14; color: "#0a0a1a"
                                            border.color: "#4a8cff"; border.width: 1; opacity: 0.8
                                            Text { anchors.centerIn: parent; text: "💤"; font.pixelSize: 10 }
                                            MouseArea {
                                                anchors.fill: parent; cursorShape: Qt.PointingHandCursor
                                                hoverEnabled: true
                                                onEntered: parent.opacity = 1.0
                                                onExited: parent.opacity = 0.8
                                                onClicked: backend.snoozeSuggestion(index)
                                            }
                                            Behavior on opacity { NumberAnimation { duration: 150 } }
                                        }

                                        // Dismiss
                                        Rectangle {
                                            width: 28; height: 28; radius: 14; color: "#1a0a0a"
                                            border.color: "#ff4444"; border.width: 1; opacity: 0.6
                                            Text { anchors.centerIn: parent; text: "✕"; color: "#ff4444"; font.pixelSize: 11 }
                                            MouseArea {
                                                anchors.fill: parent; cursorShape: Qt.PointingHandCursor
                                                hoverEnabled: true
                                                onEntered: parent.opacity = 1.0
                                                onExited: parent.opacity = 0.6
                                                onClicked: backend.dismissSuggestion(index)
                                            }
                                            Behavior on opacity { NumberAnimation { duration: 150 } }
                                        }
                                    }

                                    // ── Row 2: Message ──
                                    Text {
                                        Layout.fillWidth: true; text: sugMessage
                                        color: "#b0c8e8"; font.pixelSize: 11; wrapMode: Text.Wrap; maximumLineCount: 3; elide: Text.ElideRight
                                    }

                                    // ── Row 3: Source Rule + Workspace/Device badges ──
                                    RowLayout {
                                        Layout.fillWidth: true; spacing: 8

                                        // Source rule explanation
                                        Rectangle {
                                            visible: sugRule.length > 0
                                            width: ruleLblText.width + 12; height: 18; radius: 9
                                            color: "#06080c"
                                            Text {
                                                id: ruleLblText; anchors.centerIn: parent
                                                text: "⚙ " + sugRule.replace(/_/g, " ")
                                                color: "#3a5a80"; font.pixelSize: 8
                                            }
                                        }

                                        // Workspace resume button
                                        Rectangle {
                                            visible: sugWsId > 0
                                            width: resumeBtn.width + 16; height: 24; radius: 12
                                            color: "#0a1a2a"; border.color: "#22d3ee"
                                            Text { id: resumeBtn; anchors.centerIn: parent; text: "▶ Resume WS"; color: "#22d3ee"; font.pixelSize: 9; font.bold: true }
                                            MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: backend.resumeWorkspace(sugWsId) }
                                        }

                                        Text { visible: sugDevId.length > 0; text: "📱 " + sugDevId; color: "#3a5a80"; font.pixelSize: 9 }

                                        Item { Layout.fillWidth: true }

                                        // Confidence bar (visual)
                                        Rectangle {
                                            width: 60; height: 4; radius: 2; color: "#0c1420"
                                            Rectangle {
                                                width: parent.width * Math.min(1.0, sugConfidence)
                                                height: parent.height; radius: 2
                                                color: sugConfidence >= 0.7 ? "#00ff88" : (sugConfidence >= 0.4 ? "#fbbf24" : "#4a6090")
                                                Behavior on width { NumberAnimation { duration: 300; easing.type: Easing.OutCubic } }
                                            }
                                        }
                                        
                                        RowLayout {
                                            Layout.fillWidth: true
                                            visible: sugExplain !== ""
                                            Rectangle {
                                                width: sugWhyText.implicitWidth + 12; height: 18; radius: 4; color: "#1a1a2e"
                                                Text { id: sugWhyText; anchors.centerIn: parent; text: sugDelegateRoot.sugShowExplain ? "▼ Hide Reasoning" : "(?) Why?"; color: "#a855f7"; font.pixelSize: 9 }
                                                MouseArea {
                                                    anchors.fill: parent; cursorShape: Qt.PointingHandCursor
                                                    onClicked: { sugDelegateRoot.sugShowExplain = !sugDelegateRoot.sugShowExplain; if(sugDelegateRoot.sugShowExplain) backend.requestExplanation(sugId); }
                                                }
                                            }
                                        }
                                        Text {
                                            visible: sugDelegateRoot.sugShowExplain && sugExplain !== ""
                                            Layout.fillWidth: true; text: sugExplain ? sugExplain : "Explanation not available"
                                            color: "#8a9ac0"; font.pixelSize: 10; wrapMode: Text.Wrap; font.italic: true
                                        }
                                    }
                                }
                            }
                        }
                    }
                }

                // ── Plan Approval Section ──
                Rectangle {
                    Layout.fillWidth: true
                    Layout.preferredHeight: planApprovalCol.implicitHeight + 24
                    radius: 12; color: "#0a0f1a"; border.color: backend.pendingPlanId.length > 0 ? "#ff6a3d" : "#141e35"
                    border.width: backend.pendingPlanId.length > 0 ? 2 : 1

                    ColumnLayout {
                        id: planApprovalCol
                        anchors.fill: parent; anchors.margins: 12; spacing: 8

                        RowLayout {
                            Layout.fillWidth: true
                            Text { text: "PLAN APPROVAL"; color: backend.pendingPlanId.length > 0 ? "#ff6a3d" : "#4a6090"; font.pixelSize: 10; font.bold: true; font.letterSpacing: 1.2 }
                            Item { Layout.fillWidth: true }
                            Rectangle {
                                visible: backend.pendingPlanId.length > 0
                                width: sugPidLbl.width + 14; height: 18; radius: 9; color: "#1a0a0a"
                                Text { id: sugPidLbl; anchors.centerIn: parent; text: backend.pendingPlanId.substring(0, 8) + "…"; color: "#ff6a3d"; font.pixelSize: 8; font.family: "monospace" }
                            }
                            Button { text: "↻"; onClicked: backend.refreshPendingPlans() }
                        }

                        // No pending plan
                        Text {
                            visible: backend.pendingPlanId.length === 0
                            text: "No pending plans. Use the command bar to create one."
                            color: "#2a4060"; font.pixelSize: 11
                        }

                        // Pending plan steps
                        Item {
                            visible: backend.pendingPlanId.length > 0
                            Layout.fillWidth: true
                            Layout.preferredHeight: Math.min(200, planStepsList.count * 44 + 10)

                            ListView {
                                id: sugPlanStepsList; anchors.fill: parent; clip: true
                                model: intentPlanModel; spacing: 4

                                delegate: Rectangle {
                                    width: sugPlanStepsList.width; height: sugPlanDel.implicitHeight + 16; radius: 8
                                    color: "#080c16"; border.color: "#1a0a0a"

                                    ColumnLayout {
                                        id: sugPlanDel
                                        anchors.fill: parent; anchors.margins: 8; spacing: 4

                                        RowLayout {
                                            Layout.fillWidth: true; spacing: 6
                                            Text { text: planIntent; color: "#e0eaff"; font.pixelSize: 11; font.bold: true; elide: Text.ElideRight; Layout.fillWidth: true }
                                            Rectangle {
                                                width: sugClsLbl.width + 10; height: 16; radius: 8
                                                color: "#0a0a1a"
                                                Text { id: sugClsLbl; anchors.centerIn: parent; text: planClass; color: "#a855f7"; font.pixelSize: 8; font.bold: true }
                                            }
                                        }

                                        Text {
                                            Layout.fillWidth: true; text: planQuery
                                            color: "#6a8ac0"; font.pixelSize: 10; wrapMode: Text.Wrap; maximumLineCount: 2; elide: Text.ElideRight
                                        }

                                        ColumnLayout {
                                            Layout.fillWidth: true
                                            spacing: 4
                                            property var stepArray: {
                                                try { return JSON.parse(planSteps); } catch(e) { return []; }
                                            }
                                            Repeater {
                                                model: stepArray
                                                delegate: RowLayout {
                                                    Layout.fillWidth: true
                                                    Text { text: "• " + (modelData.tool || modelData.cmd || modelData.command || modelData.type || "unknown") + (modelData.args ? " " + JSON.stringify(modelData.args) : ""); color: "#8a9ac0"; font.pixelSize: 10; Layout.fillWidth: true; elide: Text.ElideRight }
                                                    Text {
                                                        text: (modelData.status || "pending").toUpperCase()
                                                        color: modelData.status === "completed" ? "#00ff88" :
                                                            (modelData.status === "failed" ? "#ff4444" :
                                                            (modelData.status === "executing" ? "#ff9800" :
                                                            (modelData.status === "reverted" ? "#4a8cff" : "#6a8ac0")))
                                                        font.pixelSize: 9; font.bold: true
                                                        SequentialAnimation on opacity {
                                                            running: modelData.status === "executing"
                                                            loops: Animation.Infinite
                                                            NumberAnimation { from: 0.4; to: 1.0; duration: 600 }
                                                            NumberAnimation { from: 1.0; to: 0.4; duration: 600 }
                                                        }
                                                    }
                                                    Rectangle {
                                                        visible: modelData.status === "completed" || modelData.status === "failed"
                                                        width: 50; height: 16; radius: 4; color: "#1a0a0a"; border.color: "#4a8cff"
                                                        Text { anchors.centerIn: parent; text: "Rollback"; color: "#4a8cff"; font.pixelSize: 8 }
                                                        MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: backend.rollbackPlanStep(planId, modelData.id || "") }
                                                    }
                                                }
                                            }
                                        }

                                        // Form state property stored cleanly in Item wrapper
                                        property bool showExplain: false

                                        RowLayout {
                                            Layout.fillWidth: true
                                            visible: planExplain !== "" || planStatus === "failed"
                                            Rectangle {
                                                width: whyText.implicitWidth + 12; height: 18; radius: 4; color: "#1a1a2e"
                                                Text { id: whyText; anchors.centerIn: parent; text: showExplain ? "▼ Hide Reasoning" : "(?) Why?"; color: "#a855f7"; font.pixelSize: 9 }
                                                MouseArea {
                                                    anchors.fill: parent; cursorShape: Qt.PointingHandCursor
                                                    onClicked: { showExplain = !showExplain; if(showExplain) backend.requestExplanation(planId); }
                                                }
                                            }
                                        }
                                        Text {
                                            visible: showExplain
                                            Layout.fillWidth: true; text: planExplain ? planExplain : "Explanation not available"
                                            color: "#8a9ac0"; font.pixelSize: 10; wrapMode: Text.Wrap; font.italic: true
                                        }
                                    }
                                }
                            }
                        }

                        // Approve / Reject buttons
                        RowLayout {
                            Layout.fillWidth: true; spacing: 12
                            visible: backend.pendingPlanId.length > 0

                            Item { Layout.fillWidth: true }

                            Rectangle {
                                width: 100; height: 34; radius: 17
                                color: "#1a0a0a"; border.color: "#ff4444"; border.width: 1
                                Text { anchors.centerIn: parent; text: "✕ REJECT"; color: "#ff4444"; font.pixelSize: 10; font.bold: true; font.letterSpacing: 0.8 }
                                MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: backend.rejectPlan(backend.pendingPlanId) }
                            }

                            Rectangle {
                                width: 100; height: 34; radius: 17
                                color: "#0a1a10"; border.color: "#00ff88"; border.width: 1
                                Text { anchors.centerIn: parent; text: "✓ APPROVE"; color: "#00ff88"; font.pixelSize: 10; font.bold: true; font.letterSpacing: 0.8 }
                                MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: backend.approvePlan(backend.pendingPlanId) }
                            }

                            Item { Layout.fillWidth: true }
                        }
                    }
                }


                Item { Layout.fillWidth: true; height: 20 }
            }
        } // End Suggestions Tab

        // ════════════════════════════════════════
        // TAB 6: ASSISTANT (Phase 12 + Phase 14 Polish)
        // ════════════════════════════════════════
        Flickable {
            contentHeight: assistCol.implicitHeight + 40
            clip: true
            boundsBehavior: Flickable.StopAtBounds
            ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }

            ColumnLayout {
                id: assistCol
                width: parent.width - 2 * tokens.spaceXL
                x: tokens.spaceXL
                y: tokens.spaceLG
                spacing: tokens.sectionSpacing

                // ── Header ──
                Rectangle {
                    Layout.fillWidth: true
                    height: tokens.headerHeight
                    radius: tokens.radiusXL
                    color: tokens.bgElevated
                    border.color: "#14532d"
                    RowLayout {
                        anchors.fill: parent
                        anchors.margins: tokens.panelPadding
                        spacing: tokens.spaceSM
                        Text { text: "💬"; font.pixelSize: tokens.iconXL }
                        Text {
                            text: "CONVERSATIONAL ASSISTANT"
                            color: tokens.accentAssist
                            font.pixelSize: tokens.fontBody
                            font.bold: true
                            font.letterSpacing: 1
                        }
                        Item { Layout.fillWidth: true }
                        // Message count indicator
                        Text {
                            text: assistantChatList.count > 0 ? assistantChatList.count + " messages" : ""
                            color: tokens.textGhost
                            font.pixelSize: tokens.fontCaption
                        }
                        Button { text: "Open"; onClicked: backend.openAssistantChat() }
                    }
                }

                // ── Chat Messages ──
                Rectangle {
                    Layout.fillWidth: true
                    Layout.preferredHeight: 420
                    radius: tokens.radiusXL
                    color: tokens.bgElevated
                    border.color: tokens.borderDefault

                    // Empty state
                    Text {
                        anchors.centerIn: parent
                        visible: assistantChatList.count === 0
                        text: "No messages yet — type below to start"
                        color: tokens.textEmpty
                        font.pixelSize: tokens.fontBody
                    }

                    ListView {
                        id: assistantChatList
                        anchors.fill: parent
                        anchors.margins: tokens.panelPadding
                        model: assistantChatModel
                        spacing: tokens.spaceSM
                        clip: true

                        // Auto-scroll to bottom on new messages
                        onCountChanged: {
                            if (count > 0) positionViewAtEnd()
                        }

                        delegate: Rectangle {
                            width: assistantChatList.width
                            height: chatCol.implicitHeight + tokens.spaceLG
                            radius: tokens.radiusLG
                            color: chatSender === "user" ? "#0c1628" : (chatKind === "system_action" ? "#0a1a12" : tokens.bgSurface)
                            border.color: chatSender === "user" ? "#1a3060" : (chatKind === "system_action" ? "#14352d" : tokens.borderSubtle)
                            border.width: tokens.borderThin

                            // Left accent bar for visual sender distinction
                            Rectangle {
                                anchors.left: parent.left
                                anchors.top: parent.top
                                anchors.bottom: parent.bottom
                                anchors.topMargin: tokens.spaceSM
                                anchors.bottomMargin: tokens.spaceSM
                                width: 3
                                radius: 2
                                color: chatSender === "user" ? "#60a5fa" : (chatKind === "system_action" ? tokens.accentAssist : tokens.accentSuggest)
                                opacity: 0.7
                            }

                            ColumnLayout {
                                id: chatCol
                                anchors.fill: parent
                                anchors.margins: tokens.cardPadding
                                anchors.leftMargin: tokens.panelPadding + tokens.spaceSM  // offset for accent bar
                                spacing: tokens.spaceXS

                                RowLayout {
                                    Layout.fillWidth: true
                                    spacing: tokens.spaceSM
                                    Text {
                                        text: chatSender === "user" ? "YOU" : (chatKind === "system_action" ? "SYSTEM" : "ASSISTANT")
                                        color: chatSender === "user" ? "#60a5fa" : (chatKind === "system_action" ? tokens.accentAssist : tokens.accentSuggest)
                                        font.pixelSize: tokens.fontMeta
                                        font.bold: true
                                        font.letterSpacing: tokens.letterSpacingPill
                                    }
                                    Text {
                                        text: chatQueryType.length > 0 ? ("[" + chatQueryType + "]") : ""
                                        color: tokens.textMuted
                                        font.pixelSize: tokens.fontMeta
                                    }
                                    Item { Layout.fillWidth: true }
                                    Text { text: chatTs; color: tokens.textGhost; font.pixelSize: tokens.fontMicro }
                                }

                                Text {
                                    Layout.fillWidth: true
                                    text: chatText
                                    color: chatSender === "user" ? tokens.textPrimary : tokens.textSecondary
                                    font.pixelSize: tokens.fontBody
                                    wrapMode: Text.Wrap
                                    lineHeight: 1.4
                                }

                                // Reasoning / explanation (collapsed by default)
                                Text {
                                    visible: chatWhy.length > 0
                                    Layout.fillWidth: true
                                    text: chatWhy
                                    color: tokens.textTertiary
                                    font.pixelSize: tokens.fontMeta
                                    wrapMode: Text.Wrap
                                    font.italic: true
                                    opacity: tokens.opacityTertiary
                                }

                                // Confidence for suggestions
                                RowLayout {
                                    visible: chatKind === "suggestion"
                                    spacing: tokens.spaceSM
                                    Rectangle {
                                        width: confLbl.implicitWidth + tokens.spaceMD; height: tokens.badgeHeight; radius: tokens.badgeRadius
                                        color: tokens.successBg
                                        Text {
                                            id: confLbl; anchors.centerIn: parent
                                            text: (chatConfidence * 100).toFixed(0) + "% confidence"
                                            color: tokens.success; font.pixelSize: tokens.fontMicro; font.bold: true
                                        }
                                    }
                                }
                            }
                        }
                    }
                }

                // ── Input Bar ──
                Rectangle {
                    Layout.fillWidth: true
                    height: 56
                    radius: tokens.radiusXL
                    color: tokens.bgElevated
                    border.color: assistantInput.activeFocus ? tokens.accentAssist : tokens.borderDefault
                    border.width: tokens.borderThin
                    Behavior on border.color { ColorAnimation { duration: tokens.motionFast } }

                    RowLayout {
                        anchors.fill: parent
                        anchors.margins: tokens.cardPadding
                        spacing: tokens.spaceSM
                        TextField {
                            id: assistantInput
                            Layout.fillWidth: true
                            placeholderText: "Ask about state or request an action…"
                            color: tokens.textPrimary
                            placeholderTextColor: tokens.textPlaceholder
                            font.pixelSize: tokens.fontBody + 1
                            onAccepted: {
                                var t = assistantInput.text.trim()
                                if (t.length > 0) {
                                    backend.sendAssistantMessage(t)
                                    assistantInput.text = ""
                                }
                            }
                            background: Rectangle { color: tokens.bgSurface; radius: tokens.radiusMD; border.color: tokens.borderDefault }
                        }
                        Rectangle {
                            width: 64; height: tokens.buttonHeight; radius: tokens.buttonRadius
                            color: assistantInput.text.trim().length > 0 ? tokens.accentAssist : tokens.bgSurface
                            Behavior on color { ColorAnimation { duration: tokens.motionNormal } }
                            Text { anchors.centerIn: parent; text: "SEND"; color: assistantInput.text.trim().length > 0 ? tokens.bgDeep : tokens.textMuted; font.pixelSize: tokens.fontCaption; font.bold: true; font.letterSpacing: 0.8 }
                            MouseArea {
                                anchors.fill: parent; cursorShape: Qt.PointingHandCursor
                                onClicked: {
                                    var t = assistantInput.text.trim()
                                    if (t.length > 0) {
                                        backend.sendAssistantMessage(t)
                                        assistantInput.text = ""
                                    }
                                }
                            }
                        }
                    }
                }

                // ── Plan Approval (Inline) ──
                Rectangle {
                    Layout.fillWidth: true
                    height: 56
                    radius: tokens.radiusXL
                    color: tokens.bgElevated
                    border.color: backend.assistantPendingPlanId.length > 0 ? tokens.accentAssist : tokens.borderDefault
                    border.width: backend.assistantPendingPlanId.length > 0 ? tokens.borderThick : tokens.borderThin
                    Behavior on border.color { ColorAnimation { duration: tokens.motionNormal } }

                    RowLayout {
                        anchors.fill: parent
                        anchors.margins: tokens.cardPadding
                        spacing: tokens.spaceSM
                        
                        // Status indicator dot
                        Rectangle {
                            width: tokens.spaceSM; height: tokens.spaceSM; radius: tokens.spaceXS
                            color: backend.assistantPendingPlanId.length > 0 ? tokens.accentAssist : tokens.textMuted
                            SequentialAnimation on opacity {
                                running: backend.assistantPendingPlanId.length > 0
                                loops: Animation.Infinite
                                NumberAnimation { from: 0.4; to: 1.0; duration: 800 }
                                NumberAnimation { from: 1.0; to: 0.4; duration: 800 }
                            }
                        }
                        
                        Text {
                            text: backend.assistantPendingPlanId.length > 0 ?
                                  ("Plan ready: " + backend.assistantPendingPlanId.substring(0, 8) + "…") :
                                  "No pending plan"
                            color: backend.assistantPendingPlanId.length > 0 ? tokens.accentAssist : tokens.textMuted
                            font.pixelSize: tokens.fontCaption
                        }
                        Item { Layout.fillWidth: true }
                        Rectangle {
                            visible: backend.assistantPendingPlanId.length > 0
                            width: 72; height: tokens.buttonHeight; radius: tokens.buttonRadius
                            color: tokens.successBg; border.color: tokens.success; border.width: tokens.borderThin
                            Text { anchors.centerIn: parent; text: "APPROVE"; color: tokens.success; font.pixelSize: tokens.fontMicro; font.bold: true }
                            MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: backend.approveAssistantPendingPlan() }
                        }
                        Rectangle {
                            visible: backend.assistantPendingPlanId.length > 0
                            width: 72; height: tokens.buttonHeight; radius: tokens.buttonRadius
                            color: tokens.accentPrimaryBg; border.color: tokens.accentPrimary; border.width: tokens.borderThin
                            Text { anchors.centerIn: parent; text: "EXECUTE"; color: tokens.accentPrimary; font.pixelSize: tokens.fontMicro; font.bold: true }
                            MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: backend.executeAssistantPendingPlan() }
                        }
                    }
                }

                Item { Layout.fillWidth: true; height: tokens.spaceXL }
            }
        } // End Assistant Tab

        // ════════════════════════════════════════
        // TAB 7: MODEL HUB (Phase M)
        // ════════════════════════════════════════
        ModelHubPage {
            tokens: win.tokens
        }

        // ════════════════════════════════════════
        // TAB 8: BRAIN (Phase UX-K++++)
        // ════════════════════════════════════════
        BrainPage {
            Layout.fillWidth: true
            Layout.fillHeight: true
        }

    } // End of StackLayout


        }
    }

    // CENTER ASSISTANT (Always Visible)
    ColumnLayout {
        anchors.top: topBar.bottom
        anchors.bottom: bottomDiag.top
        anchors.horizontalCenter: parent.horizontalCenter
        width: Math.min(800, parent.width - 40)
        spacing: tokens.spaceLG

        AssistantView {
            Layout.fillWidth: true
            Layout.fillHeight: true
            chatModel: assistantChatModel
            pendingPlanId: backend.assistantPendingPlanId
        }

        SuggestionChip {
            id: phaseD_suggChip
            Layout.alignment: Qt.AlignHCenter
            property var chipData: null
            text: chipData ? chipData.label : ""
            onClicked: {
                if (chipData && chipData.payload) {
                    backend.applySuggestionChip(chipData.payload);
                }
            }
            onDismissed: {
                if (chipData && chipData.label) {
                    backend.dismissSuggestionChip(chipData.label);
                }
            }
            Connections {
                target: backend
                function onAssistantSuggestionChipChanged() {
                    var raw = backend.getSuggestionChip();
                    phaseD_suggChip.chipData = raw ? JSON.parse(raw) : null;
                }
            }
        }

        InputBar {
            id: assistantInputBar
            Layout.fillWidth: true
            onAccepted: function(text) {
                backend.sendAssistantMessage(text)
            }
        }
    }
    // -------------------------------------------------------------------------
    // DISCONNECTED STATE OVERLAY (Phase 14 polish)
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
        
        MouseArea { anchors.fill: parent; onClicked: {} } // Block clicks behind it
    }

    // -------------------------------------------------------------------------
    // PROACTIVE SITUATION BULLETIN (Floating Ticker)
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
            Text {
                text: "✨"
                font.pixelSize: 12
                opacity: 0.8
            }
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
        
        // Subtle glow pulse
        SequentialAnimation on border.color {
            loops: Animation.Infinite
            ColorAnimation { from: Qt.rgba(1, 1, 1, 0.08); to: Qt.rgba(0.4, 0.6, 1.0, 0.3); duration: 2000 }
            ColorAnimation { from: Qt.rgba(0.4, 0.6, 1.0, 0.3); to: Qt.rgba(1, 1, 1, 0.08); duration: 2000 }
        }
    }

    // -------------------------------------------------------------------------
    // AMBIENT NOTIFICATIONS (Phase 12)
    // -------------------------------------------------------------------------
    Rectangle {
        id: toastNotification
        y: -100  // Hide off-screen
        anchors.horizontalCenter: parent.horizontalCenter
        width: Math.min(600, parent.width - 80)
        height: 60
        radius: 30
        color: Qt.rgba(0.08, 0.1, 0.15, 0.95)
        border.color: "#4a90e2"
        border.width: 1
        visible: false

        property string message: ""

        RowLayout {
            anchors.fill: parent
            anchors.margins: 15
            spacing: 15
            Rectangle {
                width: 30; height: 30; radius: 15
                color: "#4a90e2"
                Text { anchors.centerIn: parent; text: "!"; color: "white"; font.bold: true }
            }
            Text {
                text: toastNotification.message
                color: "white"
                font.pixelSize: 14
                Layout.fillWidth: true
                elide: Text.ElideRight
                maximumLineCount: 2
                wrapMode: Text.WordWrap
            }
        }

        ParallelAnimation {
            id: toastAnim
            NumberAnimation { target: toastNotification; property: "y"; from: -100; to: 50; duration: 500; easing.type: Easing.OutBack }
            PropertyAction { target: toastNotification; property: "visible"; value: true }
            
            SequentialAnimation {
                PauseAnimation { duration: 5000 }
                NumberAnimation { target: toastNotification; property: "y"; to: -100; duration: 500; easing.type: Easing.InBack }
                PropertyAction { target: toastNotification; property: "visible"; value: false }
            }
        }
    }

    Connections {
        target: backend
        function onNotificationTriggered(msg) {
            toastNotification.message = msg
            toastAnim.restart()
        }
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

        // Bind to backend presence state properties
        presenceState: backend.presenceState
        accentColor: backend.presenceAccentColor
        glowIntensity: backend.presenceGlowIntensity
        presenceScale: backend.presenceScale
        presenceOpacity: backend.presenceOpacity
        presenceLabel: backend.presenceLabel
        degraded: backend.presenceDegraded

        onOrbClicked: backend.presenceOrbClicked()
    }

    // Connect pulse signal from backend
    Connections {
        target: backend
        function onPresencePulseTriggered() {
            assistantOrb.pulseActive = true
        }
    }

    // ══════════════════════════════════════
    // SUBTLE FOOTER (Phase 14 tokens)
    // ══════════════════════════════════════
    Rectangle {
        id: bottomDiag
        anchors.left: parent.left; anchors.right: parent.right; anchors.bottom: parent.bottom
        height: tokens.footerHeight
        color: Qt.rgba(0.04, 0.05, 0.08, 0.92)
        z: 99
        border.color: Qt.rgba(1, 1, 1, 0.05)
        border.width: tokens.borderThin

        // Match the rounded corners of the main window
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

            Text { text: "📌 " + (backend.pinnedModel ? backend.pinnedModel.rowCount() : 0); color: tokens.textPlaceholder; font.pixelSize: tokens.fontCaption; opacity: 0.8 }

            // Active window context pill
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

            // Model Selection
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

            // Status + sparklines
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
