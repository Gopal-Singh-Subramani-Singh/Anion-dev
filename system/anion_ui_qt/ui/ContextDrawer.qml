import QtQuick 2.15
import QtQuick.Controls 2.15
import QtQuick.Layouts 1.15

Rectangle {
    id: contextDrawer
    width: isOpen ? 300 : 0
    clip: true
    color: DesignTokens.bgSurface
    border.color: DesignTokens.borderThin
    border.width: 1
    
    property bool isOpen: false
    property string title: "Context"
    default property alias content: contentArea.data
    
    Behavior on width { NumberAnimation { duration: DesignTokens.motionNormal; easing.type: Easing.OutCubic } }
    
    ColumnLayout {
        width: 300
        anchors.top: parent.top
        anchors.bottom: parent.bottom
        anchors.left: parent.left
        anchors.margins: DesignTokens.spaceLG
        spacing: DesignTokens.spaceLG
        
        RowLayout {
            Layout.fillWidth: true
            Text {
                text: contextDrawer.title
                color: DesignTokens.textSecondary
                font.pixelSize: DesignTokens.fontCaption
                font.bold: true
                font.letterSpacing: 1.2
            }
            Item { Layout.fillWidth: true }
            Text {
                text: "✕"
                color: DesignTokens.textMuted
                font.pixelSize: DesignTokens.fontCaption
                MouseArea {
                    anchors.fill: parent
                    anchors.margins: -10
                    cursorShape: Qt.PointingHandCursor
                    onClicked: contextDrawer.isOpen = false
                }
            }
        }
        
        Item {
            id: contentArea
            Layout.fillWidth: true
            Layout.fillHeight: true
        }
    }
}
