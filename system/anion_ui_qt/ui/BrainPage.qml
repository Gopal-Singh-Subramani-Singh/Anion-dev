import QtQuick 2.15
import QtWebEngine 1.15

Item {
    id: brainRoot
    clip: true

    WebEngineView {
        id: webview
        anchors.fill: parent
        url: "file:///home/aniondev/anion/test_brain.html"
        settings.showScrollBars: false
        settings.localContentCanAccessRemoteUrls: true
        settings.localContentCanAccessFileUrls: true
        settings.allowRunningInsecureContent: true
        settings.javascriptEnabled: true

        onLoadingChanged: function(loadRequest) {
            console.log("WebEngine Load status:", loadRequest.status, "ErrorCode:", loadRequest.errorCode, "ErrorString:", loadRequest.errorString, "URL:", loadRequest.url)
        }
    }
}
