import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

import "numberstep.js" as Step

// Spin box for real numbers (QtQuick's SpinBox is int-only). The mouse
// wheel (while the cursor is over it), Up/Down and the ± buttons step from
// the current value; Shift makes the step 5x bigger. relativeSteps: by
// `percent` of the value (right for lengths: a fixed step is huge on small
// values and tiny on large ones), otherwise linear by stepSize. Typing works
// too; a comma counts as decimal point.
RowLayout {
    id: root
    spacing: 0

    property real value: 0
    property real from: 0
    property real to: 1e12
    property real stepSize: 1
    property bool relativeSteps: false
    property real percent: 2
    // only on user changes (step, typing), not when `value` is set from outside
    signal valueModified(real value)

    function stepBy(dir, big) {
        commitText()                        // a half-typed value is the base
        setFromUser(Step.step(value, dir, big, relativeSteps, stepSize, from, to, percent))
    }

    function setFromUser(v) {
        if (v !== value) {
            value = v
            valueModified(v)
        }
        field.text = Step.format(value)
    }

    function commitText() {
        var v = Step.parse(field.text)
        if (isNaN(v)) {
            field.text = Step.format(value)  // back to the last valid value
            return
        }
        setFromUser(Step.clamp(v, from, to))
    }

    onValueChanged: if (!field.activeFocus) field.text = Step.format(value)
    Component.onCompleted: field.text = Step.format(value)

    ToolButton {
        text: "−"
        font.pixelSize: 16
        focusPolicy: Qt.NoFocus
        enabled: root.value > root.from
        implicitWidth: 28
        autoRepeat: true
        onClicked: root.stepBy(-1, false)
        ToolTip.visible: hovered
        ToolTip.delay: 800
        ToolTip.text: root.relativeSteps ? "−" + root.percent + " % (wheel / ↓; Shift: ×5)"
                                         : "−" + root.stepSize + " (wheel / ↓; Shift: ×5)"
    }

    TextField {
        id: field
        Layout.fillWidth: true
        horizontalAlignment: TextInput.AlignRight
        selectByMouse: true
        inputMethodHints: Qt.ImhFormattedNumbersOnly
        onEditingFinished: root.commitText()
        Keys.onUpPressed: (event) => root.stepBy(1, event.modifiers & Qt.ShiftModifier)
        Keys.onDownPressed: (event) => root.stepBy(-1, event.modifiers & Qt.ShiftModifier)

        WheelHandler {
            // Touchpads send many small deltas: one step per 120 units (a notch)
            property real accumulated: 0
            acceptedDevices: PointerDevice.Mouse | PointerDevice.TouchPad
            onWheel: (event) => {
                // Shift+wheel arrives as horizontal scrolling on some systems
                accumulated += event.angleDelta.y !== 0 ? event.angleDelta.y : event.angleDelta.x
                while (Math.abs(accumulated) >= 120) {
                    var dir = accumulated > 0 ? 1 : -1
                    accumulated -= dir * 120
                    root.stepBy(dir, event.modifiers & Qt.ShiftModifier)
                }
                event.accepted = true          // don't scroll the side panel too
            }
        }
    }

    ToolButton {
        text: "+"
        font.pixelSize: 16      // ASCII + is drawn smaller than U+2212 at the same size
        focusPolicy: Qt.NoFocus
        enabled: root.value < root.to
        implicitWidth: 28
        autoRepeat: true
        onClicked: root.stepBy(1, false)
        ToolTip.visible: hovered
        ToolTip.delay: 800
        ToolTip.text: root.relativeSteps ? "+" + root.percent + " % (wheel / ↑; Shift: ×5)"
                                         : "+" + root.stepSize + " (wheel / ↑; Shift: ×5)"
    }
}
