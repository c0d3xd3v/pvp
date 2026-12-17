import QtQuick
import QtQuick.Window
import QtQuick.Controls
import QtQuick.Layouts
import Pvp

ApplicationWindow {
    id: appWindow
    width: 600
    height: 600
    visible: true
    // Compact Material controls: Material defaults are touch-sized; this makes
    // them more desktop-friendly. All child controls inherit the font.
    font.pixelSize: 12

    VTKItem {
        id: vtkitem
        objectName: "vtkitem"
        anchors.fill: parent

        MouseArea {
            anchors.fill: parent
            acceptedButtons: Qt.AllButtons
            propagateComposedEvents: true

            onClicked: function() {
                settingsPane.close()
            }

            onPressed: function(mouse) {
                settingsPane.close()
                mouse.accepted = true;
                this.parent.onMousePressed(
                    mouse.x, mouse.y, mouse.button,
                    mouse.buttons, mouse.modifiers);
            }

            onReleased: function(mouse) {
                mouse.accepted = true;
                this.parent.onMouseReleased(
                    mouse.x, mouse.y, mouse.button,
                    mouse.buttons, mouse.modifiers);
            }

            // Double-click centers the view on the picked surface point
            onDoubleClicked: function(mouse) {
                mouse.accepted = true;
                this.parent.onMouseDoubleClicked(
                    mouse.x, mouse.y, mouse.button,
                    mouse.buttons, mouse.modifiers);
            }

            onPositionChanged: function(mouse) {
                this.parent.onMouseMove(mouse.x, mouse.y, mouse.button,
                                        mouse.buttons, mouse.modifiers);
            }

            onWheel: function(wheel) {
                this.parent.onMouseWheel(wheel.angleDelta, wheel.buttons,
                                 wheel.inverted, wheel.modifiers,
                                 wheel.pixelDelta, wheel.x, wheel.y);
            }
        }

    }

    // Undo/redo of boundary assignments (text fields keep their own undo while focused)
    Shortcut { sequences: [StandardKey.Undo]; onActivated: PreProcCtrl.undo() }
    Shortcut { sequences: [StandardKey.Redo]; onActivated: PreProcCtrl.redo() }

    // DropArea at top level — reacts to drops anywhere in the window
    DropArea {
        id: globalDropArea
        anchors.fill: parent
        keys: ["text/uri-list"]

        // Visual feedback while dragging over
        Rectangle {
            anchors.fill: parent
            color: "#4400ff00"  // semi-transparent green
            border.color: "green"
            border.width: 3
            opacity: parent.containsDrag ? 0.5 : 0  // only visible while dragging
            Behavior on opacity { NumberAnimation { duration: 100 } }
        }

        // Called when files are dropped
        onDropped: function(drop) {
            console.log("Files dropped:", drop.urls[0]);

            settingsPane.openFile(drop.urls[0])
            drop.acceptProposedAction();
        }

        // Keeps the VTKItem from swallowing the events
        onEntered: function(drag) {
            console.log("Files dragged over the window");
            drag.acceptProposedAction();
        }
    }

    SidePage {
        id: settingsPane
        height: 36
        width: 36
    }

    // Live meshing status; shows itself only while the mesher is running.
    MeshingStatusPanel {
        anchors.top: parent.top
        anchors.right: parent.right
        anchors.margins: 12
    }

    // Clip-plane axis buttons; shows itself while clipping is on.
    ClipPlanePanel {
        anchors.top: parent.top
        anchors.horizontalCenter: parent.horizontalCenter
        anchors.margins: 12
    }

    // Legend of the tet coloring by quality; shows itself while it is on.
    QualityColorBar {
        anchors.right: parent.right
        anchors.verticalCenter: parent.verticalCenter
        anchors.margins: 12
    }

    // Loading / saving / exporting in the background: modal, so nothing the
    // job reads can be edited meanwhile. Shown after a short delay to avoid
    // flashing for small files. Deliberately no spinner: a 60 fps animation
    // made the worker thread ~1.7x slower (measured loading a 320k-triangle
    // STL); an elapsed-seconds counter costs one frame per second.
    Popup {
        id: busyPopup
        parent: Overlay.overlay
        anchors.centerIn: parent
        modal: true
        closePolicy: Popup.NoAutoClose
        padding: 16
        visible: busyDelay.shown
        property int seconds: 0
        Timer {
            id: busyDelay
            property bool shown: false
            interval: 150
            running: Jobs.busy
            onTriggered: { busyPopup.seconds = 0; shown = true }
        }
        Timer {
            interval: 1000
            repeat: true
            running: busyPopup.visible
            onTriggered: busyPopup.seconds++
        }
        Connections {
            target: Jobs
            function onBusyChanged() { if (!Jobs.busy) busyDelay.shown = false }
        }
        Label {
            text: Jobs.message + (busyPopup.seconds > 0 ? "   " + busyPopup.seconds + " s" : "")
        }
    }

    Dialog {
        id: errorDialog
        parent: Overlay.overlay
        anchors.centerIn: parent
        width: Math.min(420, appWindow.width - 40)
        modal: true
        standardButtons: Dialog.Ok
        Label { id: errorLabel; width: parent.width; wrapMode: Text.WordWrap }
    }

    Connections {
        target: Jobs
        function onFailed(title, message) {
            errorDialog.title = title
            errorLabel.text = message
            errorDialog.open()
        }
    }
}
