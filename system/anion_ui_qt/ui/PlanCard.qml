import QtQuick 2.15
import QtQuick.Controls 2.15
import QtQuick.Layouts 1.15

Rectangle {
    id: planCard
    radius: DesignTokens.radiusXL
    color: DesignTokens.bgElevated
    border.color: DesignTokens.accentAssist
    border.width: DesignTokens.borderThick
    
    property string planId: ""
    property string explanation: "I'll do the following based on your request..."
    property var steps: []
    
    height: contentLayout.implicitHeight + DesignTokens.spaceXL * 2
    
    ColumnLayout {
        id: contentLayout
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.top: parent.top
        anchors.margins: DesignTokens.spaceXL
        spacing: DesignTokens.spaceLG
        
        Text {
            text: "Plan Proposed"
            color: DesignTokens.accentAssist
            font.pixelSize: DesignTokens.fontCaption
            font.bold: true
            font.letterSpacing: 1.2
        }
        
        Text {
            Layout.fillWidth: true
            text: planCard.explanation
            color: DesignTokens.textWhite
            font.pixelSize: DesignTokens.fontBody
            wrapMode: Text.Wrap
            lineHeight: 1.4
        }
        
        // Secondary steps area
        Rectangle {
            Layout.fillWidth: true
            height: stepsColumn.implicitHeight + DesignTokens.spaceLG * 2
            color: DesignTokens.bgOverlay
            radius: DesignTokens.radiusLG
            
            ColumnLayout {
                id: stepsColumn
                anchors.fill: parent
                anchors.margins: DesignTokens.spaceLG
                spacing: DesignTokens.spaceSM
                
                Repeater {
                    model: planCard.steps
                    delegate: Text {
                        text: "→ " + modelData
                        color: DesignTokens.textTertiary
                        font.pixelSize: DesignTokens.fontBody
                    }
                }
            }
        }
        
        RowLayout {
            Layout.fillWidth: true
            spacing: DesignTokens.spaceLG
            
            Item { Layout.fillWidth: true } // spacer
            
            Button {
                text: "Cancel"
                background: Rectangle {
                    color: "transparent"
                    border.color: DesignTokens.borderThin
                    radius: DesignTokens.buttonRadius
                }
                contentItem: Text {
                    text: parent.text
                    color: DesignTokens.textMuted
                    horizontalAlignment: Text.AlignHCenter
                    verticalAlignment: Text.AlignVCenter
                }
                onClicked: backend.cancelAssistantPendingPlan()
            }
            
            Button {
                text: "Modify"
                background: Rectangle {
                    color: "transparent"
                    border.color: DesignTokens.accentPrimary
                    radius: DesignTokens.buttonRadius
                }
                contentItem: Text {
                    text: parent.text
                    color: DesignTokens.accentPrimary
                    horizontalAlignment: Text.AlignHCenter
                    verticalAlignment: Text.AlignVCenter
                }
            }
            
            Button {
                text: "Execute Plan"
                background: Rectangle {
                    color: DesignTokens.accentAssist
                    radius: DesignTokens.buttonRadius
                }
                contentItem: Text {
                    text: parent.text
                    color: "#000"
                    font.bold: true
                    horizontalAlignment: Text.AlignHCenter
                    verticalAlignment: Text.AlignVCenter
                }
                onClicked: backend.executeAssistantPendingPlan()
            }
        }
    }
}
