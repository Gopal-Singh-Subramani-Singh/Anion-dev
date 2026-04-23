import QtQuick 2.15

Text {
    id: streamingText
    property bool isStreaming: false
    
    // Anion OS streaming text has a subtle pulse on the last characters if streaming
    opacity: 1.0
    
    SequentialAnimation on opacity {
        running: streamingText.isStreaming
        loops: Animation.Infinite
        NumberAnimation { from: 1.0; to: 0.7; duration: 400 }
        NumberAnimation { from: 0.7; to: 1.0; duration: 400 }
    }
}
