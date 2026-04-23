import QtQuick 2.15
import QtQuick.Controls 2.15
import QtQuick.Layouts 1.15

Rectangle {
    id: suggestionChip
    height: 32
    width: chipRow.implicitWidth + DesignTokens.spaceXL
    radius: 16
    color: Qt.rgba(0.12, 0.15, 0.22, 0.85)
    border.color: Qt.rgba(1, 1, 1, 0.08)
    border.width: 1
    
    property string text: ""
    signal clicked()
    signal dismissed()
    
    opacity: text !== "" ? 1.0 : 0.0
    Behavior on opacity { NumberAnimation { duration: 300 } }
    
    RowLayout {
        id: chipRow
        anchors.centerIn: parent
        spacing: DesignTokens.spaceSM
        
        Text {
            text: "💡"
            font.pixelSize: 12
        }
        Text {
            text: suggestionChip.text
            color: "#9ab4e0"
            font.pixelSize: 12
        }
        Text {
            text: "✕"
            color: "#6a8ac0"
            font.pixelSize: 10
            MouseArea {
                anchors.fill: parent
                anchors.margins: -4
                cursorShape: Qt.PointingHandCursor
                onClicked: suggestionChip.dismissed()
            }
        }
    }
    
    MouseArea {
        anchors.fill: parent
        cursorShape: Qt.PointingHandCursor
        hoverEnabled: true
        onEntered: parent.color = Qt.rgba(0.15, 0.2, 0.3, 0.9)
        onExited: parent.color = Qt.rgba(0.12, 0.15, 0.22, 0.85)
        onClicked: suggestionChip.clicked()
    }
}
