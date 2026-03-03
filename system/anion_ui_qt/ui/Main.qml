// ui/Main.qml
import QtQuick 2.15
import QtQuick.Window 2.15
import QtQuick.Controls 2.15
import QtQuick.Layouts 1.15
import "."
Window {
    id: win
    width: 1120
    height: 700
    visible: true
    title: "ANION Spotlight"
    color: "#0b0d10"
    Shortcut {
        sequence: "Ctrl+L"
        onActivated: q.forceActiveFocus()
    }
    Shortcut {
        sequence: "Esc"
        onActivated: {
            q.text = ""
            q.forceActiveFocus()
        }
    }
    Shortcut {
    sequence: "Ctrl+P"
    onActivated: backend.pinSelected()
}

Shortcut {
    sequence: "Ctrl+Shift+P"
    onActivated: backend.clearPins()
}


    // Ctrl+L focuses Spotlight input
//    Keys.onPressed: function(ev) {
 //       if ((ev.modifiers & Qt.ControlModifier) && ev.key === Qt.Key_L) {
//            q.forceActiveFocus()
//            ev.accepted = true
//        }
//    }

    // Toast
    Rectangle {
        id: toast
        anchors.horizontalCenter: parent.horizontalCenter
        y: 14
        width: Math.min(parent.width - 40, 640)
        radius: 12
        color: "#141922"
        border.color: "#222a36"
        opacity: 0.0
        z: 999

        property string message: ""

        Text {
            anchors.fill: parent
            anchors.margins: 14
            text: toast.message
            color: "#d7dde8"
            wrapMode: Text.Wrap
        }

        Behavior on opacity { NumberAnimation { duration: 160 } }

        function show(msg) {
            toast.message = msg
            toast.opacity = 1.0
            hideTimer.restart()
        }

        Timer {
            id: hideTimer
            interval: 1800
            running: false
            repeat: false
            onTriggered: toast.opacity = 0.0
        }

        Connections {
            target: backend
            function onErrorToast(msg) { toast.show(msg) }
        }
    }

    // Top bar
    Rectangle {
        id: topBar
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.top: parent.top
        height: 86
        color: "#0b0d10"

        Rectangle {
            anchors.left: parent.left
            anchors.right: parent.right
            anchors.bottom: parent.bottom
            height: 1
            color: "#1a2230"
        }

        RowLayout {
            anchors.fill: parent
            anchors.margins: 16
            spacing: 12

            // Spotlight input
            Rectangle {
                Layout.fillWidth: true
                Layout.preferredHeight: 46
                radius: 14
                color: "#121723"
                border.color: "#232d3d"

                TextField {
                    id: q
                    anchors.fill: parent
                    anchors.margins: 10
                    placeholderText: "Spotlight: type to search files… (Enter=intent, Ctrl+Enter=AI file search, Ctrl+L focus)"
                    color: "#e7ecf5"
                    selectionColor: "#2b6cff"
                    placeholderTextColor: "#7c8aa6"
                    background: null
                    focus: true

                    // Keyboard nav (Spotlight feel)
                    Keys.onDownPressed: {
                        if (results.count > 0) {
                            results.currentIndex = Math.min(results.currentIndex + 1, results.count - 1)
                            results.forceActiveFocus()
                        }
                    }
                    Keys.onUpPressed: {
                        if (results.count > 0) {
                            results.currentIndex = Math.max(results.currentIndex - 1, 0)
                            results.forceActiveFocus()
                        }
                    }
                    Keys.onEscapePressed: {
                        q.text = ""
                        q.forceActiveFocus()
                    }

                    // Ctrl+L focus
                    Keys.onPressed: function(event) {
                        if ((event.modifiers & Qt.ControlModifier) && event.key === Qt.Key_L) {
                            q.forceActiveFocus()
                            event.accepted = true
                        }
                    }

                    // ✅ Enter handling (more reliable than Keys.onPressed for Enter)
                    onAccepted: {
                        // IMPORTANT: stop pending debounce so it doesn't overwrite the results
                        debounce.stop()

                        if (Qt.inputModifiers & Qt.ControlModifier) {
                            // Ctrl+Enter -> semantic/AI file search
                            backend.searchFilesSemantic(q.text)
                        } else {
                            // Enter -> intent_v1
                            backend.runIntent(q.text)
                        }
                    }

                    // Debounced typing search (fast)
                    Timer {
                        id: debounce
                        interval: 170
                        repeat: false
                        onTriggered: backend.searchFiles(q.text)
                    }
                    onTextChanged: debounce.restart()
                }


            }

            // Model selector
            Rectangle {
                Layout.preferredWidth: 320
                Layout.preferredHeight: 46
                radius: 14
                color: "#0f1420"
                border.color: "#232d3d"

                RowLayout {
                    anchors.fill: parent
                    anchors.margins: 8
                    spacing: 8

                    Text {
                        text: "Model"
                        color: "#a9b5cf"
                        font.pixelSize: 12
                    }

                    ComboBox {
                        id: modelBox
                        Layout.fillWidth: true
                        model: backend.modelList
                        editable: false

                        // Keep UI selection in sync with backend.currentModel
                        Component.onCompleted: {
                            if (backend.currentModel && backend.modelList && backend.modelList.length > 0) {
                                var idx = backend.modelList.indexOf(backend.currentModel)
                                if (idx >= 0) modelBox.currentIndex = idx
                            }
                        }

//                       onActivated: function(index) {
//                        var m = modelBox.textAt(index)
//                        if (m && m.length > 0) backend.switchModel(m)
//                    }


                        Connections {
                            target: backend
                            function onModelListChanged() {
                                // Preserve selection after refresh
                                if (backend.currentModel && backend.modelList && backend.modelList.length > 0) {
                                    var idx = backend.modelList.indexOf(backend.currentModel)
                                    if (idx >= 0) modelBox.currentIndex = idx
                                }
                            }
                            function onCurrentModelChanged() {
                                if (backend.currentModel && backend.modelList && backend.modelList.length > 0) {
                                    var idx = backend.modelList.indexOf(backend.currentModel)
                                    if (idx >= 0) modelBox.currentIndex = idx
                                }
                            }
                        }
                    }

                    Button {
                        text: "↻"
                        onClicked: backend.refreshModels()
                        ToolTip.visible: hovered
                        ToolTip.text: "Refresh models from Ollama"
                    }
                    Button {
                    text: "Apply"
                    enabled: modelBox.currentIndex >= 0 && modelBox.currentText.length > 0
                    onClicked: backend.switchModel(
                        modelBox.textAt(modelBox.currentIndex)
                    )
                    ToolTip.visible: hovered
                    ToolTip.text: "Apply selected model"
                }
                }
            }

            // Status pill
            Rectangle {
                Layout.preferredWidth: 260
                Layout.preferredHeight: 46
                radius: 14
                color: "#0f1420"
                border.color: "#232d3d"

                ColumnLayout {
                    anchors.fill: parent
                    anchors.margins: 10
                    spacing: 2

                    Text {
                        text: backend.status
                        color: "#a9b5cf"
                        elide: Text.ElideRight
                        font.pixelSize: 12
                    }
                    Text {
                        text: backend.currentModel ? ("LLM: " + backend.currentModel) : "LLM: (not set)"
                        color: "#7c8aa6"
                        elide: Text.ElideRight
                        font.pixelSize: 11
                    }
                }
            }
            Row {
                spacing: 12
                anchors.verticalCenter: parent.verticalCenter

                MiniSparkline {
                    label: "CPU"
                    valueText: backend.cpuText
                    series: backend.cpuSeries
                }

                MiniSparkline {
                    label: "RAM"
                    valueText: backend.ramText
                    series: backend.ramSeries
                }

                MiniSparkline {
                    visible: backend.hasBattery
                    label: "BAT"
                    valueText: backend.batText
                    series: backend.batSeries
                }
            }

        }
    }

    // Main content
    RowLayout {
        anchors.top: topBar.bottom
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.bottom: parent.bottom
        anchors.margins: 18
        spacing: 14

        // LEFT: results + activity
        ColumnLayout {
            Layout.fillWidth: true
            Layout.preferredWidth: 620
            spacing: 14
            // Small Suggestion banner inside Preview card (put above the TextArea or inside RowLayout)
            Rectangle {
                id: symbolHint
                visible: backend.preview.indexOf("Symbol '") === 0 || resultsModel.count > 0
                color: "transparent"
                height: visible ? 36 : 0
                anchors.left: parent.left
                anchors.right: parent.right
                Row {
                    anchors.fill: parent
                    anchors.margins: 6
                    spacing: 8
                    Text {
                        text: backend.preview.indexOf("Symbol '") === 0
                              ? "Symbol not found — suggested locations listed below."
                              : (resultsModel.count > 0 ? "Search hits shown — click an item and 'Pin Selected' to use as context." : "")
                        color: "#9aa4b2"
                        font.pixelSize: 12
                    }
                    Item { Layout.fillWidth: true }
                    Button {
                        text: "Pin Selected"
                        enabled: backend.selectedPath.length > 0
                        onClicked: backend.pinSelected()
                    }
                }
            }

            // Results card
            Rectangle {
                Layout.fillWidth: true
                Layout.fillHeight: true
                radius: 18
                color: "#0f1420"
                border.color: "#232d3d"

                ColumnLayout {
                    anchors.fill: parent
                    anchors.margins: 14
                    spacing: 10

                    Text {
                        text: "File Results"
                        color: "#d7dde8"
                        font.pixelSize: 14
                    }

                    Item {
                        Layout.fillWidth: true
                        Layout.fillHeight: true

                        // Empty states
                        Text {
                            anchors.centerIn: parent
                            visible: results.count === 0 && q.text.length === 0
                            text: "Type to search files…"
                            color: "#7c8aa6"
                            font.pixelSize: 12
                        }
                        Text {
                            anchors.centerIn: parent
                            visible: results.count === 0 && q.text.length > 0
                            text: "No results"
                            color: "#7c8aa6"
                            font.pixelSize: 12
                        }

                        ListView {
                            id: results
                            anchors.fill: parent
                            clip: true
                            model: resultsModel
                            spacing: 4
                            focus: true

                            // Enter opens preview
                            Keys.onReturnPressed: {
                                if (currentIndex >= 0) backend.openResultAt(currentIndex)
                            }

                            // Selection auto-previews (premium UX)
                            onCurrentIndexChanged: {
                                if (currentIndex >= 0) backend.openResultAt(currentIndex)
                            }

                            delegate: Rectangle {
                                width: results.width
                                radius: 12
                                color: (ListView.isCurrentItem ? "#16203a" : "#121723")
                                border.color: "#232d3d"
                                height: 54

                                MouseArea {
                                    anchors.fill: parent
                                    onClicked: results.currentIndex = index
                                }

                                RowLayout {
                                    anchors.fill: parent
                                    anchors.margins: 12
                                    spacing: 10

                                    ColumnLayout {
                                        Layout.fillWidth: true
                                        spacing: 3

                                        Text {
                                            text: path
                                            color: "#e7ecf5"
                                            elide: Text.ElideMiddle
                                            font.pixelSize: 12
                                        }

                                        RowLayout {
                                            spacing: 10
                                            Text { text: "score " + Number(score).toFixed(3); color: "#93a3c7"; font.pixelSize: 10 }
                                            Text { text: role + (language ? ("/" + language) : ""); color: "#93a3c7"; font.pixelSize: 10 }
                                        }
                                    }
                                }
                            }
                        }
                    }
                }
            }

            // Activity card
            Rectangle {
                Layout.fillWidth: true
                Layout.preferredHeight: 210
                radius: 18
                color: "#0f1420"
                border.color: "#232d3d"

                ColumnLayout {
                    anchors.fill: parent
                    anchors.margins: 14
                    spacing: 10

                    RowLayout {
                        Layout.fillWidth: true
                        Text { text: "Activity Feed"; color: "#d7dde8"; font.pixelSize: 14 }
                        Item { Layout.fillWidth: true }
                        Button { text: "Refresh"; onClicked: backend.refreshActivity() }
                    }

                    Item {
                        Layout.fillWidth: true
                        Layout.fillHeight: true

                        Text {
                            anchors.centerIn: parent
                            visible: activity.count === 0
                            text: "No recent activity yet"
                            color: "#7c8aa6"
                            font.pixelSize: 12
                        }

                        ListView {
                            id: activity
                            anchors.fill: parent
                            clip: true
                            model: activityModel
                            spacing: 4

                            // IMPORTANT: do NOT call openResultAt() here.

                            delegate: Rectangle {
                                width: activity.width
                                radius: 10
                                color: "#121723"
                                border.color: "#232d3d"
                                height: 44

                                ColumnLayout {
                                    anchors.fill: parent
                                    anchors.margins: 10
                                    spacing: 2

                                    Text {
                                        text: "[" + timestamp + "]  " + source + ": " + event
                                        color: "#cfd7e8"
                                        elide: Text.ElideRight
                                        font.pixelSize: 10
                                    }
                                    Text {
                                        text: meta
                                        color: "#7c8aa6"
                                        elide: Text.ElideRight
                                        font.pixelSize: 9
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }

        // RIGHT: preview + intent + undo
// RIGHT: v1 stack (context + perf + pinned + ask-ai + preview + intent + timeline + undo + diagnostics)
ColumnLayout {
    id: rightStack
    Layout.preferredWidth: 470
    Layout.fillHeight: true
    spacing: 12

    // ----------------------------
    // Context Awareness Bar (High Impact)
    // ----------------------------
    Rectangle {
        Layout.fillWidth: true
        Layout.preferredHeight: 78
        radius: 16
        color: "#0f1420"
        border.color: "#232d3d"

        ColumnLayout {
            anchors.fill: parent
            anchors.margins: 12
            spacing: 6

            RowLayout {
                Layout.fillWidth: true
                spacing: 10

                Text {
                    text: backend.status
                    color: "#d7dde8"
                    font.pixelSize: 12
                    elide: Text.ElideRight
                    Layout.fillWidth: true
                }

                // quick refresh
                Button { text: "↻"; onClicked: backend.refreshActivity() }
                Button { text: "↻ Undo"; onClicked: backend.refreshUndo() }
            }

            RowLayout {
                Layout.fillWidth: true
                spacing: 10

                // Selected path
                Text {
                    text: backend.selectedPath.length > 0 ? ("Selected: " + backend.selectedPath.split("/").slice(-1)[0]) : "Selected: (none)"
                    color: "#9aa4b2"
                    font.pixelSize: 11
                    elide: Text.ElideRight
                    Layout.fillWidth: true
                }

                // Pinned count
                Text {
                    text: "Pinned: " + (backend.pinnedModel ? backend.pinnedModel.rowCount() : 0)
                    color: "#9aa4b2"
                    font.pixelSize: 11
                }

                // Model
                Text {
                    text: backend.currentModel && backend.currentModel.length > 0 ? ("Model: " + backend.currentModel) : "Model: (none)"
                    color: "#7c8aa6"
                    font.pixelSize: 11
                    elide: Text.ElideRight
                }
            }
        }
    }
    // ----------------------------
    // Pinned Context (Terminal Pin Feature)
    // ----------------------------
    Rectangle {
        Layout.fillWidth: true
        Layout.preferredHeight: 170
        radius: 16
        color: "#0f1420"
        border.color: "#232d3d"

        ColumnLayout {
            anchors.fill: parent
            anchors.margins: 12
            spacing: 8

            RowLayout {
                Layout.fillWidth: true
                Text { text: "📌 Pinned Context"; color: "#d7dde8"; font.pixelSize: 13 }
                Item { Layout.fillWidth: true }

                Button {
                    text: "Pin Selected"
                    onClicked: backend.pinSelected()
                    enabled: backend.selectedPath.length > 0
                }

                Button {
                    text: "Pin Result"
                    // pins current selection in results list (more reliable)
                    onClicked: {
                        if (results && results.currentIndex >= 0) backend.pinResultAt(results.currentIndex)
                        else backend.pinSelected()
                    }
                }

                Button { text: "Clear"; onClicked: backend.clearPins() }
            }

            Text {
                Layout.fillWidth: true
                text: "Pinned files are read-only and always fed as context to Ask AI."
                color: "#7c8aa6"
                font.pixelSize: 11
                elide: Text.ElideRight
            }

            ListView {
                id: pinnedList
                Layout.fillWidth: true
                Layout.fillHeight: true
                clip: true
                model: backend.pinnedModel
                spacing: 6

                delegate: Rectangle {
                    width: pinnedList.width
                    height: 36
                    radius: 12
                    color: "#121723"
                    border.color: "#232d3d"

                    RowLayout {
                        anchors.fill: parent
                        anchors.margins: 8
                        spacing: 8

                        Text { text: "📌"; color: "#cfd7e8"; font.pixelSize: 12 }
                        Text {
                            Layout.fillWidth: true
                            text: (path || "").split("/").slice(-1)[0]
                            color: "#cfd7e8"
                            font.pixelSize: 11
                            elide: Text.ElideRight
                        }

                        Button {
                            text: "Open"
                            onClicked: {
                                // just open in OS; preview will still show current backend.preview
                                backend.revealSelectedFile()
                            }
                        }

                        Button { text: "Unpin"; onClicked: backend.unpinAt(index) }
                    }

                    MouseArea {
                        anchors.fill: parent
                        onClicked: {
                            // set selection by opening snippet through search->openResultAt flow is not possible here
                            // but we can at least show path in status by selecting it via pinSelected workflow
                            // (backend currently exposes selectedPath as read-only, so we keep click as UX-only)
                        }
                    }
                }
            }

            Text {
                Layout.fillWidth: true
                text: "Hotkeys: Ctrl+P pin result/selected • Ctrl+Shift+P clear"
                color: "#7c8aa6"
                font.pixelSize: 10
                elide: Text.ElideRight
            }
        }
    }

    // ----------------------------
    // Ask AI (Premium UX: manual button, not auto-AI)
    // ----------------------------
    Rectangle {
        Layout.fillWidth: true
        Layout.preferredHeight: 86
        radius: 16
        color: "#0f1420"
        border.color: "#232d3d"

        ColumnLayout {
            anchors.fill: parent
            anchors.margins: 12
            spacing: 8

            RowLayout {
                Layout.fillWidth: true
                Text { text: "Ask AI"; color: "#d7dde8"; font.pixelSize: 13 }
                Item { Layout.fillWidth: true }
                Button {
                    text: "Ask (Pinned Context)"
                    enabled: q && q.text && q.text.trim().length > 0
                    onClicked: backend.runIntent(q.text) // runIntent routes to CHAT when needed
                }
            }

            Text {
                Layout.fillWidth: true
                text: "Tip: Pin files first, then ask questions about symbols, imports, behavior, or responsibility."
                color: "#7c8aa6"
                font.pixelSize: 11
                elide: Text.ElideRight
            }
        }
    }

    // ----------------------------
    // Preview
    // ----------------------------
    Rectangle {
        Layout.fillWidth: true
        Layout.fillHeight: true
        radius: 18
        color: "#0f1420"
        border.color: "#232d3d"

        ColumnLayout {
            anchors.fill: parent
            anchors.margins: 14
            spacing: 10

            RowLayout {
                Layout.fillWidth: true
                Text { text: "Preview"; color: "#d7dde8"; font.pixelSize: 14 }
                Item { Layout.fillWidth: true }

                Button {
                    text: "Reveal"
                    enabled: backend.selectedPath.length > 0
                    onClicked: backend.revealSelectedFile()
                }
                Button {
                    text: "Open"
                    enabled: backend.selectedPath.length > 0
                    onClicked: backend.openSelectedFile()
                }
            }

            ScrollView {
                Layout.fillWidth: true
                Layout.fillHeight: true

                TextArea {
                    text: backend.preview
                    readOnly: true
                    wrapMode: TextArea.Wrap
                    color: "#e7ecf5"
                    background: Rectangle { color: "#0f1420" }
                    selectByMouse: true
                }
            }
        }
    }

    // ----------------------------
    // Intent
    // ----------------------------
    Rectangle {
        Layout.fillWidth: true
        Layout.preferredHeight: 160
        radius: 18
        color: "#0f1420"
        border.color: "#232d3d"

        ColumnLayout {
            anchors.fill: parent
            anchors.margins: 14
            spacing: 8

            Text { text: "Intent (intent_v1)"; color: "#d7dde8"; font.pixelSize: 14 }

            ScrollView {
                Layout.fillWidth: true
                Layout.fillHeight: true
                TextArea {
                    text: backend.intentText
                    readOnly: true
                    wrapMode: TextArea.Wrap
                    color: "#cfd7e8"
                    background: Rectangle { color: "#0f1420" }
                    selectByMouse: true
                }
            }
        }
    }

    // ----------------------------
    // Timeline Mode (Huge Differentiator)
    // ----------------------------
    Rectangle {
        Layout.fillWidth: true
        Layout.preferredHeight: 170
        radius: 18
        color: "#0f1420"
        border.color: "#232d3d"

        ColumnLayout {
            anchors.fill: parent
            anchors.margins: 14
            spacing: 8

            RowLayout {
                Layout.fillWidth: true
                Text { text: "Timeline"; color: "#d7dde8"; font.pixelSize: 14 }
                Item { Layout.fillWidth: true }
                Button { text: "Refresh"; onClicked: backend.refreshActivity() }
            }

            ListView {
                id: timelineList
                Layout.fillWidth: true
                Layout.fillHeight: true
                clip: true
                model: activityModel
                spacing: 6

                delegate: Rectangle {
                    width: timelineList.width
                    height: 44
                    radius: 12
                    color: "#121723"
                    border.color: "#232d3d"

                    Column {
                        anchors.fill: parent
                        anchors.margins: 8
                        spacing: 2

                        Text {
                            text: timestamp + "  •  " + source
                            color: "#9aa4b2"
                            font.pixelSize: 10
                            elide: Text.ElideRight
                        }
                        Text {
                            text: event
                            color: "#cfd7e8"
                            font.pixelSize: 11
                            elide: Text.ElideRight
                        }
                    }
                }
            }
        }
    }

    // ----------------------------
    // Undo
    // ----------------------------
    Rectangle {
        Layout.fillWidth: true
        Layout.preferredHeight: 140
        radius: 18
        color: "#0f1420"
        border.color: "#232d3d"

        ColumnLayout {
            anchors.fill: parent
            anchors.margins: 14
            spacing: 10

            RowLayout {
                Layout.fillWidth: true
                Text { text: "Undo (copy only)"; color: "#d7dde8"; font.pixelSize: 14 }
                Item { Layout.fillWidth: true }
                Button { text: "Refresh"; onClicked: backend.refreshUndo() }
            }

            Item {
                Layout.fillWidth: true
                Layout.fillHeight: true

                Text {
                    anchors.centerIn: parent
                    visible: undoList.count === 0
                    text: "No undo hints yet"
                    color: "#7c8aa6"
                    font.pixelSize: 12
                }

                ListView {
                    id: undoList
                    anchors.fill: parent
                    clip: true
                    model: undoModel
                    spacing: 4

                    delegate: Rectangle {
                        width: undoList.width
                        radius: 12
                        color: "#121723"
                        border.color: "#232d3d"
                        height: 40

                        RowLayout {
                            anchors.fill: parent
                            anchors.margins: 10
                            spacing: 10

                            Text {
                                Layout.fillWidth: true
                                text: command
                                color: "#cfd7e8"
                                elide: Text.ElideRight
                                font.pixelSize: 10
                            }

                            Button {
                                text: "Copy"
                                onClicked: {
                                    Qt.application.clipboard.setText(command)
                                    toast.show("Copied undo command")
                                }
                            }
                        }
                    }
                }
            }
        }
    }

    // ----------------------------
    // Diagnostics Panel (simple but valuable)
    // ----------------------------
    Rectangle {
        Layout.fillWidth: true
        Layout.preferredHeight: 92
        radius: 18
        color: "#0f1420"
        border.color: "#232d3d"

        ColumnLayout {
            anchors.fill: parent
            anchors.margins: 14
            spacing: 6

            Text { text: "Diagnostics"; color: "#d7dde8"; font.pixelSize: 14 }

            Text {
                Layout.fillWidth: true
                text: "Daemon: " + backend.status
                color: "#9aa4b2"
                font.pixelSize: 11
                elide: Text.ElideRight
            }

            Text {
                Layout.fillWidth: true
                text: "Pinned files: " + (backend.pinnedModel ? backend.pinnedModel.rowCount() : 0)
                color: "#9aa4b2"
                font.pixelSize: 11
                elide: Text.ElideRight
            }
        }
    }
}
}
}
