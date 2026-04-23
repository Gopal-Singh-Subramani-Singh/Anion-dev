import QtQuick 2.15
import QtQuick.Controls 2.15
import QtQuick.Layouts 1.15

Item {
    id: messageBubble
    width: parent.width
    height: layout.implicitHeight
    
    property string role: "assistant"
    property string content: ""
    property string timestamp: ""
    property bool isStreaming: false

    property bool isUser: role === "user"

    ColumnLayout {
        id: layout
        anchors.left: isUser ? undefined : parent.left
        anchors.right: isUser ? parent.right : undefined
        width: Math.min(parent.width * 0.8, contentText.implicitWidth + DesignTokens.spaceXL * 2)

        Rectangle {
            Layout.fillWidth: true
            height: contentText.implicitHeight + DesignTokens.spaceLG * 2
            radius: DesignTokens.radiusXL
            color: isUser ? DesignTokens.accentPrimaryBg : DesignTokens.bgElevated
            border.color: isUser ? DesignTokens.accentPrimaryMuted : DesignTokens.borderThin
            border.width: DesignTokens.borderThin

            // subtle glow when streaming
            SequentialAnimation on border.color {
                running: messageBubble.isStreaming && !isUser
                loops: Animation.Infinite
                ColorAnimation { from: DesignTokens.borderThin; to: DesignTokens.accentAssist; duration: 800 }
                ColorAnimation { from: DesignTokens.accentAssist; to: DesignTokens.borderThin; duration: 800 }
            }

            StreamingText {
                id: contentText
                anchors.fill: parent
                anchors.margins: DesignTokens.spaceLG
                text: messageBubble.content
                color: DesignTokens.textWhite
                font.pixelSize: DesignTokens.fontBody
                wrapMode: Text.Wrap
                lineHeight: 1.4
                isStreaming: messageBubble.isStreaming
            }
        }
        
        Text {
            Layout.alignment: isUser ? Qt.AlignRight : Qt.AlignLeft
            text: isUser ? "You • " + messageBubble.timestamp : "Anion • " + messageBubble.timestamp
            color: DesignTokens.textMuted
            font.pixelSize: DesignTokens.fontMicro
            opacity: 0.6
        }
    }
}
