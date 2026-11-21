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
                PreProcCtrl.setPickingEnabled(currentIndex === 1)
                SceneCtrl.showVolume(currentIndex === 2)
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

                // Number.toString() flips to scientific notation around 1e-7,
                // which the StandardNotation validator rejects. Use decimal
                // text with roughly 4 significant digits, trailing zeros
                // trimmed.
                function formatParam(x) {
                    if (x === 0 || !isFinite(x)) return "0";
                    var abs = Math.abs(x);
                    var mag = Math.floor(Math.log10(abs));
                    var decimals = Math.max(0, Math.min(9, 3 - mag));
                    var s = x.toFixed(decimals);
                    if (s.indexOf('.') >= 0)
                        s = s.replace(/0+$/, "").replace(/\.$/, "");
                    return s;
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

                // "Create BG Mesh" button hidden: the current BG mesh is a
                // visual AABB placeholder and is not yet wired as a sizing
                // field into fTetWild. Reinstate once that pipeline lands.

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
                        TextField {
                            Layout.fillWidth: true
                            text: meshingTab.formatParam(modelData.default)
                            horizontalAlignment: TextInput.AlignRight
                            selectByMouse: true
                            // Force C locale so '.' is accepted as the decimal
                            // separator everywhere. parseFloat below is C-only,
                            // so a comma from a German locale would validate
                            // but then parse as truncation (1,5 → 1).
                            inputMethodHints: Qt.ImhFormattedNumbersOnly
                            validator: DoubleValidator {
                                bottom: modelData.min
                                top:    modelData.max
                                decimals: 9
                                notation: DoubleValidator.StandardNotation
                                locale: "C"
                            }
                            onTextChanged: {
                                var v = parseFloat(text);
                                if (!isNaN(v)) meshingTab.paramValues[modelData.name] = v;
                            }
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
            }

        }
    }
}
