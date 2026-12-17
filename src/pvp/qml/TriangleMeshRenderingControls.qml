import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import Pvp

ColumnLayout {
    spacing: 2

    Switch {
        id: wireframeSwitch
        text: qsTr("show element edges")
        display: AbstractButton.TextOnly
        Layout.fillWidth: true
        onCheckedChanged: SceneCtrl.toggleWireframe(checked)
    }

    Switch {
        id: clipSwitch
        text: qsTr("clip plane")
        display: AbstractButton.TextOnly
        Layout.fillWidth: true
        onCheckedChanged: SceneCtrl.setClippingEnabled(checked)
    }
    // axis buttons: ClipPlanePanel overlay (main.qml)
}
