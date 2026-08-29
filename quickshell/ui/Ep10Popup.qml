import QtQuick
import QtQuick.Layouts

// Presentation only. The demo supplies the one real DeviceBackend instance.
Item {
    id: root

    property var backend: null
    property int padding: 14

    implicitWidth: 320
    implicitHeight: contentColumn.implicitHeight + padding * 2

    readonly property color surface: "#101315"
    readonly property color foreground: "#cacccc"
    readonly property color muted: "#707880"
    readonly property color errorColor: "#a55555"
    readonly property color borderColor: "#3a4145"

    property int lastLeft: -1
    property int lastRight: -1
    property int lastCase: -1

    function rememberBattery() {
        if (backend === null)
            return;
        if (backend.batteryLeft >= 0) lastLeft = backend.batteryLeft;
        if (backend.batteryRight >= 0) lastRight = backend.batteryRight;
        if (backend.batteryCase >= 0) lastCase = backend.batteryCase;
    }

    function batteryText(value) {
        return value >= 0 ? String(value) + "%" : "—";
    }

    function knownMode(value) {
        return value === "normal" || value === "anc" || value === "transparency";
    }

    function observedMode(mode) {
        return backend !== null && knownMode(backend.observedMode) && backend.observedMode === mode;
    }

    function requestedMode(mode) {
        return backend !== null && knownMode(backend.commandedMode)
                && backend.commandedMode === mode && !observedMode(mode);
    }

    function buttonFill(button) {
        var alpha = button.pressed ? 0.22 : (button.selected ? (button.observed ? 0.18 : 0.08) : (button.containsMouse ? 0.08 : 0.04));
        return Qt.rgba(foreground.r, foreground.g, foreground.b, alpha);
    }

    function buttonBorder(button) {
        if (button.selected)
            return Qt.rgba(foreground.r, foreground.g, foreground.b, button.observed ? 0.7 : 0.42);
        return Qt.rgba(foreground.r, foreground.g, foreground.b, button.containsMouse ? 0.42 : 0.22);
    }

    Connections {
        target: root.backend
        function onBatteryLeftChanged() { root.rememberBattery(); }
        function onBatteryRightChanged() { root.rememberBattery(); }
        function onBatteryCaseChanged() { root.rememberBattery(); }
    }

    Component.onCompleted: rememberBattery()

    ColumnLayout {
        id: contentColumn
        anchors.fill: parent
        anchors.margins: root.padding
        spacing: 8

        RowLayout {
            Layout.fillWidth: true
            spacing: 8

            Text {
                text: "Baseus Bass EP10 Pro"
                color: root.foreground
                font.family: "monospace"
                font.pixelSize: 12
                font.bold: true
                Layout.fillWidth: true
            }
            Text {
                text: root.backend !== null && root.backend.connected ? "Connected" : "Disconnected"
                color: root.backend !== null && root.backend.connected ? root.foreground : root.muted
                font.family: "monospace"
                font.pixelSize: 11
            }
        }

        Rectangle { Layout.fillWidth: true; height: 1; color: root.borderColor }

        RowLayout {
            Layout.fillWidth: true
            spacing: 6
            opacity: root.backend !== null && root.backend.stale ? 0.62 : 1

            Repeater {
                model: ["Left", "Right", "Case"]
                delegate: ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 3
                    Text {
                        text: modelData
                        color: root.muted
                        font.family: "monospace"
                        font.pixelSize: 11
                        horizontalAlignment: Text.AlignHCenter
                        Layout.fillWidth: true
                    }
                    Text {
                        text: root.batteryText(index === 0 ? root.lastLeft : (index === 1 ? root.lastRight : root.lastCase))
                        color: root.foreground
                        font.family: "monospace"
                        font.pixelSize: 12
                        horizontalAlignment: Text.AlignHCenter
                        Layout.fillWidth: true
                    }
                }
            }
        }

        Text {
            visible: root.backend !== null && root.backend.stale && (root.lastLeft >= 0 || root.lastRight >= 0 || root.lastCase >= 0)
            text: "Last known"
            color: root.muted
            font.family: "monospace"
            font.pixelSize: 10
            Layout.fillWidth: true
            horizontalAlignment: Text.AlignRight
        }

        Text {
            text: "Noise Control"
            color: root.foreground
            font.family: "monospace"
            font.pixelSize: 12
            font.bold: true
        }

        RowLayout {
            Layout.fillWidth: true
            spacing: 5

            Rectangle {
                id: normalButton
                property bool observed: root.observedMode("normal")
                property bool requested: root.requestedMode("normal")
                property bool selected: observed || requested
                property bool containsMouse: normalMouse.containsMouse
                property bool pressed: normalMouse.pressed
                Layout.fillWidth: true
                implicitHeight: 34
                color: root.buttonFill(normalButton)
                border.color: root.buttonBorder(normalButton)
                border.width: 1
                opacity: root.backend !== null && root.backend.connected && !root.backend.pending ? 1 : 0.42
                Behavior on color { ColorAnimation { duration: 90 } }
                Text { anchors.fill: parent; text: "Normal"; color: normalButton.observed ? root.foreground : (normalButton.requested ? root.muted : root.foreground); font.family: "monospace"; font.pixelSize: 11; horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter }
                MouseArea {
                    id: normalMouse
                    anchors.fill: parent
                    enabled: root.backend !== null && root.backend.connected && !root.backend.pending
                    hoverEnabled: true
                    cursorShape: Qt.PointingHandCursor
                    onClicked: root.backend.setNormal()
                }
            }
            Rectangle {
                id: ancButton
                property bool observed: root.observedMode("anc")
                property bool requested: root.requestedMode("anc")
                property bool selected: observed || requested
                property bool containsMouse: ancMouse.containsMouse
                property bool pressed: ancMouse.pressed
                Layout.fillWidth: true
                implicitHeight: 34
                color: root.buttonFill(ancButton)
                border.color: root.buttonBorder(ancButton)
                border.width: 1
                opacity: root.backend !== null && root.backend.connected && !root.backend.pending ? 1 : 0.42
                Behavior on color { ColorAnimation { duration: 90 } }
                Text { anchors.fill: parent; text: "ANC"; color: ancButton.observed ? root.foreground : (ancButton.requested ? root.muted : root.foreground); font.family: "monospace"; font.pixelSize: 11; horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter }
                MouseArea {
                    id: ancMouse
                    anchors.fill: parent
                    enabled: root.backend !== null && root.backend.connected && !root.backend.pending
                    hoverEnabled: true
                    cursorShape: Qt.PointingHandCursor
                    onClicked: root.backend.setAnc()
                }
            }
            Rectangle {
                id: transparencyButton
                property bool observed: root.observedMode("transparency")
                property bool requested: root.requestedMode("transparency")
                property bool selected: observed || requested
                property bool containsMouse: transparencyMouse.containsMouse
                property bool pressed: transparencyMouse.pressed
                Layout.fillWidth: true
                implicitHeight: 34
                color: root.buttonFill(transparencyButton)
                border.color: root.buttonBorder(transparencyButton)
                border.width: 1
                opacity: root.backend !== null && root.backend.connected && !root.backend.pending ? 1 : 0.42
                Behavior on color { ColorAnimation { duration: 90 } }
                Text { anchors.fill: parent; text: "Transparency"; color: transparencyButton.observed ? root.foreground : (transparencyButton.requested ? root.muted : root.foreground); font.family: "monospace"; font.pixelSize: 11; horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter; elide: Text.ElideRight }
                MouseArea {
                    id: transparencyMouse
                    anchors.fill: parent
                    enabled: root.backend !== null && root.backend.connected && !root.backend.pending
                    hoverEnabled: true
                    cursorShape: Qt.PointingHandCursor
                    onClicked: root.backend.setTransparency()
                }
            }
        }

        Text {
            visible: root.backend !== null && root.backend.pending
            text: "Sending…"
            color: root.muted
            font.family: "monospace"
            font.pixelSize: 10
        }

        Text {
            visible: root.backend !== null && root.backend.error !== ""
            text: root.backend !== null ? root.backend.error : ""
            color: root.errorColor
            font.family: "monospace"
            font.pixelSize: 10
            elide: Text.ElideRight
            Layout.fillWidth: true
        }
    }
}
