// ModelCard.qml — Anion Model Hub: Individual Model Card
import QtQuick 2.15
import QtQuick.Layouts 1.15
import QtQuick.Controls 2.15
import "."

Rectangle {
    id: card
    property var tokens: DesignTokens
    
    // Model data properties
    property string modelId: ""
    property string displayName: ""
    property string shortDescription: ""
    property string family: ""
    property string parameterSize: ""
    property string category: ""  // small, medium, large
    property string useCaseLabel: ""
    property string hwRecommendation: ""  // recommended, usable, heavy
    property bool isInstalled: false
    property bool isOfficial: true
    property bool isActive: false  // assigned to a role
    property string operationStatus: ""  // installing, deleting, ""
    property var purposeTags: []
    property var assignedRoles: []
    property real approxSizeGb: 0
    
    // Signals
    signal installClicked(string modelId)
    signal deleteClicked(string modelId)
    signal testClicked(string modelId)
    signal assignClicked(string modelId)
    signal detailsClicked(string modelId)
    
    width: parent ? parent.width : 300
    height: cardContent.implicitHeight + 24
    radius: tokens.radiusXL
    color: {
        if (isActive) return Qt.rgba(0.29, 0.55, 1.0, 0.06)
        return tokens.bgElevated
    }
    border.color: {
        if (isActive) return Qt.rgba(0.29, 0.55, 1.0, 0.25)
        if (hwRecommendation === "recommended" && !isInstalled) return Qt.rgba(0.0, 1.0, 0.53, 0.15)
        return tokens.borderDefault
    }
    border.width: tokens.borderThin

    Behavior on color { ColorAnimation { duration: tokens.motionFast } }
    Behavior on border.color { ColorAnimation { duration: tokens.motionFast } }

    ColumnLayout {
        id: cardContent
        anchors.fill: parent
        anchors.margins: tokens.panelPadding
        spacing: tokens.spaceSM

        // Row 1: Name + badges
        RowLayout {
            Layout.fillWidth: true
            spacing: tokens.spaceSM

            Text {
                text: displayName || modelId
                color: tokens.textPrimary
                font.pixelSize: 13
                font.bold: true
                Layout.fillWidth: true
                elide: Text.ElideRight
            }

            // Hw recommendation badge
            Rectangle {
                visible: hwRecommendation === "recommended"
                width: recLabel.implicitWidth + 12
                height: 18; radius: 9
                color: Qt.rgba(0, 1, 0.53, 0.12)
                Text { id: recLabel; anchors.centerIn: parent; text: "✓ Recommended"; color: tokens.success; font.pixelSize: 8; font.bold: true }
            }
            Rectangle {
                visible: hwRecommendation === "heavy"
                width: heavyLabel.implicitWidth + 12
                height: 18; radius: 9
                color: Qt.rgba(1, 0.27, 0.27, 0.12)
                Text { id: heavyLabel; anchors.centerIn: parent; text: "Heavy"; color: tokens.error; font.pixelSize: 8; font.bold: true }
            }

            // Installed badge
            Rectangle {
                visible: isInstalled
                width: instLabel.implicitWidth + 12
                height: 18; radius: 9
                color: Qt.rgba(0.29, 0.55, 1.0, 0.15)
                Text { id: instLabel; anchors.centerIn: parent; text: "Installed"; color: tokens.accentPrimary; font.pixelSize: 8; font.bold: true }
            }
        }

        // Row 2: Use case + size
        RowLayout {
            Layout.fillWidth: true
            spacing: tokens.spaceSM

            Text {
                text: useCaseLabel || shortDescription
                color: tokens.textTertiary
                font.pixelSize: tokens.fontCaption
                Layout.fillWidth: true
                elide: Text.ElideRight
                maximumLineCount: 1
            }
            Text {
                text: parameterSize + (approxSizeGb > 0 ? " · ~" + approxSizeGb.toFixed(1) + " GB" : "")
                color: tokens.textMuted
                font.pixelSize: tokens.fontMeta
                font.family: tokens.fontMono
            }
        }

        // Row 3: Tags
        Flow {
            Layout.fillWidth: true
            spacing: 4
            
            Repeater {
                model: purposeTags || []
                Rectangle {
                    width: tagText.implicitWidth + 10
                    height: 16; radius: 8
                    color: {
                        var t = modelData.toLowerCase()
                        if (t === "code") return Qt.rgba(0.66, 0.33, 0.97, 0.15)
                        if (t === "embeddings") return Qt.rgba(0.13, 0.83, 0.93, 0.15)
                        if (t === "vision") return Qt.rgba(0.98, 0.75, 0.14, 0.15)
                        if (t === "fast") return Qt.rgba(0, 1, 0.53, 0.15)
                        return Qt.rgba(1, 1, 1, 0.06)
                    }
                    Text {
                        id: tagText; anchors.centerIn: parent
                        text: modelData
                        color: {
                            var t = modelData.toLowerCase()
                            if (t === "code") return "#a855f7"
                            if (t === "embeddings") return "#22d3ee"
                            if (t === "vision") return "#fbbf24"
                            if (t === "fast") return tokens.success
                            return tokens.textMuted
                        }
                        font.pixelSize: 7; font.bold: true; font.letterSpacing: 0.5
                        // Capitalize
                        Component.onCompleted: text = modelData.charAt(0).toUpperCase() + modelData.slice(1)
                    }
                }
            }

            // Assigned role badges
            Repeater {
                model: assignedRoles || []
                Rectangle {
                    width: roleTagText.implicitWidth + 10
                    height: 16; radius: 8
                    color: Qt.rgba(1, 0.42, 0.24, 0.15)
                    Text {
                        id: roleTagText; anchors.centerIn: parent
                        text: "⚙ " + modelData
                        color: tokens.accentGoals
                        font.pixelSize: 7; font.bold: true
                    }
                }
            }
        }

        // Row 4: Action buttons
        RowLayout {
            Layout.fillWidth: true
            spacing: tokens.spaceSM

            // Install / Delete
            Rectangle {
                visible: !isInstalled && operationStatus === ""
                width: 70; height: 26; radius: 13
                color: tokens.success
                opacity: installMa.containsMouse ? 0.9 : 0.75
                Behavior on opacity { NumberAnimation { duration: tokens.motionMicro } }
                Text { anchors.centerIn: parent; text: "Install"; color: tokens.bgDeep; font.pixelSize: 9; font.bold: true }
                MouseArea { id: installMa; anchors.fill: parent; cursorShape: Qt.PointingHandCursor; hoverEnabled: true; onClicked: card.installClicked(modelId) }
            }

            Rectangle {
                visible: isInstalled && operationStatus === ""
                width: 60; height: 26; radius: 13
                color: Qt.rgba(1, 0.27, 0.27, 0.15)
                opacity: delMa.containsMouse ? 1.0 : 0.7
                Behavior on opacity { NumberAnimation { duration: tokens.motionMicro } }
                Text { anchors.centerIn: parent; text: "Delete"; color: tokens.errorMuted; font.pixelSize: 9; font.bold: true }
                MouseArea { id: delMa; anchors.fill: parent; cursorShape: Qt.PointingHandCursor; hoverEnabled: true; onClicked: card.deleteClicked(modelId) }
            }

            // Operation in progress
            Rectangle {
                visible: operationStatus !== ""
                width: opLabel.implicitWidth + 24; height: 26; radius: 13
                color: Qt.rgba(0.98, 0.75, 0.14, 0.15)
                RowLayout {
                    anchors.centerIn: parent; spacing: 4
                    Rectangle {
                        width: 8; height: 8; radius: 4; color: tokens.warning
                        SequentialAnimation on opacity {
                            loops: Animation.Infinite
                            NumberAnimation { from: 1; to: 0.3; duration: 600 }
                            NumberAnimation { from: 0.3; to: 1; duration: 600 }
                        }
                    }
                    Text { id: opLabel; text: operationStatus === "installing" ? "Installing…" : "Deleting…"; color: tokens.warning; font.pixelSize: 9; font.bold: true }
                }
            }

            // Test button
            Rectangle {
                visible: isInstalled && operationStatus === ""
                width: 50; height: 26; radius: 13
                color: Qt.rgba(0.66, 0.33, 0.97, 0.15)
                opacity: testMa.containsMouse ? 1.0 : 0.7
                Behavior on opacity { NumberAnimation { duration: tokens.motionMicro } }
                Text { anchors.centerIn: parent; text: "Test"; color: tokens.accentMemory; font.pixelSize: 9; font.bold: true }
                MouseArea { id: testMa; anchors.fill: parent; cursorShape: Qt.PointingHandCursor; hoverEnabled: true; onClicked: card.testClicked(modelId) }
            }

            // Assign role button
            Rectangle {
                visible: isInstalled && operationStatus === ""
                width: 70; height: 26; radius: 13
                color: Qt.rgba(0.29, 0.55, 1.0, 0.15)
                opacity: assignMa.containsMouse ? 1.0 : 0.7
                Behavior on opacity { NumberAnimation { duration: tokens.motionMicro } }
                Text { anchors.centerIn: parent; text: "Assign"; color: tokens.accentPrimary; font.pixelSize: 9; font.bold: true }
                MouseArea { id: assignMa; anchors.fill: parent; cursorShape: Qt.PointingHandCursor; hoverEnabled: true; onClicked: card.assignClicked(modelId) }
            }

            Item { Layout.fillWidth: true }

            // Family label
            Text {
                text: family
                color: tokens.textGhost
                font.pixelSize: tokens.fontMeta
                font.family: tokens.fontMono
            }
        }
    }

    // Hover effect
    MouseArea {
        anchors.fill: parent
        hoverEnabled: true
        acceptedButtons: Qt.NoButton
        onEntered: card.color = isActive ? Qt.rgba(0.29, 0.55, 1.0, 0.09) : Qt.rgba(1, 1, 1, 0.03)
        onExited: card.color = isActive ? Qt.rgba(0.29, 0.55, 1.0, 0.06) : tokens.bgElevated
    }
}
