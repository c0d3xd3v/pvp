import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Dialogs
import Pvp

Item {
    id: root

    readonly property var summary: PreProcCtrl.exportSummary

    function open() {
        exportDialog.open()
    }

    Dialog {
        id: exportDialog
        title: "Export"
        modal: true
        anchors.centerIn: Overlay.overlay
        width: Math.min(400, Overlay.overlay ? Overlay.overlay.width - 40 : 400)

        readonly property var formats: PreProcCtrl.exportFormats
        property int formatIndex: 0
        readonly property var currentFormat: formats[formatIndex]

        footer: DialogButtonBox {
            Button {
                text: "Export"
                highlighted: true
                DialogButtonBox.buttonRole: DialogButtonBox.AcceptRole
            }
            Button {
                text: "Cancel"
                flat: true
                DialogButtonBox.buttonRole: DialogButtonBox.RejectRole
            }
        }

        ColumnLayout {
            anchors.left: parent.left
            anchors.right: parent.right
            spacing: 8

            Label { text: "Format" }
            ComboBox {
                id: formatBox
                Layout.fillWidth: true
                model: exportDialog.formats
                textRole: "label"
                currentIndex: exportDialog.formatIndex
                onCurrentIndexChanged: exportDialog.formatIndex = currentIndex
            }

            CheckBox {
                id: quadraticBox
                text: "Quadratic elements (Tet10)"
                enabled: exportDialog.currentFormat ? exportDialog.currentFormat.quadratic : false
                checked: false
                ToolTip.text: enabled
                              ? "Emit second-order tetrahedra with straight midside nodes."
                              : "Not supported by the selected format."
                ToolTip.visible: hovered
            }

            Label {
                Layout.fillWidth: true
                wrapMode: Text.WordWrap
                opacity: 0.7
                text: root.summary.tets + " tetrahedra, "
                      + root.summary.boundaries + " boundary condition(s)"
                      + (root.summary.unassigned > 0
                         ? "; " + root.summary.unassigned + " unassigned faces are exported as 'default'."
                         : ".")
            }
        }

        onAccepted: saveDialog.open()
    }

    FileDialog {
        id: saveDialog
        title: "Export"
        fileMode: FileDialog.SaveFile
        nameFilters: {
            if (!exportDialog.currentFormat) return ["All files (*)"]
            var ext = exportDialog.currentFormat.ext.replace(".", "")
            return [exportDialog.currentFormat.label + " (*" + exportDialog.currentFormat.ext + ")"]
        }
        defaultSuffix: exportDialog.currentFormat
                       ? exportDialog.currentFormat.ext.replace(".", "")
                       : ""
        // runs in the background; errors are shown by main.qml (Jobs.failed)
        onAccepted: PreProcCtrl.exportVolume(saveDialog.selectedFile.toString(),
                                             exportDialog.currentFormat.key,
                                             quadraticBox.enabled && quadraticBox.checked)
    }
}
