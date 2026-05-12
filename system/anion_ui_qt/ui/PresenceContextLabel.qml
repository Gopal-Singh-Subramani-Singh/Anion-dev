// PresenceContextLabel.qml — Phase E: Compact Context Label for Ambient Bar
// Renders a single key-value context pair (icon + label) in minimal space.
// Reusable across workspace, session, focus context fields.

import QtQuick 2.15
import QtQuick.Layouts 1.15
import "."

Item {
    id: contextLabel
    width: row.implicitWidth
    height: 24

    property string icon: ""
    property string label: ""
    property color labelColor: DesignTokens.textTertiary
    property int maxLabelWidth: 120

    RowLayout {
        id: row
        anchors.verticalCenter: parent.verticalCenter
        spacing: 4

        Text {
            visible: contextLabel.icon !== ""
            text: contextLabel.icon
            font.pixelSize: DesignTokens.fontMeta
            color: DesignTokens.textMuted
            opacity: 0.8
        }

        Text {
            text: contextLabel.label
            color: contextLabel.labelColor
            font.pixelSize: DesignTokens.fontMeta
            font.letterSpacing: 0.3
            elide: Text.ElideRight
            maximumLineCount: 1
            Layout.maximumWidth: contextLabel.maxLabelWidth
        }
    }
}
