import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import Pvp

// Legend for the tet coloring by quality: the measure's fixed color range
// (same red → green hue ramp as SceneCtrl.set_volume_cell_scalars), the
// "poor" limit, and where this mesh's min and max actually sit. Shows itself
// only while the colored tet mesh is on screen: "Color by quality" on,
// metrics available and the volume shown (Meshing tab).
Rectangle {
    id: root
    visible: QualityCtrl.colorByQuality && QualityCtrl.available && SceneCtrl.volumeShown
    radius: 6
    color: Qt.rgba(0, 0, 0, 0.72)
    border.color: Qt.rgba(1, 1, 1, 0.12)
    border.width: 1
    implicitWidth: content.implicitWidth + 16
    implicitHeight: content.implicitHeight + 16
    z: 100

    readonly property var scale: QualityCtrl.colorScale
    readonly property var stats: QualityCtrl.summary
    readonly property int steps: 64
    readonly property real barHeight: 220

    function fmt(x) {
        if (x === undefined || isNaN(x)) return "–"
        return Math.abs(x) >= 10 ? Number(x).toFixed(0)
             : Math.abs(x) >= 1 ? Number(x).toFixed(1) : Number(x).toFixed(2)
    }
    // value -> y on the bar (hi at the top)
    function yOf(v) {
        var t = (v - scale.lo) / (scale.hi - scale.lo)
        return (1 - Math.min(Math.max(t, 0), 1)) * barHeight
    }
    // same ramp as the VTK lookup table: hue 0 (red, bad) … 1/3 (green, good)
    function colorAt(t) {
        var h = (scale.badIsLow ? t : 1 - t) / 3
        return Qt.hsva(h, 0.85, 0.95, 1)
    }

    // keep clicks on the panel away from the VTK view underneath
    MouseArea { anchors.fill: parent; acceptedButtons: Qt.AllButtons }

    ColumnLayout {
        id: content
        anchors.centerIn: parent
        spacing: 6

        Label {
            text: root.scale.label
            color: "white"
            font.bold: true
            Layout.alignment: Qt.AlignHCenter
        }

        Item {
            Layout.alignment: Qt.AlignHCenter
            implicitWidth: 120
            implicitHeight: root.barHeight

            // the ramp, drawn as thin bands from hi (top) to lo (bottom)
            Column {
                id: bar
                x: 40
                width: 18
                Repeater {
                    model: root.steps
                    delegate: Rectangle {
                        required property int index
                        width: bar.width
                        height: root.barHeight / root.steps
                        color: root.colorAt(1 - (index + 0.5) / root.steps)
                    }
                }
            }
            Rectangle {
                x: bar.x; width: bar.width; height: root.barHeight
                color: "transparent"; border.color: Qt.rgba(1, 1, 1, 0.4); border.width: 1
            }

            // scale ticks: lo, middle, hi
            Repeater {
                model: 3
                delegate: Item {
                    required property int index
                    readonly property real v: root.scale.lo + (root.scale.hi - root.scale.lo) * index / 2
                    y: root.yOf(v)
                    Rectangle { x: bar.x - 4; width: 4; height: 1; color: "white" }
                    Label {
                        x: bar.x - 6 - width
                        y: -height / 2
                        text: root.fmt(parent.v)
                        color: "white"
                    }
                }
            }

            // poor limit: everything beyond it counts as poor
            Rectangle {
                x: bar.x - 3; width: bar.width + 6; height: 2
                y: root.yOf(root.scale.poorLimit) - 1
                color: "white"
            }

            // this mesh's range: min and max of the current measure; the
            // upper label moves up when the two would overlap
            readonly property real minY: root.yOf(root.stats.min ?? root.scale.lo)
            readonly property real maxY: Math.min(root.yOf(root.stats.max ?? root.scale.hi), minY - 14)
            Repeater {
                model: [ { key: "min", text: "min" }, { key: "max", text: "max" } ]
                delegate: Item {
                    required property var modelData
                    readonly property real v: root.stats[modelData.key] ?? NaN
                    visible: !isNaN(v)
                    y: modelData.key === "min" ? parent.minY : parent.maxY
                    Label {
                        // ◀ points at the bar
                        x: bar.x + bar.width + 2
                        y: -height / 2
                        text: "◀ " + parent.modelData.text + " " + root.fmt(parent.v)
                        color: "#dddddd"
                        font.pixelSize: 11
                    }
                }
            }
        }

        Label {
            Layout.alignment: Qt.AlignHCenter
            text: "— poor " + root.scale.poorOp + " " + root.fmt(root.scale.poorLimit)
                  + (root.stats.poor !== undefined ? ": " + root.stats.poor + " tets" : "")
            color: "white"
            font.pixelSize: 11
        }
    }
}
