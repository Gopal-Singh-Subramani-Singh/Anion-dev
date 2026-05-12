// ModelHubPage.qml — Anion Model Hub: Full Page Component
import QtQuick 2.15
import QtQuick.Layouts 1.15
import QtQuick.Controls 2.15
import "."

Item {
    id: hubPage
    property var tokens: DesignTokens

    // ── State ──
    property int activeSection: 0  // 0=Discover, 1=Installed, 2=Roles, 3=Test
    property string searchText: ""
    property string activeFilter: "all"
    property string sortMode: "recommended"
    property string testModelId: ""
    property string testOutput: ""
    property bool testRunning: false

    // ── Section tabs ──
    ColumnLayout {
        anchors.fill: parent
        anchors.margins: tokens.spaceLG
        spacing: tokens.spaceMD

        // Header
        RowLayout {
            Layout.fillWidth: true
            spacing: tokens.spaceMD

            Text {
                text: "🧩"
                font.pixelSize: tokens.iconHero
            }
            Text {
                text: "MODEL HUB"
                color: tokens.textPrimary
                font.pixelSize: 16
                font.bold: true
                font.letterSpacing: tokens.letterSpacingLabel
            }
            Item { Layout.fillWidth: true }

            Row {
                spacing: tokens.spaceSM
                Layout.alignment: Qt.AlignVCenter | Qt.AlignRight

                // Hardware info pill
                Rectangle {
                    width: hwText.implicitWidth + 20
                    height: 24; radius: 12
                    color: Qt.rgba(0.29, 0.55, 1.0, 0.1)
                    border.color: Qt.rgba(0.29, 0.55, 1.0, 0.2)
                    Text {
                        id: hwText; anchors.centerIn: parent
                        text: "💻 " + backend.modelHubHardwareInfo
                        color: tokens.accentPrimary
                        font.pixelSize: 9
                    }
                }

                // Refresh local
                Rectangle {
                    width: 60; height: 24; radius: 12
                    color: Qt.rgba(1,1,1,0.05)
                    Text { anchors.centerIn: parent; text: "↻ Refresh"; color: tokens.textMuted; font.pixelSize: 9 }
                    MouseArea {
                        anchors.fill: parent; cursorShape: Qt.PointingHandCursor
                        onClicked: backend.refreshModelHub()
                    }
                }

                // Sync from Ollama library (web)
                Rectangle {
                    width: syncLabel.implicitWidth + 20; height: 24; radius: 12
                    color: Qt.rgba(0.91, 0.47, 0.98, 0.1)
                    border.color: Qt.rgba(0.91, 0.47, 0.98, 0.2)
                    Row {
                        anchors.centerIn: parent; spacing: 4
                        Text { text: "🌐"; font.pixelSize: 9 }
                        Text { id: syncLabel; text: "Sync Library"; color: "#e879f9"; font.pixelSize: 9; font.bold: true }
                    }
                    MouseArea {
                        anchors.fill: parent; cursorShape: Qt.PointingHandCursor
                        onClicked: backend.refreshModelHubLibrary()
                    }
                }

                // Library age
                Text {
                    text: backend.modelHubLibraryAge
                    color: tokens.textGhost; font.pixelSize: 8
                    anchors.verticalCenter: parent.verticalCenter
                }
            }
        }

        // Section tabs
        Row {
            Layout.alignment: Qt.AlignLeft
            spacing: tokens.spaceSM

            Repeater {
                model: [
                    { label: "Discover", icon: "🔍", idx: 0 },
                    { label: "Installed", icon: "📦", idx: 1 },
                    { label: "Roles", icon: "⚙", idx: 2 },
                    { label: "Test", icon: "🧪", idx: 3 }
                ]
                Rectangle {
                    width: secLabel.implicitWidth + 32
                    height: 28; radius: 14
                    property bool isActive: activeSection === modelData.idx
                    color: isActive ? Qt.rgba(0.29, 0.55, 1.0, 0.15) : Qt.rgba(1,1,1,0.03)
                    border.color: isActive ? Qt.rgba(0.29, 0.55, 1.0, 0.3) : "transparent"
                    Behavior on color { ColorAnimation { duration: tokens.motionFast } }

                    Row {
                        anchors.centerIn: parent; spacing: 4
                        Text { text: modelData.icon; font.pixelSize: 10; anchors.verticalCenter: parent.verticalCenter }
                        Text {
                            id: secLabel; text: modelData.label
                            color: isActive ? tokens.textWhite : tokens.textMuted
                            font.pixelSize: tokens.fontCaption; font.bold: true
                            font.letterSpacing: 0.5
                            anchors.verticalCenter: parent.verticalCenter
                        }
                    }
                    MouseArea {
                        anchors.fill: parent; cursorShape: Qt.PointingHandCursor
                        hoverEnabled: true
                        onEntered: if (!isActive) parent.color = Qt.rgba(1,1,1,0.06)
                        onExited: if (!isActive) parent.color = Qt.rgba(1,1,1,0.03)
                        onClicked: activeSection = modelData.idx
                    }
                }
            }
        }

        // ════════════════════════════════════════
        // SECTION CONTENT
        // ════════════════════════════════════════
        StackLayout {
            Layout.fillWidth: true
            Layout.fillHeight: true
            currentIndex: activeSection

            // ── Section 0: DISCOVER ──
            Flickable {
                contentHeight: discoverCol.implicitHeight + 40
                clip: true
                boundsBehavior: Flickable.StopAtBounds
                ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }

                ColumnLayout {
                    id: discoverCol
                    width: parent.width - 20
                    x: 10
                    spacing: tokens.spaceSM

                    // Search + filters
                    Rectangle {
                        Layout.fillWidth: true; height: 40; radius: tokens.radiusXL
                        color: tokens.bgSurface; border.color: tokens.borderDefault

                        RowLayout {
                            anchors.fill: parent; anchors.margins: 8; spacing: 8
                            Text { text: "🔍"; font.pixelSize: 12 }
                            TextField {
                                id: searchField
                                Layout.fillWidth: true
                                placeholderText: "Search models…"
                                color: tokens.textPrimary
                                placeholderTextColor: tokens.textPlaceholder
                                font.pixelSize: 12
                                background: null
                                onTextChanged: { searchText = text; backend.filterModelHub(text, activeFilter, sortMode) }
                            }
                        }
                    }

                    // Filter pills
                    Flow {
                        Layout.fillWidth: true
                        spacing: 6

                        Repeater {
                            model: ["all", "installed", "not_installed", "recommended", "chat", "code", "embeddings", "vision", "small", "medium", "large"]
                            Rectangle {
                                width: filtText.implicitWidth + 16
                                height: 22; radius: 11
                                property bool isActive: activeFilter === modelData
                                color: isActive ? Qt.rgba(0.29, 0.55, 1.0, 0.2) : Qt.rgba(1,1,1,0.04)
                                border.color: isActive ? Qt.rgba(0.29, 0.55, 1.0, 0.3) : "transparent"
                                Text {
                                    id: filtText; anchors.centerIn: parent
                                    text: modelData.charAt(0).toUpperCase() + modelData.slice(1).replace("_", " ")
                                    color: isActive ? tokens.textWhite : tokens.textMuted
                                    font.pixelSize: 8; font.bold: true
                                }
                                MouseArea {
                                    anchors.fill: parent; cursorShape: Qt.PointingHandCursor
                                    onClicked: { activeFilter = modelData; backend.filterModelHub(searchText, activeFilter, sortMode) }
                                }
                            }
                        }
                    }

                    // Sort
                    RowLayout {
                        Layout.fillWidth: true; spacing: 6
                        Text { text: "Sort:"; color: tokens.textMuted; font.pixelSize: 9 }
                        Repeater {
                            model: ["recommended", "alphabetical", "smallest", "largest"]
                            Text {
                                text: modelData.charAt(0).toUpperCase() + modelData.slice(1)
                                color: sortMode === modelData ? tokens.accentPrimary : tokens.textGhost
                                font.pixelSize: 9; font.bold: sortMode === modelData
                                MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: { sortMode = modelData; backend.filterModelHub(searchText, activeFilter, sortMode) } }
                            }
                        }
                    }

                    // Model cards list
                    Repeater {
                        model: backend.modelHubFilteredList

                        ModelCard {
                            Layout.fillWidth: true
                            tokens: hubPage.tokens
                            modelId: modelData.id || ""
                            displayName: modelData.display_name || ""
                            shortDescription: modelData.short_description || ""
                            family: modelData.family || ""
                            parameterSize: modelData.parameter_size || ""
                            category: modelData.category || ""
                            useCaseLabel: modelData.use_case_label || ""
                            hwRecommendation: modelData.hw_recommendation || ""
                            isInstalled: modelData.installed || false
                            isOfficial: modelData.official || false
                            isActive: modelData.is_active || false
                            operationStatus: modelData.operation_status || ""
                            purposeTags: modelData.purpose_tags || []
                            assignedRoles: modelData.assigned_roles || []
                            approxSizeGb: modelData.approximate_size_gb || 0

                            onInstallClicked: backend.installHubModel(modelId)
                            onDeleteClicked: backend.deleteHubModel(modelId)
                            onTestClicked: { activeSection = 3; testModelId = modelId }
                            onAssignClicked: backend.showRoleAssignDialog(modelId)
                        }
                    }

                    // Empty state
                    Text {
                        visible: !backend.modelHubFilteredList || backend.modelHubFilteredList.length === 0
                        text: searchText ? "No models match your search" : "Loading models…"
                        color: tokens.textEmpty
                        font.pixelSize: 12
                        Layout.alignment: Qt.AlignHCenter
                        Layout.topMargin: 40
                    }

                    Item { height: 30 }
                }
            }

            // ── Section 1: INSTALLED ──
            Flickable {
                contentHeight: installedCol.implicitHeight + 40
                clip: true
                boundsBehavior: Flickable.StopAtBounds
                ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }

                ColumnLayout {
                    id: installedCol
                    width: parent.width - 20
                    x: 10
                    spacing: tokens.spaceSM

                    Text {
                        text: "Installed Models"
                        color: tokens.textSecondary
                        font.pixelSize: 13; font.bold: true
                        Layout.bottomMargin: 4
                    }

                    Repeater {
                        model: backend.modelHubInstalledList

                        Rectangle {
                            Layout.fillWidth: true
                            height: instCol.implicitHeight + 20
                            radius: tokens.radiusXL
                            color: (modelData.is_active || false) ? Qt.rgba(0.29, 0.55, 1.0, 0.06) : tokens.bgElevated
                            border.color: (modelData.is_active || false) ? Qt.rgba(0.29, 0.55, 1.0, 0.2) : tokens.borderDefault

                            ColumnLayout {
                                id: instCol
                                anchors.fill: parent; anchors.margins: tokens.panelPadding
                                spacing: 6

                                RowLayout {
                                    Layout.fillWidth: true; spacing: 8
                                    Rectangle {
                                        width: 8; height: 8; radius: 4
                                        color: (modelData.is_active || false) ? tokens.success : tokens.textMuted
                                    }
                                    Text { text: modelData.display_name || modelData.id || ""; color: tokens.textPrimary; font.pixelSize: 12; font.bold: true; Layout.fillWidth: true }

                                    // Assigned roles
                                    Repeater {
                                        model: modelData.assigned_roles || []
                                        Rectangle {
                                            width: arText.implicitWidth + 12; height: 18; radius: 9
                                            color: Qt.rgba(1, 0.42, 0.24, 0.15)
                                            Text { id: arText; anchors.centerIn: parent; text: modelData; color: tokens.accentGoals; font.pixelSize: 8; font.bold: true }
                                        }
                                    }

                                    Text {
                                        text: {
                                            var s = modelData.installed_size_bytes || 0
                                            if (s > 1073741824) return (s / 1073741824).toFixed(1) + " GB"
                                            if (s > 1048576) return (s / 1048576).toFixed(0) + " MB"
                                            return modelData.parameter_size || ""
                                        }
                                        color: tokens.textMuted; font.pixelSize: 9; font.family: tokens.fontMono
                                    }
                                }

                                RowLayout {
                                    Layout.fillWidth: true; spacing: 8

                                    Rectangle {
                                        width: 50; height: 24; radius: 12
                                        color: Qt.rgba(0.66, 0.33, 0.97, 0.15)
                                        Text { anchors.centerIn: parent; text: "Test"; color: tokens.accentMemory; font.pixelSize: 9; font.bold: true }
                                        MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: { activeSection = 3; testModelId = modelData.id || "" } }
                                    }
                                    Rectangle {
                                        width: 60; height: 24; radius: 12
                                        color: Qt.rgba(0.29, 0.55, 1.0, 0.15)
                                        Text { anchors.centerIn: parent; text: "Assign"; color: tokens.accentPrimary; font.pixelSize: 9; font.bold: true }
                                        MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: backend.showRoleAssignDialog(modelData.id || "") }
                                    }
                                    Rectangle {
                                        width: 56; height: 24; radius: 12
                                        color: Qt.rgba(1, 0.27, 0.27, 0.12)
                                        Text { anchors.centerIn: parent; text: "Delete"; color: tokens.errorMuted; font.pixelSize: 9; font.bold: true }
                                        MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: backend.deleteHubModel(modelData.id || "") }
                                    }

                                    Item { Layout.fillWidth: true }
                                    Text { text: modelData.use_case_label || ""; color: tokens.textGhost; font.pixelSize: 9 }
                                }
                            }
                        }
                    }

                    Text {
                        visible: !backend.modelHubInstalledList || backend.modelHubInstalledList.length === 0
                        text: "No models installed yet. Go to Discover to install one."
                        color: tokens.textEmpty; font.pixelSize: 12
                        Layout.alignment: Qt.AlignHCenter; Layout.topMargin: 40
                    }
                    Item { height: 30 }
                }
            }

            // ── Section 2: ROLES ──
            Flickable {
                contentHeight: rolesCol.implicitHeight + 40
                clip: true
                boundsBehavior: Flickable.StopAtBounds
                ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }

                ColumnLayout {
                    id: rolesCol
                    width: parent.width - 20
                    x: 10
                    spacing: tokens.spaceMD

                    RowLayout {
                        Layout.fillWidth: true
                        Text { text: "Anion Brain Configuration"; color: tokens.textSecondary; font.pixelSize: 13; font.bold: true; Layout.fillWidth: true }
                        Rectangle {
                            width: restoreLabel.implicitWidth + 20; height: 24; radius: 12
                            color: Qt.rgba(1,1,1,0.05)
                            Text { id: restoreLabel; anchors.centerIn: parent; text: "↻ Restore Defaults"; color: tokens.textMuted; font.pixelSize: 9 }
                            MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: backend.restoreDefaultRoles() }
                        }
                    }

                    Text {
                        text: "Configure which model powers each Anion capability. Changes take effect immediately."
                        color: tokens.textMuted; font.pixelSize: tokens.fontCaption
                        Layout.fillWidth: true; wrapMode: Text.Wrap
                    }

                    // Role cards
                    Repeater {
                        model: backend.modelHubRolesList

                        Rectangle {
                            Layout.fillWidth: true
                            height: roleContent.implicitHeight + 24
                            radius: tokens.radiusXL
                            color: tokens.bgElevated
                            border.color: (modelData.assigned_model || "") === "" ? Qt.rgba(1, 0.75, 0.14, 0.2) : tokens.borderDefault

                            ColumnLayout {
                                id: roleContent
                                anchors.fill: parent; anchors.margins: tokens.panelPadding
                                spacing: 8

                                RowLayout {
                                    Layout.fillWidth: true; spacing: 8
                                    Text { text: modelData.icon || "⚙"; font.pixelSize: 16 }
                                    ColumnLayout {
                                        Layout.fillWidth: true; spacing: 2
                                        Text { text: modelData.name || ""; color: tokens.textPrimary; font.pixelSize: 12; font.bold: true }
                                        Text { text: modelData.description || ""; color: tokens.textTertiary; font.pixelSize: tokens.fontMeta; Layout.fillWidth: true }
                                    }
                                }

                                RowLayout {
                                    Layout.fillWidth: true; spacing: 8

                                    // Current model display
                                    Rectangle {
                                        Layout.fillWidth: true; height: 28; radius: 8
                                        color: tokens.bgSurface; border.color: tokens.borderDefault

                                        RowLayout {
                                            anchors.fill: parent; anchors.margins: 6; spacing: 6
                                            Rectangle {
                                                width: 6; height: 6; radius: 3
                                                color: (modelData.assigned_model || "") !== "" ? tokens.success : tokens.warning
                                            }
                                            Text {
                                                text: (modelData.assigned_model || "") !== "" ? (modelData.assigned_model || "") : "No model assigned"
                                                color: (modelData.assigned_model || "") !== "" ? tokens.textSecondary : tokens.warning
                                                font.pixelSize: 10; Layout.fillWidth: true
                                            }
                                        }
                                    }

                                    // Model picker combo
                                    ComboBox {
                                        id: roleCombo
                                        Layout.preferredWidth: 180; height: 28
                                        model: backend.modelHubInstalledNames
                                        background: Rectangle { color: tokens.bgSurface; radius: 8; border.color: tokens.borderDefault }
                                        contentItem: Text {
                                            text: roleCombo.displayText || "Select model…"
                                            color: tokens.textTertiary; font.pixelSize: 10
                                            verticalAlignment: Text.AlignVCenter; leftPadding: 6
                                        }
                                        onActivated: {
                                            var selectedModel = roleCombo.textAt(index)
                                            var roleKey = modelData.role_key || ""
                                            if (selectedModel && roleKey) {
                                                backend.assignHubModelRole(roleKey, selectedModel)
                                            }
                                        }
                                    }

                                    // Clear button
                                    Rectangle {
                                        visible: (modelData.assigned_model || "") !== ""
                                        width: 24; height: 24; radius: 12
                                        color: Qt.rgba(1, 0.27, 0.27, 0.1)
                                        Text { anchors.centerIn: parent; text: "✕"; color: tokens.errorMuted; font.pixelSize: 10 }
                                        MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: backend.clearHubModelRole(modelData.role_key || "") }
                                    }
                                }

                                // Warning if no model
                                Text {
                                    visible: (modelData.assigned_model || "") === "" && (modelData.suggested_model || "") !== ""
                                    text: "💡 Suggested: " + (modelData.suggested_model || "")
                                    color: tokens.warning; font.pixelSize: 9
                                }
                            }
                        }
                    }

                    Item { height: 30 }
                }
            }

            // ── Section 3: TEST ──
            Flickable {
                contentHeight: testCol.implicitHeight + 40
                clip: true
                boundsBehavior: Flickable.StopAtBounds
                ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }

                ColumnLayout {
                    id: testCol
                    width: parent.width - 20
                    x: 10
                    spacing: tokens.spaceMD

                    Text { text: "Quick Model Test"; color: tokens.textSecondary; font.pixelSize: 13; font.bold: true }
                    Text { text: "Try a model before assigning it to an Anion role."; color: tokens.textMuted; font.pixelSize: tokens.fontCaption }

                    // Model picker
                    RowLayout {
                        Layout.fillWidth: true; spacing: 8
                        Text { text: "Model:"; color: tokens.textTertiary; font.pixelSize: 10 }
                        ComboBox {
                            id: testModelCombo
                            Layout.preferredWidth: 220; height: 30
                            model: backend.modelHubInstalledNames
                            background: Rectangle { color: tokens.bgSurface; radius: 8; border.color: tokens.borderDefault }
                            contentItem: Text { text: testModelCombo.displayText; color: tokens.textSecondary; font.pixelSize: 11; verticalAlignment: Text.AlignVCenter; leftPadding: 8 }
                            Component.onCompleted: {
                                if (testModelId && backend.modelHubInstalledNames) {
                                    var idx = backend.modelHubInstalledNames.indexOf(testModelId)
                                    if (idx >= 0) currentIndex = idx
                                }
                            }
                        }
                    }

                    // Preset prompts
                    RowLayout {
                        Layout.fillWidth: true; spacing: 6
                        Text { text: "Presets:"; color: tokens.textMuted; font.pixelSize: 9 }
                        Repeater {
                            model: [
                                { label: "General chat", prompt: "Hello! Tell me something interesting about yourself in 2 sentences." },
                                { label: "Coding help", prompt: "Write a Python function that reverses a linked list. Be concise." },
                                { label: "Summarize", prompt: "Summarize the concept of machine learning in exactly 3 sentences for a beginner." }
                            ]
                            Rectangle {
                                width: presetText.implicitWidth + 14; height: 22; radius: 11
                                color: Qt.rgba(1,1,1,0.05)
                                Text { id: presetText; anchors.centerIn: parent; text: modelData.label; color: tokens.textMuted; font.pixelSize: 8; font.bold: true }
                                MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: testPromptField.text = modelData.prompt }
                            }
                        }
                    }

                    // Prompt input
                    Rectangle {
                        Layout.fillWidth: true; height: 80; radius: tokens.radiusXL
                        color: tokens.bgSurface; border.color: tokens.borderDefault

                        TextArea {
                            id: testPromptField
                            anchors.fill: parent; anchors.margins: 8
                            placeholderText: "Enter a test prompt…"
                            color: tokens.textPrimary; placeholderTextColor: tokens.textPlaceholder
                            font.pixelSize: 11; wrapMode: TextArea.Wrap
                            background: null
                            text: "Hello! Briefly introduce yourself in 2 sentences."
                        }
                    }

                    // Run / Cancel
                    RowLayout {
                        Layout.fillWidth: true; spacing: 8
                        Rectangle {
                            width: 80; height: 30; radius: 15
                            color: testRunning ? tokens.textMuted : tokens.success
                            opacity: runMa.containsMouse ? 0.9 : 0.75
                            Text { anchors.centerIn: parent; text: testRunning ? "Running…" : "▶ Run Test"; color: tokens.bgDeep; font.pixelSize: 10; font.bold: true }
                            MouseArea {
                                id: runMa; anchors.fill: parent; cursorShape: Qt.PointingHandCursor; hoverEnabled: true
                                enabled: !testRunning
                                onClicked: {
                                    testRunning = true
                                    testOutput = ""
                                    var mid = testModelCombo.currentText || ""
                                    backend.testHubModel(mid, testPromptField.text)
                                }
                            }
                        }
                        Item { Layout.fillWidth: true }
                    }

                    // Output
                    Rectangle {
                        Layout.fillWidth: true
                        Layout.preferredHeight: Math.max(120, testOutputText.implicitHeight + 24)
                        radius: tokens.radiusXL
                        color: tokens.bgSurface; border.color: tokens.borderDefault
                        visible: testOutput !== "" || testRunning

                        ColumnLayout {
                            anchors.fill: parent; anchors.margins: tokens.panelPadding
                            spacing: 6

                            RowLayout {
                                Layout.fillWidth: true
                                Text { text: "OUTPUT"; color: tokens.accentMemory; font.pixelSize: 9; font.bold: true; font.letterSpacing: 1 }
                                Item { Layout.fillWidth: true }
                                Text { text: backend.modelHubTestLatency; color: tokens.textGhost; font.pixelSize: 9; font.family: tokens.fontMono }
                            }

                            // Spinner
                            Rectangle {
                                visible: testRunning
                                width: 16; height: 16; radius: 8; color: tokens.accentMemory; Layout.alignment: Qt.AlignHCenter
                                SequentialAnimation on opacity {
                                    loops: Animation.Infinite
                                    NumberAnimation { from: 1; to: 0.2; duration: 500 }
                                    NumberAnimation { from: 0.2; to: 1; duration: 500 }
                                }
                            }

                            ScrollView {
                                Layout.fillWidth: true; Layout.fillHeight: true
                                TextArea {
                                    id: testOutputText
                                    text: testOutput || backend.modelHubTestOutput
                                    readOnly: true; wrapMode: TextArea.Wrap
                                    color: tokens.textSecondary; font.pixelSize: 11; font.family: tokens.fontMono
                                    background: null
                                }
                            }
                        }
                    }

                    Item { height: 30 }
                }
            }
        }
    }

    // ── Connect backend signals ──
    Connections {
        target: backend
        function onModelHubTestResultReady(result) {
            testRunning = false
            testOutput = result
        }
    }
}
