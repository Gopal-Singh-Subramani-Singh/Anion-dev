// ui/Main.qml — Anion OS · Clean Scrollable Edition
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

    function toggleVisibility() {
        if (win.visible) {
            win.hide()
        } else {
            win.show()
            win.requestActivate()
        }
    }

    Rectangle {
        anchors.fill: parent
        radius: 14
        color: Qt.rgba(0.04, 0.05, 0.08, 0.85) // Translucent glass effect
        border.color: Qt.rgba(1, 1, 1, 0.08)
        border.width: 1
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

    // ── Removed Background Grid ──

    // ══════════════════════════════════════
    // TOAST
    // ══════════════════════════════════════
    Rectangle {
        id: toast
        anchors.horizontalCenter: parent.horizontalCenter
        y: 14; z: 999; opacity: 0.0
        width: Math.min(parent.width - 40, 560)
        height: toastLabel.implicitHeight + 28
        radius: 12
        color: "#0c1220"
        border.color: "#2a5cff"
        property string message: ""
        Text { id: toastLabel; anchors.fill: parent; anchors.margins: 14; text: toast.message; color: "#d0e0ff"; wrapMode: Text.Wrap; font.pixelSize: 12 }
        Behavior on opacity { NumberAnimation { duration: 200 } }
        function show(msg) { toast.message = msg; toast.opacity = 1.0; hideTimer.restart() }
        Timer { id: hideTimer; interval: 2200; onTriggered: toast.opacity = 0.0 }
        Connections { target: backend; function onErrorToast(msg) { toast.show(msg) } }
    }

    // ══════════════════════════════════════
    // MASSIVE COMMAND INPUT
    // ══════════════════════════════════════
    Rectangle {
        id: topBar
        anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top
        height: 80
        color: "transparent"
        z: 10

        RowLayout {
            anchors.fill: parent
            anchors.margins: 20
            spacing: 16

            Text { 
                text: "✨"
                color: "#4a8cff"
                font.pixelSize: 28
                opacity: 0.8 
                Layout.alignment: Qt.AlignVCenter
            }
            
            TextField {
                id: q
                Layout.fillWidth: true
                Layout.fillHeight: true
                placeholderText: "Ask Anion or search files... (Ctrl+L)"
                color: "#ffffff"
                selectionColor: "#2b6cff"
                placeholderTextColor: "#4a5a7a"
                background: null
                focus: true
                font.pixelSize: 24
                font.weight: Font.Light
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
            anchors.leftMargin: 20; anchors.rightMargin: 20
            color: Qt.rgba(1, 1, 1, 0.05)
        }
    }



    // ══════════════════════════════════════
    // FLOATING TAB PILLS
    // ══════════════════════════════════════
    Row {
        id: tabStrip
        anchors.horizontalCenter: parent.horizontalCenter
        anchors.top: topBar.bottom
        anchors.topMargin: -10
        spacing: 8
        z: 10

        Repeater {
            model: [
                { icon: "⚡", label: "SPOTLIGHT", accent: "#4a8cff" },
                { icon: "🎯", label: "GOALS", accent: "#ff6a3d" },
                { icon: "🧠", label: "MEMORY", accent: "#a855f7" },
                { icon: "🔍", label: "CONTEXT", accent: "#00ff88" }
            ]
            delegate: Rectangle {
                width: 130; height: 32; radius: 16
                
                // Helper properties to handle the 4 color conditions
                property real aR: modelData.accent === "#4a8cff" ? 0.29 : (modelData.accent === "#ff6a3d" ? 1 : (modelData.accent === "#00ff88" ? 0 : 0.66))
                property real aG: modelData.accent === "#4a8cff" ? 0.55 : (modelData.accent === "#ff6a3d" ? 0.42 : (modelData.accent === "#00ff88" ? 1 : 0.33))
                property real aB: modelData.accent === "#4a8cff" ? 1 : (modelData.accent === "#ff6a3d" ? 0.24 : (modelData.accent === "#00ff88" ? 0.53 : 0.97))
                
                // Glassy unselected state, bright selected state
                color: tabStack.currentIndex === index ? Qt.rgba(aR, aG, aB, 0.15) : Qt.rgba(1, 1, 1, 0.03)
                border.width: 1
                border.color: tabStack.currentIndex === index ? Qt.rgba(aR, aG, aB, 0.4) : "transparent"

                Row {
                    anchors.centerIn: parent; spacing: 6
                    Text { text: modelData.icon; font.pixelSize: 12; anchors.verticalCenter: parent.verticalCenter; opacity: tabStack.currentIndex === index ? 1.0 : 0.6 }
                    Text {
                        text: modelData.label; font.pixelSize: 10; font.bold: true; font.letterSpacing: 1.2
                        color: tabStack.currentIndex === index ? "#ffffff" : "#6a7a9a"
                        anchors.verticalCenter: parent.verticalCenter
                        Behavior on color { ColorAnimation { duration: 150 } }
                    }
                }
                MouseArea {
                    anchors.fill: parent; cursorShape: Qt.PointingHandCursor
                    hoverEnabled: true
                    onEntered: if (tabStack.currentIndex !== index) parent.color = Qt.rgba(1, 1, 1, 0.08)
                    onExited: if (tabStack.currentIndex !== index) parent.color = Qt.rgba(1, 1, 1, 0.03)
                    onClicked: { 
                        tabStack.currentIndex = index; backend.setActiveTab(index); 
                        if (index === 1) backend.refreshGoals(); 
                        if (index === 2) backend.refreshMemory();
                        if (index === 3) { backend.refreshEvents(); backend.refreshSummaries() } 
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
        anchors.top: tabStrip.bottom; anchors.left: parent.left; anchors.right: parent.right; anchors.bottom: bottomDiag.top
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
        }
    } // End of StackLayout 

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
    // SUBTLE FOOTER
    // ══════════════════════════════════════
    Rectangle {
        id: bottomDiag
        anchors.left: parent.left; anchors.right: parent.right; anchors.bottom: parent.bottom
        height: 38
        color: Qt.rgba(0.04, 0.05, 0.08, 0.9)
        z: 99
        border.color: Qt.rgba(1, 1, 1, 0.05)
        border.width: 1

        // Match the rounded corners of the main window so it doesn't clip awkwardly
        radius: 14
        Rectangle {
            // Square off top corners
            anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top
            height: parent.radius
            color: parent.color
        }

        RowLayout {
            anchors.verticalCenter: parent.verticalCenter
            anchors.left: parent.left; anchors.right: parent.right
            anchors.margins: 10; spacing: 16

            Text { text: "📌 " + (backend.pinnedModel ? backend.pinnedModel.rowCount() : 0); color: "#4a5a7a"; font.pixelSize: 10; opacity: 0.8 }

            // Active window context pill
            Item { Layout.preferredWidth: 2; height: 10 }
            Text { text: "👁"; color: "#4a5a7a"; font.pixelSize: 10; opacity: 0.8 }
            Text {
                text: backend.activeWindowContext
                color: "#6a8ac0"
                font.pixelSize: 10
                maximumLineCount: 1
                elide: Text.ElideRight
                Layout.maximumWidth: 150
            }

            Item { Layout.fillWidth: true }

            // Model Selection
            Text { text: "🤖"; font.pixelSize: 10; color: "#4a5a7a" }
            ComboBox {
                id: modelBox; Layout.preferredWidth: 150; height: 24
                model: backend.modelList; editable: false
                background: Rectangle { color: "transparent" }
                contentItem: Text { text: modelBox.displayText; color: "#6a8ac0"; font.pixelSize: 10; verticalAlignment: Text.AlignVCenter }
                Component.onCompleted: { if (backend.currentModel && backend.modelList && backend.modelList.length > 0) { var idx = backend.modelList.indexOf(backend.currentModel); if (idx >= 0) modelBox.currentIndex = idx } }
                Connections {
                    target: backend
                    function onModelListChanged() { if (backend.currentModel && backend.modelList && backend.modelList.length > 0) { var idx = backend.modelList.indexOf(backend.currentModel); if (idx >= 0) modelBox.currentIndex = idx } }
                    function onCurrentModelChanged() { if (backend.currentModel && backend.modelList && backend.modelList.length > 0) { var idx = backend.modelList.indexOf(backend.currentModel); if (idx >= 0) modelBox.currentIndex = idx } }
                }
                onActivated: backend.switchModel(modelBox.textAt(index))
            }
            
            Item { Layout.preferredWidth: 8; height: 10 }

            // Status + sparklines
            Rectangle {
                width: 6; height: 6; radius: 3
                color: backend.status.indexOf("connected") >= 0 ? "#00ff88" : "#ff4444"
                Layout.alignment: Qt.AlignVCenter
                SequentialAnimation on opacity {
                    loops: Animation.Infinite
                    NumberAnimation { from: 1; to: 0.3; duration: 1000 }
                    NumberAnimation { from: 0.3; to: 1; duration: 1000 }
                }
            }
            Text { text: backend.status; color: "#4a5a7a"; font.pixelSize: 10; elide: Text.ElideRight; Layout.preferredWidth: 60 }
            MiniSparkline { label: "CPU"; valueText: backend.cpuText; series: backend.cpuSeries }
            MiniSparkline { label: "RAM"; valueText: backend.ramText; series: backend.ramSeries }
            MiniSparkline { visible: backend.hasBattery; label: "BAT"; valueText: backend.batText; series: backend.batSeries }
        }
    }
}
