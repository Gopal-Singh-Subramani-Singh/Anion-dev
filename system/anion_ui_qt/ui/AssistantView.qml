import QtQuick 2.15
import QtQuick.Controls 2.15
import QtQuick.Layouts 1.15

Rectangle {
    id: assistantView
    color: "transparent"

    property var chatModel: null
    property string pendingPlanId: ""
    
    
    ColumnLayout {
        anchors.fill: parent
        anchors.margins: 0
        spacing: DesignTokens.spaceLG

        // Main chat view
        ListView {
            id: chatList
            Layout.fillWidth: true
            Layout.fillHeight: true
            model: assistantView.chatModel
            spacing: DesignTokens.spaceLG
            clip: true
            
            // Auto-scroll to bottom
            onCountChanged: {
                if (count > 0) positionViewAtEnd();
            }

            delegate: MessageBubble {
                width: chatList.width
                role: model.chatSender
                content: model.chatText
                timestamp: model.chatTs
                isStreaming: false
            }
        }
        
        // Plan state representation
        PlanCard {
            Layout.fillWidth: true
            visible: assistantView.pendingPlanId !== ""
            planId: assistantView.pendingPlanId
        }
        
    }
}
