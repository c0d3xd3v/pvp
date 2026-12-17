import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import Pvp

// Floating overlay with the clip-plane axis buttons. Shows itself while
// clipping is on; the on/off switch stays in the side page's rendering
// controls (which are recreated per file, so the state comes from SceneCtrl).
Rectangle {
    id: root
    visible: active
    radius: 6
    color: Qt.rgba(0, 0, 0, 0.72)
    border.color: Qt.rgba(1, 1, 1, 0.12)
    border.width: 1
    implicitWidth: content.implicitWidth + 16
    implicitHeight: content.implicitHeight + 16
    z: 100

    property bool active: false
    // ClipPlane keeps its normal across file loads, so this does too
    property string currentAxis: "x"

    Connections {
        target: SceneCtrl
        function onClippingEnabledChanged(enabled) { root.active = enabled }
    }

    // keep clicks on the panel away from the VTK view underneath
    MouseArea { anchors.fill: parent; acceptedButtons: Qt.AllButtons }

    RowLayout {
        id: content
        anchors.centerIn: parent
        spacing: 4

        Label {
            text: qsTr("Clip plane")
            color: "white"
            font.bold: true
            Layout.rightMargin: 4
        }

        // + on top, − below, one column per axis
        GridLayout {
            columns: 3
            rowSpacing: -6      // Material buttons carry their own vertical inset
            columnSpacing: 2

            Repeater {
                model: [
                    { label: "+x", axis: "x"  },
                    { label: "+y", axis: "y"  },
                    { label: "+z", axis: "z"  },
                    { label: "−x", axis: "-x" },
                    { label: "−y", axis: "-y" },
                    { label: "−z", axis: "-z" }
                ]
                delegate: Button {
                    required property var modelData
                    text: modelData.label
                    Layout.preferredWidth: 44
                    leftPadding: 2
                    rightPadding: 2
                    highlighted: root.currentAxis === modelData.axis
                    onClicked: {
                        root.currentAxis = modelData.axis
                        SceneCtrl.setClipAxis(modelData.axis)
                    }
                }
            }
        }
    }
}
