import QtQuick
import QtQuick.Controls
import QtQuick.Controls.Material
import QtQuick.Layouts

// A card that groups related controls: a header with title, a short summary
// (what matters at a glance, also while collapsed) and optional controls on
// the right; clicking the header collapses it. Children go into the body,
// laid out as a column.
Pane {
    id: root
    property string title
    property string summary: ""
    property bool expanded: true
    property bool collapsible: true
    // controls shown in the header, right-aligned (e.g. a busy indicator)
    property alias headerItems: extras.data
    default property alias content: body.data

    Layout.fillWidth: true
    padding: 10
    topPadding: 6
    bottomPadding: root.expanded ? 10 : 6
    background: Rectangle {
        radius: 8
        // a light veil over the translucent sidebar, in either theme
        color: Qt.rgba(root.Material.foreground.r, root.Material.foreground.g,
                       root.Material.foreground.b, 0.05)
        border.width: 1
        border.color: Qt.rgba(root.Material.foreground.r, root.Material.foreground.g,
                              root.Material.foreground.b, 0.10)
    }

    ColumnLayout {
        anchors.left: parent.left
        anchors.right: parent.right
        spacing: 6

        RowLayout {
            id: header
            Layout.fillWidth: true
            Layout.minimumHeight: 30
            spacing: 6

            Label {
                text: root.collapsible ? (root.expanded ? "▾" : "▸") : ""
                visible: root.collapsible
                opacity: 0.7
                Layout.preferredWidth: 10
            }
            Label {
                text: root.title
                font.bold: true
            }
            Label {
                Layout.fillWidth: true
                horizontalAlignment: Text.AlignRight
                elide: Text.ElideRight
                text: root.summary
                opacity: 0.6
                font.pixelSize: 12
            }
            RowLayout {
                id: extras
                spacing: 4
            }

            TapHandler {
                enabled: root.collapsible
                onTapped: root.expanded = !root.expanded
            }
            HoverHandler {
                enabled: root.collapsible
                cursorShape: Qt.PointingHandCursor
            }
        }

        ColumnLayout {
            id: body
            Layout.fillWidth: true
            visible: root.expanded
            spacing: 6
        }
    }
}
