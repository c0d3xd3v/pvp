import QtQuick
import QtQuick.Controls
import QtQuick.Controls.Material
import QtQuick.Layouts

import "partitioning"
import Pvp

Item {
    id: meshToolsRoot
    Layout.fillWidth: true
    implicitHeight: toolsColumn.implicitHeight


    ColumnLayout {
        id: toolsColumn
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.top: parent.top

        TabBar {
            id: tabBar
            Layout.fillWidth: true
            background: Item {}   // blend into the translucent sidebar
            TabButton { text: "Input Data"; width: implicitWidth; leftPadding: 10; rightPadding: 10 }
            TabButton { text: "Boundaries"; width: implicitWidth; leftPadding: 10; rightPadding: 10 }
            TabButton { text: "Meshing"; width: implicitWidth; leftPadding: 10; rightPadding: 10 }
        }

        StackLayout {
            id: tabStack
            currentIndex: tabBar.currentIndex
            Layout.fillWidth: true
            // only the active tab counts; StackLayout would use the tallest one
            Layout.preferredHeight: children[currentIndex] ? children[currentIndex].implicitHeight : 0
            // Input Data / Boundaries: the input surface (picked on in
            // Boundaries); Meshing: the tet mesh once there is one
            function applyTab() {
                PreProcCtrl.setComponentPickingEnabled(currentIndex === 0)
                PreProcCtrl.setPickingEnabled(currentIndex === 1)
                SceneCtrl.showVolume(currentIndex === 2)
                if (currentIndex !== 2) MeshingCtrl.pointPlacing = false
            }
            onCurrentIndexChanged: applyTab()
            Component.onCompleted: applyTab()

            // Tab 1: overview of the input data (what the mesher gets)
            GridLayout {
                id: inputTab
                columns: 2
                columnSpacing: 12
                rowSpacing: 6
                readonly property var info: PreProcCtrl.inputSummary

                Label {
                    Layout.columnSpan: 2
                    Layout.fillWidth: true
                    visible: !inputTab.info.loaded
                    opacity: 0.7
                    text: "No input data loaded"
                }

                Label { visible: inputTab.info.loaded; text: "File"; opacity: 0.7 }
                Label {
                    visible: inputTab.info.loaded
                    Layout.fillWidth: true
                    horizontalAlignment: Text.AlignRight
                    elide: Text.ElideMiddle
                    text: inputTab.info.name || "–"
                }

                Label { visible: inputTab.info.loaded; text: "Vertices"; opacity: 0.7 }
                Label {
                    visible: inputTab.info.loaded
                    Layout.fillWidth: true
                    horizontalAlignment: Text.AlignRight
                    text: inputTab.info.loaded ? inputTab.info.vertices.toLocaleString(Qt.locale(), "f", 0) : ""
                }

                Label { visible: inputTab.info.loaded; text: "Triangles"; opacity: 0.7 }
                Label {
                    visible: inputTab.info.loaded
                    Layout.fillWidth: true
                    horizontalAlignment: Text.AlignRight
                    text: inputTab.info.loaded ? inputTab.info.triangles.toLocaleString(Qt.locale(), "f", 0) : ""
                }

                Label { visible: inputTab.info.loaded; text: "Solid (closed)"; opacity: 0.7 }
                Label {
                    visible: inputTab.info.loaded
                    Layout.fillWidth: true
                    horizontalAlignment: Text.AlignRight
                    text: inputTab.info.closed ? "Yes" : "No"
                    color: inputTab.info.closed ? Material.color(Material.Green, Material.Shade300)
                                                : Material.color(Material.Orange, Material.Shade300)
                }

                Label {
                    Layout.columnSpan: 2
                    Layout.fillWidth: true
                    visible: inputTab.info.loaded && !inputTab.info.closed
                    wrapMode: Text.WordWrap
                    opacity: 0.7
                    font.pixelSize: 12
                    text: inputTab.info.openEdges + " open edges, "
                          + inputTab.info.nonManifoldEdges + " non-manifold edges"
                }

                // Connected components; only the checked ones get meshed
                RowLayout {
                    Layout.columnSpan: 2
                    Layout.fillWidth: true
                    Layout.topMargin: 8
                    visible: inputTab.info.loaded
                    Label {
                        Layout.fillWidth: true
                        text: "Components (" + PreProcCtrl.componentModel.count + ")"
                        opacity: 0.7
                    }
                    Button {
                        text: "All"; flat: true
                        leftPadding: 6; rightPadding: 6
                        onClicked: PreProcCtrl.setAllComponentsMeshed(true)
                    }
                    Button {
                        text: "None"; flat: true
                        leftPadding: 6; rightPadding: 6
                        onClicked: PreProcCtrl.setAllComponentsMeshed(false)
                    }
                }

                Repeater {
                    model: PreProcCtrl.componentModel
                    delegate: RowLayout {
                        id: componentRow
                        required property int part
                        required property int triangles
                        required property bool closed
                        required property int openEdges
                        required property bool meshed
                        Layout.columnSpan: 2
                        Layout.fillWidth: true
                        spacing: 4
                        HoverHandler {
                            onHoveredChanged: PreProcCtrl.previewComponent(hovered ? componentRow.part : -1)
                        }
                        CheckBox {
                            checked: componentRow.meshed
                            padding: 0
                            onToggled: PreProcCtrl.setComponentMeshed(componentRow.part, checked)
                        }
                        Label {
                            Layout.fillWidth: true
                            elide: Text.ElideRight
                            text: "Part " + (componentRow.part + 1)
                        }
                        Label {
                            opacity: 0.7
                            text: componentRow.triangles.toLocaleString(Qt.locale(), "f", 0) + " tris"
                        }
                        Label {
                            Layout.preferredWidth: 18
                            horizontalAlignment: Text.AlignRight
                            text: componentRow.closed ? "●" : "○"
                            color: componentRow.closed ? Material.color(Material.Green, Material.Shade300)
                                                       : Material.color(Material.Orange, Material.Shade300)
                            ToolTip.text: componentRow.closed ? "closed"
                                                              : componentRow.openEdges + " open edges"
                            ToolTip.visible: closedHover.hovered
                            HoverHandler { id: closedHover }
                        }
                    }
                }
            }

            // Tab 2: Surface partitioning (BCs)
            ColumnLayout {
                PartitionList {
                    Layout.fillWidth: true
                }
            }

            // Tab 3: BG mesh + Mesher
            ColumnLayout {
                id: meshingTab
                spacing: 8

                // Defaults refresh when another surface is loaded (absolute
                // units depend on its size)
                readonly property var schema: MeshingCtrl.schema
                property var paramValues: ({})
                // How several checked parts are meshed (services/multibody.py)
                readonly property var meshModes: ["conforming", "per_body"]
                readonly property bool meshing: MeshingCtrl.running
                property string stageLabel: ""
                property real stageFraction: NaN
                property double startedAt: 0
                property int elapsedSec: 0

                function resetParams() {
                    var pv = {};
                    for (var i = 0; i < schema.length; i++) pv[schema[i].name] = schema[i].default;
                    paramValues = pv;
                }
                onSchemaChanged: resetParams()
                Component.onCompleted: resetParams()

                function formatElapsed(sec) {
                    var m = Math.floor(sec / 60);
                    var s = sec % 60;
                    return (m < 10 ? "0" : "") + m + ":" + (s < 10 ? "0" : "") + s;
                }

                Connections {
                    target: MeshingCtrl
                    function onMeshingStarted() {
                        meshingTab.stageLabel = "Starting…"
                        meshingTab.stageFraction = NaN
                        meshingTab.startedAt = Date.now()
                        meshingTab.elapsedSec = 0
                    }
                    function onMeshingFinished(success) {
                        meshingTab.stageLabel = success ? "Done" : "Cancelled / failed"
                        meshingTab.stageFraction = success ? 1.0 : NaN
                    }
                    function onProgressChanged(stage, fraction, maxEnergy, vNum, tNum) {
                        meshingTab.stageLabel = stage
                        meshingTab.stageFraction = fraction
                    }
                }

                Timer {
                    interval: 500; repeat: true; running: meshingTab.meshing
                    onTriggered: meshingTab.elapsedSec =
                        Math.floor((Date.now() - meshingTab.startedAt) / 1000)
                }

                // Mesher picker hidden while fTetWild is the only backend;
                // reinstate once a second mesher ships.

                Repeater {
                    model: meshingTab.schema
                    delegate: RowLayout {
                        required property var modelData
                        Layout.fillWidth: true
                        Label {
                            text: modelData.label
                            Layout.preferredWidth: 130
                            elide: Text.ElideRight
                            ToolTip.text: modelData.tooltip || ""
                            ToolTip.visible: modelData.tooltip && ma.hovered
                            HoverHandler { id: ma }
                        }
                        NumberSpin {
                            Layout.fillWidth: true
                            value: modelData.default
                            from: modelData.min
                            to: modelData.max
                            stepSize: modelData.step
                            relativeSteps: modelData.relative
                            onValueModified: (v) => meshingTab.paramValues[modelData.name] = v
                        }
                    }
                }

                RowLayout {
                    Layout.fillWidth: true
                    visible: PreProcCtrl.meshedComponentCount > 1
                    Label {
                        text: "Parts"
                        Layout.preferredWidth: 130
                        ToolTip.text: "Conforming: one mesh, shared nodes on contact faces, "
                                      + "one element set per part.\nSeparate: each part meshed "
                                      + "on its own, duplicate nodes on contact faces "
                                      + "(couple them in the solver, e.g. *TIE)."
                        ToolTip.visible: modeHover.hovered
                        HoverHandler { id: modeHover }
                    }
                    ComboBox {
                        Layout.fillWidth: true
                        enabled: !meshingTab.meshing
                        model: ["Conforming", "Separate"]
                        currentIndex: Math.max(0, meshingTab.meshModes.indexOf(MeshingCtrl.meshMode))
                        onActivated: (i) => MeshingCtrl.meshMode = meshingTab.meshModes[i]
                    }
                }

                // Local sizes: points on the surface with their own edge length
                // (services/sizing.py)
                RowLayout {
                    Layout.fillWidth: true
                    Label {
                        text: "Local sizes"
                        font.bold: true
                        Layout.fillWidth: true
                    }
                    Button {
                        text: MeshingCtrl.pointPlacing ? "Done" : "Add points"
                        checkable: true
                        checked: MeshingCtrl.pointPlacing
                        enabled: !meshingTab.meshing && PreProcCtrl.meshedComponentCount > 0
                        onToggled: MeshingCtrl.pointPlacing = checked
                        ToolTip.text: "Click on the surface to place a point with its own "
                                      + "edge length; the size grows to the global edge length "
                                      + "away from it."
                        ToolTip.visible: hovered
                    }
                    Button {
                        text: "Clear"
                        flat: true
                        visible: MeshingCtrl.sizingPoints.count > 0
                        enabled: !meshingTab.meshing
                        onClicked: MeshingCtrl.clearSizingPoints()
                    }
                }
                Label {
                    Layout.fillWidth: true
                    visible: MeshingCtrl.pointPlacing
                    wrapMode: Text.WordWrap
                    opacity: 0.7
                    text: "Click on the surface to add points."
                }
                Repeater {
                    model: MeshingCtrl.sizingPoints
                    delegate: RowLayout {
                        id: pointRow
                        required property int index
                        required property real size
                        Layout.fillWidth: true
                        Label {
                            text: "Point " + (pointRow.index + 1) + " (mm)"
                            Layout.preferredWidth: 130
                        }
                        NumberSpin {
                            Layout.fillWidth: true
                            value: pointRow.size
                            from: 1e-6
                            stepSize: 0.1
                            relativeSteps: true
                            enabled: !meshingTab.meshing
                            onValueModified: (v) => MeshingCtrl.setSizingPointSize(pointRow.index, v)
                        }
                        ToolButton {
                            text: "✕"
                            enabled: !meshingTab.meshing
                            onClicked: MeshingCtrl.removeSizingPoint(pointRow.index)
                        }
                    }
                }
                RowLayout {
                    Layout.fillWidth: true
                    visible: MeshingCtrl.sizingPoints.count > 0
                    Label {
                        text: "Growth rate"
                        Layout.preferredWidth: 130
                        ToolTip.text: "How fast the edge length grows away from a point: "
                                      + "h = h_point + (rate − 1) · distance. Smaller = "
                                      + "wider fine region, more tets."
                        ToolTip.visible: growthHover.hovered
                        HoverHandler { id: growthHover }
                    }
                    NumberSpin {
                        Layout.fillWidth: true
                        value: MeshingCtrl.sizingGrowth
                        from: 1.05
                        to: 3
                        stepSize: 0.05
                        enabled: !meshingTab.meshing
                        onValueModified: (v) => MeshingCtrl.sizingGrowth = v
                    }
                }

                // Status row — appears whenever we have something to show
                RowLayout {
                    Layout.fillWidth: true
                    visible: meshingTab.meshing || meshingTab.stageLabel !== ""
                    spacing: 6
                    BusyIndicator {
                        running: meshingTab.meshing
                        visible: meshingTab.meshing
                        Layout.preferredWidth: 18
                        Layout.preferredHeight: 18
                    }
                    Label {
                        Layout.fillWidth: true
                        elide: Text.ElideRight
                        text: meshingTab.stageLabel
                    }
                    Label {
                        visible: meshingTab.meshing
                        opacity: 0.7
                        text: "⧗ " + meshingTab.formatElapsed(meshingTab.elapsedSec)
                    }
                }
                ProgressBar {
                    Layout.fillWidth: true
                    visible: meshingTab.meshing || meshingTab.stageFraction === 1.0
                    from: 0; to: 1
                    indeterminate: isNaN(meshingTab.stageFraction)
                    value: isNaN(meshingTab.stageFraction) ? 0 : meshingTab.stageFraction
                }

                Button {
                    text: meshingTab.meshing ? "Cancel" : "Run"
                    Layout.fillWidth: true
                    enabled: meshingTab.meshing
                             || (PreProcCtrl.meshedComponentCount > 0 && MeshingCtrl.mesher !== "")
                    Material.background: meshingTab.meshing
                                         ? Material.color(Material.Red, Material.Shade700)
                                         : undefined
                    onClicked: {
                        if (meshingTab.meshing) MeshingCtrl.cancelMesher()
                        else MeshingCtrl.runMesher(meshingTab.paramValues)
                    }
                }

                // Element quality of the current tet mesh (QualityCtrl)
                ColumnLayout {
                    id: qualitySection
                    Layout.fillWidth: true
                    Layout.topMargin: 8
                    spacing: 6
                    visible: QualityCtrl.available || QualityCtrl.computing
                    readonly property var s: QualityCtrl.summary

                    function fmt(x) {
                        if (x === undefined) return "–"
                        return Math.abs(x) >= 10 ? Number(x).toFixed(1) : Number(x).toFixed(3)
                    }

                    RowLayout {
                        Layout.fillWidth: true
                        Label { text: "Mesh quality"; font.bold: true; Layout.fillWidth: true }
                        BusyIndicator {
                            running: QualityCtrl.computing
                            visible: QualityCtrl.computing
                            Layout.preferredWidth: 18
                            Layout.preferredHeight: 18
                        }
                    }
                    ComboBox {
                        Layout.fillWidth: true
                        model: QualityCtrl.measures
                        textRole: "label"
                        currentIndex: {
                            for (var i = 0; i < QualityCtrl.measures.length; i++)
                                if (QualityCtrl.measures[i].name === QualityCtrl.measure) return i
                            return 0
                        }
                        onActivated: (i) => QualityCtrl.measure = QualityCtrl.measures[i].name
                    }

                    // Histogram over the measure's fixed range; red bins are
                    // beyond the "poor" limit
                    Item {
                        id: histo
                        Layout.fillWidth: true
                        Layout.preferredHeight: 64
                        visible: QualityCtrl.available
                        readonly property var bins: QualityCtrl.histogram
                        Row {
                            anchors.fill: parent
                            spacing: 1
                            Repeater {
                                model: histo.bins
                                delegate: Item {
                                    required property var modelData
                                    width: (histo.width - (histo.bins.length - 1)) / Math.max(histo.bins.length, 1)
                                    height: histo.height
                                    Rectangle {
                                        anchors.bottom: parent.bottom
                                        width: parent.width
                                        // a non-empty bin stays visible however small
                                        height: modelData.count > 0
                                                ? Math.max(2, modelData.fraction * parent.height) : 0
                                        color: modelData.poor ? Material.color(Material.Red)
                                                              : Material.accent
                                    }
                                    HoverHandler { id: binHover }
                                    ToolTip.visible: binHover.hovered
                                    ToolTip.text: modelData.lo.toFixed(2) + " … " + modelData.hi.toFixed(2)
                                                  + ": " + modelData.count + " tets"
                                }
                            }
                        }
                    }
                    RowLayout {
                        Layout.fillWidth: true
                        visible: QualityCtrl.available
                        Label {
                            text: histo.bins.length ? histo.bins[0].lo.toFixed(0) : ""
                            opacity: 0.7; font.pixelSize: 11
                        }
                        Item { Layout.fillWidth: true }
                        Label {
                            text: histo.bins.length ? histo.bins[histo.bins.length - 1].hi.toFixed(0) : ""
                            opacity: 0.7; font.pixelSize: 11
                        }
                    }

                    GridLayout {
                        Layout.fillWidth: true
                        visible: QualityCtrl.available
                        columns: 2
                        columnSpacing: 12
                        rowSpacing: 2
                        Label { text: "Worst"; opacity: 0.7 }
                        Label { text: qualitySection.fmt(qualitySection.s.worst) }
                        Label { text: "1 % worst"; opacity: 0.7 }
                        Label { text: qualitySection.fmt(qualitySection.s.p01) }
                        Label { text: "Median"; opacity: 0.7 }
                        Label { text: qualitySection.fmt(qualitySection.s.median) }
                        Label { text: "Poor (" + (qualitySection.s.poorLimit || "") + ")"; opacity: 0.7 }
                        Label {
                            text: (qualitySection.s.poor !== undefined ? qualitySection.s.poor : "–")
                                  + " of " + (qualitySection.s.tets || 0)
                            color: qualitySection.s.poor > 0 ? Material.color(Material.Red) : Material.foreground
                        }
                        Label { text: "Inverted"; opacity: 0.7; visible: qualitySection.s.inverted > 0 }
                        Label {
                            text: qualitySection.s.inverted || 0
                            visible: qualitySection.s.inverted > 0
                            color: Material.color(Material.Red)
                        }
                    }

                    RowLayout {
                        Layout.fillWidth: true
                        visible: QualityCtrl.available
                        CheckBox {
                            text: "Color by quality"
                            checked: QualityCtrl.colorByQuality
                            onToggled: QualityCtrl.colorByQuality = checked
                        }
                        Item { Layout.fillWidth: true }
                        Button {
                            id: worstButton
                            text: "Show worst"
                            checkable: true
                            onToggled: checked ? QualityCtrl.showWorst() : QualityCtrl.clearWorst()
                            ToolTip.text: "Draws the 10 worst tets in red and zooms to the worst. "
                                          + "With the clip plane on, the cut moves to it."
                            ToolTip.visible: hovered
                            Connections {
                                target: QualityCtrl
                                // a new mesh or another measure: highlight is stale
                                function onSummaryChanged() {
                                    if (worstButton.checked) {
                                        if (QualityCtrl.available) QualityCtrl.showWorst()
                                        else worstButton.checked = false
                                    }
                                }
                            }
                        }
                    }
                }
            }

        }
    }
}
