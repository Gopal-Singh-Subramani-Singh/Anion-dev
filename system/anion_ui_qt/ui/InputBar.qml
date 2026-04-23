import QtQuick 2.15
import QtQuick.Controls 2.15
import QtQuick.Layouts 1.15

Rectangle {
    id: inputBar
    height: 60
    radius: DesignTokens.radiusPill
    color: DesignTokens.bgOverlay
    border.color: DesignTokens.borderDefault
    border.width: DesignTokens.borderThin
    
    property alias text: q.text
    signal accepted(string text)
    
    RowLayout {
        anchors.fill: parent
        anchors.margins: DesignTokens.spaceLG
        spacing: DesignTokens.spaceLG

        Text {
            text: "✨"
            color: DesignTokens.accentPrimary
            font.pixelSize: DesignTokens.iconMD
            Layout.alignment: Qt.AlignVCenter
        }
        
        TextField {
            id: q
            Layout.fillWidth: true
            Layout.fillHeight: true
            placeholderText: "Ask Anion to do something..."
            color: DesignTokens.textWhite
            selectionColor: DesignTokens.accentPrimaryMuted
            placeholderTextColor: DesignTokens.textPlaceholder
            background: null
            focus: true
            font.pixelSize: DesignTokens.fontHeading
            font.weight: DesignTokens.fontWeightLight
            verticalAlignment: TextInput.AlignVCenter
            
            onAccepted: {
                if (q.text.trim().length > 0) {
                    inputBar.accepted(q.text.trim());
                    q.text = "";
                }
            }
        }
    }
}
