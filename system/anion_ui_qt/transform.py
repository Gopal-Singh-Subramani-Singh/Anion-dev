import re

with open("ui/Main.qml", "r") as f:
    content = f.read()

# We want to wrap tabStrip and tabStack inside a Drawer.
# Let's find tabStrip and tabStack.
strip_start = content.find("    // FLOATING TAB PILLS")
stack_end = content.find("    // -------------------------------------------------------------------------", strip_start)
if stack_end == -1:
    stack_end = content.find("    // DISCONNECTED STATE OVERLAY")

if strip_start != -1 and stack_end != -1:
    tabs_content = content[strip_start:stack_end]
    
    # We will replace the tabs_content with a new Layout that contains the Drawer and the AssistantView.
    
    new_layout = """
    // ══════════════════════════════════════
    // PHASE D: ASSISTANT-FIRST MAIN LAYOUT
    // ══════════════════════════════════════
    
    Button {
        id: toggleTabsBtn
        anchors.top: topBar.bottom
        anchors.left: parent.left
        anchors.margins: tokens.spaceLG
        text: "☰ System Panels"
        z: 100
        onClicked: systemDrawer.open()
    }

    Drawer {
        id: systemDrawer
        width: parent.width * 0.85
        height: parent.height - topBar.height - bottomDiag.height
        y: topBar.height
        edge: Qt.LeftEdge
        background: Rectangle {
            color: tokens.bgElevated
            border.color: tokens.borderThin
        }
        
        ColumnLayout {
            anchors.fill: parent
            anchors.margins: tokens.spaceLG
            
            // Re-inserted Tabs
""" + tabs_content.replace("anchors.horizontalCenter: parent.horizontalCenter", "Layout.alignment: Qt.AlignHCenter") \
                  .replace("anchors.top: topBar.bottom", "") \
                  .replace("anchors.topMargin: -tokens.cardPadding", "") \
                  .replace("anchors.top: tabStrip.bottom; anchors.left: parent.left; anchors.right: parent.right; anchors.bottom: bottomDiag.top", "Layout.fillWidth: true; Layout.fillHeight: true") + """
        }
    }

    // CENTER ASSISTANT (Always Visible)
    ColumnLayout {
        anchors.top: topBar.bottom
        anchors.bottom: bottomDiag.top
        anchors.horizontalCenter: parent.horizontalCenter
        width: Math.min(800, parent.width - 40)
        spacing: tokens.spaceLG

        AssistantView {
            Layout.fillWidth: true
            Layout.fillHeight: true
            chatModel: assistantChatModel
            pendingPlanId: backend.assistantPendingPlanId
        }

        SuggestionChip {
            Layout.alignment: Qt.AlignHCenter
            text: suggestionFeedModel.rowCount() > 0 ? backend.suggestionFeedData(0, "content") : ""
            onClicked: {
                if (text !== "") {
                    backend.sendAssistantMessage(text);
                }
            }
        }

        InputBar {
            id: assistantInputBar
            Layout.fillWidth: true
            onAccepted: function(text) {
                backend.sendAssistantMessage(text)
            }
        }
    }
"""
    
    new_content = content[:strip_start] + new_layout + content[stack_end:]
    
    with open("ui/Main_new.qml", "w") as f:
        f.write(new_content)
    print("Transformed Main.qml to Main_new.qml")
else:
    print("Could not find boundaries")
