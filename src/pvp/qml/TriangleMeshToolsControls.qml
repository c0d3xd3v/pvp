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
                objectName: "meshingTab"
                spacing: 8

                // Defaults refresh when another surface is loaded (absolute
                // units depend on its size)
                readonly property var schema: MeshingCtrl.schema
                // Coarse / Medium / Fine, scaled to the model (MeshingCtrl.presets)
                readonly property var presets: MeshingCtrl.presets
                // Always reassigned as a whole (setParam), so bindings follow
                property var paramValues: ({})
                // Preset the values match (-1: user defined) and whether the
                // parameter fields are shown
                readonly property int presetIndex: matchPreset(paramValues, presets)
                property bool showParams: false
                // label column of all rows, so the fields line up across cards
                readonly property int labelWidth: 110
                // How several checked parts are meshed (services/multibody.py)
                readonly property var meshModes: ["conforming", "per_body"]
                readonly property bool meshing: MeshingCtrl.running
                property string stageLabel: ""
                property real stageFraction: NaN
                property double startedAt: 0
                property int elapsedSec: 0

                // Defaults: the last run's parameters, else the mesher's
                function resetParams() {
                    var pv = {};
                    for (var i = 0; i < schema.length; i++) pv[schema[i].name] = schema[i].default;
                    paramValues = pv;
                    // MeshingCtrl.presets directly: our `presets` may not have
                    // followed the same schemaChanged yet
                    showParams = MeshingCtrl.presets.length === 0
                                 || matchPreset(pv, MeshingCtrl.presets) < 0
                }
                onSchemaChanged: resetParams()
                Component.onCompleted: resetParams()

                function setParam(name, v) {
                    var pv = Object.assign({}, paramValues);
                    pv[name] = v;
                    paramValues = pv;
                }

                function applyPreset(i) {
                    paramValues = Object.assign({}, paramValues, presets[i].values);
                }

                // The fields show 4 significant digits, and leaving a field
                // commits what it shows: compare with that tolerance
                function matchPreset(pv, list) {
                    for (var i = 0; i < list.length; i++) {
                        var vals = list[i].values, same = true;
                        for (var k in vals) {
                            var a = pv[k], b = vals[k];
                            if (a === undefined
                                    || Math.abs(a - b) > 1e-3 * Math.max(Math.abs(a), Math.abs(b), 1e-12)) {
                                same = false;
                                break;
                            }
                        }
                        if (same) return i;
                    }
                    return -1;
                }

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
                        // why the optimization stopped: the stop energy, the
                        // iteration limit, or no further improvement
                        meshingTab.stageLabel = !success ? "Cancelled / failed"
                            : MeshingCtrl.runSummary !== "" ? "Done: " + MeshingCtrl.runSummary
                            : "Done"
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

                // --- What gets meshed and how fine -------------------------
                Section {
                    title: "Mesh settings"
                    collapsible: false
                    summary: {
                        var e = meshingTab.paramValues["ideal_edge_length"];
                        return e === undefined ? "" : "edge " + qualitySection.fmt(e) + " mm";
                    }

                    // Which mesher: shown when there is a choice (Netgen on the
                    // CAD geometry for STEP/IGES input, fTetWild always)
                    RowLayout {
                        Layout.fillWidth: true
                        visible: MeshingCtrl.meshers.length > 1
                        Label {
                            text: "Mesher"
                            Layout.preferredWidth: meshingTab.labelWidth
                        }
                        ComboBox {
                            id: mesherBox
                            objectName: "mesherBox"
                            Layout.fillWidth: true
                            enabled: !meshingTab.meshing
                            model: MeshingCtrl.meshers
                            currentIndex: MeshingCtrl.meshers.indexOf(MeshingCtrl.mesher)
                            onActivated: (i) => {
                                MeshingCtrl.mesher = MeshingCtrl.meshers[i]
                                currentIndex = Qt.binding(
                                    () => MeshingCtrl.meshers.indexOf(MeshingCtrl.mesher))
                            }
                            ToolTip.text: MeshingCtrl.mesher === "Netgen (CAD)"
                                ? "Meshes the CAD geometry itself: exact edges, element size "
                                  + "follows the curvature. Needs clean solids."
                                : "Rebuilds the mesh from the triangles within a tolerance: "
                                  + "robust for broken or triangulated input."
                            ToolTip.visible: hovered
                            ToolTip.delay: 600
                        }
                    }

                    // Preset: fills the fields; editing a field makes it "User defined"
                    RowLayout {
                        Layout.fillWidth: true
                        visible: meshingTab.presets.length > 0
                        Label {
                            text: "Preset"
                            Layout.preferredWidth: meshingTab.labelWidth
                        }
                        ComboBox {
                            id: presetBox
                            objectName: "presetBox"
                            Layout.fillWidth: true
                            enabled: !meshingTab.meshing
                            model: meshingTab.presets.map(p => p.label).concat(["User defined"])
                            currentIndex: meshingTab.presetIndex < 0 ? meshingTab.presets.length
                                                                     : meshingTab.presetIndex
                            onActivated: (i) => {
                                if (i < meshingTab.presets.length)
                                    meshingTab.applyPreset(i)
                                else
                                    meshingTab.showParams = true
                                // activating replaced the binding with a fixed index
                                currentIndex = Qt.binding(() => meshingTab.presetIndex < 0
                                    ? meshingTab.presets.length : meshingTab.presetIndex)
                            }
                        }
                    }

                    // The individual parameters, folded away behind the preset
                    ItemDelegate {
                        Layout.fillWidth: true
                        visible: meshingTab.presets.length > 0
                        leftPadding: 0
                        topPadding: 4
                        bottomPadding: 4
                        text: (meshingTab.showParams ? "▾  " : "▸  ") + "Parameters"
                        font.pixelSize: 13
                        onClicked: meshingTab.showParams = !meshingTab.showParams
                    }

                    Repeater {
                        model: meshingTab.schema
                        delegate: RowLayout {
                            id: paramRow
                            required property var modelData
                            Layout.fillWidth: true
                            visible: meshingTab.showParams
                            // a preset (or reset) replaced the values: show them;
                            // NumberSpin sets `value` itself on edits, which
                            // would break a plain binding
                            Connections {
                                target: meshingTab
                                function onParamValuesChanged() {
                                    var v = meshingTab.paramValues[paramRow.modelData.name];
                                    if (v !== undefined) paramSpin.value = v;
                                }
                            }
                            Label {
                                text: modelData.label
                                Layout.preferredWidth: meshingTab.labelWidth
                                elide: Text.ElideRight
                                opacity: 0.85
                                ToolTip.text: modelData.tooltip || ""
                                ToolTip.visible: modelData.tooltip && ma.hovered
                                HoverHandler { id: ma }
                            }
                            NumberSpin {
                                id: paramSpin
                                objectName: "param_" + modelData.name
                                Layout.fillWidth: true
                                value: meshingTab.paramValues[modelData.name] ?? modelData.default
                                from: modelData.min
                                to: modelData.max
                                stepSize: modelData.step
                                relativeSteps: modelData.relative
                                enabled: !meshingTab.meshing
                                onValueModified: (v) => meshingTab.setParam(modelData.name, v)
                            }
                        }
                    }

                    RowLayout {
                        Layout.fillWidth: true
                        visible: PreProcCtrl.meshedComponentCount > 1
                        Label {
                            text: "Parts"
                            Layout.preferredWidth: meshingTab.labelWidth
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
                }

                // --- Local sizes: points on the surface with their own edge
                // length (services/sizing.py) ------------------------------
                Section {
                    id: sizingSection
                    objectName: "sizingSection"
                    title: "Local sizes"
                    readonly property int count: MeshingCtrl.sizingPoints.count
                    summary: count === 0 ? "none"
                             : count + (count === 1 ? " point" : " points")
                               + (MeshingCtrl.sizingPointsUniform
                                  ? " · " + Number(MeshingCtrl.sizingPointsSize.toPrecision(3)) + " mm" : "")
                    // per point sizes unfolded (else one size for all)
                    property bool perPoint: false
                    // folded while unused; opens when points appear
                    expanded: count > 0 || MeshingCtrl.pointPlacing

                    Label {
                        Layout.fillWidth: true
                        visible: sizingSection.count === 0 && !MeshingCtrl.pointPlacing
                        wrapMode: Text.WordWrap
                        opacity: 0.7
                        font.pixelSize: 12
                        text: "A finer mesh around points on the surface; the edge length "
                              + "grows back to the global one away from them."
                    }
                    RowLayout {
                        Layout.fillWidth: true
                        Button {
                            text: MeshingCtrl.pointPlacing ? "Done" : "Add points"
                            checkable: true
                            checked: MeshingCtrl.pointPlacing
                            enabled: !meshingTab.meshing && PreProcCtrl.meshedComponentCount > 0
                            onToggled: MeshingCtrl.pointPlacing = checked
                            ToolTip.text: "Click on the surface to place a point with its own "
                                          + "edge length."
                            ToolTip.visible: hovered
                        }
                        Item { Layout.fillWidth: true }
                        Button {
                            text: "Clear"
                            flat: true
                            visible: sizingSection.count > 0
                            enabled: !meshingTab.meshing
                            onClicked: MeshingCtrl.clearSizingPoints()
                        }
                    }
                    Label {
                        Layout.fillWidth: true
                        visible: MeshingCtrl.pointPlacing
                        wrapMode: Text.WordWrap
                        opacity: 0.7
                        font.pixelSize: 12
                        text: "Click on the surface to add points."
                    }
                    // One size for all points; unfold to set them one by one
                    RowLayout {
                        Layout.fillWidth: true
                        visible: sizingSection.count > 0
                        Label {
                            text: (sizingSection.count === 1 ? "Size" : "All points") + " (mm)"
                            Layout.preferredWidth: meshingTab.labelWidth
                            opacity: 0.85
                            ToolTip.text: MeshingCtrl.sizingPointsUniform
                                          ? "Edge length at the points."
                                          : "The points have different sizes (shown: the "
                                            + "smallest). A change sets all of them."
                            ToolTip.visible: allHover.hovered
                            HoverHandler { id: allHover }
                        }
                        NumberSpin {
                            objectName: "allPointsSize"
                            Layout.fillWidth: true
                            value: MeshingCtrl.sizingPointsSize
                            from: 1e-6
                            stepSize: 0.1
                            relativeSteps: true
                            enabled: !meshingTab.meshing
                            opacity: MeshingCtrl.sizingPointsUniform ? 1 : 0.6
                            onValueModified: (v) => MeshingCtrl.setAllSizingPointSizes(v)
                        }
                    }
                    Label {
                        objectName: "perPointToggle"
                        visible: sizingSection.count > 1
                        text: (sizingSection.perPoint ? "▾ " : "▸ ") + "Each point"
                              + (MeshingCtrl.sizingPointsUniform ? "" : " (sizes differ)")
                        opacity: 0.7
                        font.pixelSize: 12
                        TapHandler { onTapped: sizingSection.perPoint = !sizingSection.perPoint }
                        HoverHandler { cursorShape: Qt.PointingHandCursor }
                    }
                    Repeater {
                        model: sizingSection.perPoint && sizingSection.count > 1
                               ? MeshingCtrl.sizingPoints : null
                        delegate: RowLayout {
                            id: pointRow
                            required property int index
                            required property real size
                            Layout.fillWidth: true
                            Label {
                                text: "Point " + (pointRow.index + 1) + " (mm)"
                                Layout.preferredWidth: meshingTab.labelWidth
                                opacity: 0.85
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
                    // Netgen spreads the local sizes with its grading instead
                    RowLayout {
                        Layout.fillWidth: true
                        visible: sizingSection.count > 0 && MeshingCtrl.usesSizingGrowth
                        Label {
                            text: "Growth rate"
                            Layout.preferredWidth: meshingTab.labelWidth
                            opacity: 0.85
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
                }

                // --- Run, with progress and how it ended --------------------
                ColumnLayout {
                    Layout.fillWidth: true
                    Layout.topMargin: 4
                    spacing: 4

                    Button {
                        text: meshingTab.meshing ? "Cancel" : "Run"
                        Layout.fillWidth: true
                        enabled: meshingTab.meshing
                                 || (PreProcCtrl.meshedComponentCount > 0 && MeshingCtrl.mesher !== "")
                        // the main action: accent colored, with dark text (Material's
                        // `highlighted` forces white text, hard to read on the
                        // light accent); red while it cancels
                        Material.background: meshingTab.meshing
                                             ? Material.color(Material.Red, Material.Shade700)
                                             : Material.accent
                        Material.foreground: meshingTab.meshing ? "white" : "#1e1e1e"
                        onClicked: {
                            if (meshingTab.meshing) MeshingCtrl.cancelMesher()
                            else MeshingCtrl.runMesher(meshingTab.paramValues)
                        }
                    }
                    ProgressBar {
                        Layout.fillWidth: true
                        visible: meshingTab.meshing
                        from: 0; to: 1
                        indeterminate: isNaN(meshingTab.stageFraction)
                        value: isNaN(meshingTab.stageFraction) ? 0 : meshingTab.stageFraction
                    }
                    // Status: the stage while meshing, the outcome after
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
                            // one line while it changes, the whole summary after
                            elide: meshingTab.meshing ? Text.ElideRight : Text.ElideNone
                            wrapMode: meshingTab.meshing ? Text.NoWrap : Text.WordWrap
                            opacity: meshingTab.meshing ? 1.0 : 0.75
                            font.pixelSize: 12
                            text: meshingTab.stageLabel
                        }
                        Label {
                            visible: meshingTab.meshing
                            opacity: 0.7
                            font.pixelSize: 12
                            text: "⧗ " + meshingTab.formatElapsed(meshingTab.elapsedSec)
                        }
                    }
                }

                // --- Element quality of the current tet mesh (QualityCtrl) --
                Section {
                    id: qualitySection
                    title: "Mesh quality"
                    Layout.topMargin: 4
                    visible: QualityCtrl.available || QualityCtrl.computing
                    readonly property var s: QualityCtrl.summary
                    summary: !QualityCtrl.available ? ""
                             : "worst " + fmt(s.worst)
                               + (s.poor > 0 ? " · " + s.poor + " poor" : "")
                               + (s.inverted > 0 ? " · " + s.inverted + " inverted" : "")
                    headerItems: BusyIndicator {
                        running: QualityCtrl.computing
                        visible: QualityCtrl.computing
                        Layout.preferredWidth: 18
                        Layout.preferredHeight: 18
                    }

                    // bin edges and axis values: at most 2 decimals, no trailing zeros
                    function num(x) { return String(parseFloat(Number(x).toFixed(2))) }

                    function fmt(x) {
                        if (x === undefined) return "–"
                        return Math.abs(x) >= 10 ? Number(x).toFixed(1) : Number(x).toFixed(3)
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
                                    id: bin
                                    required property var modelData
                                    required property int index
                                    readonly property bool anySelected: QualityCtrl.selectedFrom >= 0
                                    readonly property bool selected: anySelected
                                        && index >= QualityCtrl.selectedFrom && index <= QualityCtrl.selectedTo
                                    width: (histo.width - (histo.bins.length - 1)) / Math.max(histo.bins.length, 1)
                                    height: histo.height
                                    // the selected bins' column, so a tiny bar still reads as selected
                                    Rectangle {
                                        anchors.fill: parent
                                        visible: bin.selected
                                        color: Qt.rgba(1, 1, 1, 0.12)
                                    }
                                    Rectangle {
                                        anchors.bottom: parent.bottom
                                        width: parent.width
                                        // a non-empty bin stays visible however small
                                        height: modelData.count > 0
                                                ? Math.max(2, modelData.fraction * parent.height) : 0
                                        color: modelData.poor ? Material.color(Material.Red)
                                                              : Material.accent
                                        opacity: bin.anySelected && !bin.selected ? 0.35 : 1
                                    }
                                    HoverHandler { id: binHover; cursorShape: Qt.PointingHandCursor }
                                    // click: show this bin's tets (again: clear), Shift: extend to a range.
                                    // A MouseArea, not a TapHandler: its eventPoint carries no modifiers.
                                    MouseArea {
                                        anchors.fill: parent
                                        onClicked: (mouse) => QualityCtrl.clickBin(
                                            bin.index, (mouse.modifiers & Qt.ShiftModifier) !== 0)
                                    }
                                    ToolTip.visible: binHover.hovered
                                    ToolTip.text: modelData.lo.toFixed(2) + " … " + modelData.hi.toFixed(2)
                                                  + ": " + modelData.count + " tets"
                                                  + "\nClick: show these tets · Shift+click: range"
                                }
                            }
                        }
                    }
                    // axis: the range ends and three values in between
                    Item {
                        id: histoAxis
                        Layout.fillWidth: true
                        Layout.topMargin: -4
                        implicitHeight: 14
                        visible: QualityCtrl.available
                        readonly property real lo: QualityCtrl.colorScale.lo
                        readonly property real hi: QualityCtrl.colorScale.hi
                        Repeater {
                            model: 5
                            delegate: Label {
                                required property int index
                                readonly property real t: index / 4
                                text: qualitySection.num(histoAxis.lo + (histoAxis.hi - histoAxis.lo) * t)
                                opacity: 0.6; font.pixelSize: 11
                                // centered under its value; the end labels stay inside
                                x: Math.min(Math.max(t * histoAxis.width - width / 2, 0),
                                            histoAxis.width - width)
                            }
                        }
                    }

                    GridLayout {
                        Layout.fillWidth: true
                        visible: QualityCtrl.available
                        columns: 2
                        columnSpacing: 12
                        rowSpacing: 2
                        Label { text: "Worst"; opacity: 0.7; Layout.preferredWidth: meshingTab.labelWidth }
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
                    }

                    // Tets of the bins selected in the histogram (drawn in red)
                    RowLayout {
                        Layout.fillWidth: true
                        visible: QualityCtrl.available
                        Label {
                            Layout.fillWidth: true
                            wrapMode: Text.WordWrap
                            opacity: QualityCtrl.selectedFrom < 0 ? 0.7 : 1
                            text: {
                                var b = histo.bins, f = QualityCtrl.selectedFrom, t = QualityCtrl.selectedTo
                                if (f < 0 || t >= b.length)
                                    return "Click a bar to show its tets (Shift: range)"
                                var n = QualityCtrl.selectedCount, all = qualitySection.s.tets || 0
                                var pct = all ? 100 * n / all : 0
                                return qualitySection.num(b[f].lo) + " – " + qualitySection.num(b[t].hi)
                                       + ": " + n + " tets ("
                                       + (pct > 0 && pct < 0.1 ? "< 0.1" : pct.toFixed(1)) + " %)"
                            }
                        }
                        Button {
                            text: "Clear"
                            flat: true
                            visible: QualityCtrl.selectedFrom >= 0
                            onClicked: QualityCtrl.clearSelection()
                        }
                    }

                    // Mesh opacity around the highlighted tets; 0 hides it
                    RowLayout {
                        Layout.fillWidth: true
                        visible: QualityCtrl.selectedFrom >= 0
                        Label {
                            text: "Mesh opacity"
                            opacity: 0.7
                            Layout.preferredWidth: meshingTab.labelWidth
                        }
                        Slider {
                            id: highlightOpacitySlider
                            Layout.fillWidth: true
                            from: 0; to: 1; stepSize: 0.05
                            value: QualityCtrl.highlightOpacity
                            onMoved: QualityCtrl.highlightOpacity = value
                        }
                        Label {
                            text: Math.round(highlightOpacitySlider.value * 100) + " %"
                            Layout.preferredWidth: 36
                            horizontalAlignment: Text.AlignRight
                        }
                    }
                }
            }

        }
    }
}
