import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import Quickshell

// A small, deliberately plain window for exercising the real backend.
ShellRoot {
    id: root

    // Empty resolves ep10ctl through PATH. Set this to an absolute checkout
    // path when developing against a local executable.
    property string developerExecutablePath: ""
    property var backendComponent: Qt.createComponent("file://" + Quickshell.shellDir
                                                       + "/../DeviceBackend.qml")
    property var backend: null

    function instantiateBackend() {
        if (backend !== null)
            return;
        if (backendComponent.status === Component.Ready) {
            backend = backendComponent.createObject(root, {
                "executablePath": developerExecutablePath,
                "autoStart": true,
            });
        } else if (backendComponent.status === Component.Error) {
            console.log("ep10 backend component unavailable:", backendComponent.errorString());
        }
    }

    function batteryText(value) {
        return value >= 0 ? String(value) + "%" : "Unknown";
    }

    function modeText(value) {
        return value.length > 0 ? value : "Unknown";
    }

    Component.onCompleted: instantiateBackend()

    Connections {
        target: root.backendComponent
        function onStatusChanged() { root.instantiateBackend(); }
    }

    FloatingWindow {
        id: window
        title: "EP10 backend test"
        visible: true
        implicitWidth: 300
        implicitHeight: 270
        minimumSize: Qt.size(260, 230)

        onClosed: {
            if (root.backend !== null)
                root.backend.autoStart = false;
        }

        Rectangle {
            anchors.fill: parent
            color: "#202328"

            ColumnLayout {
                anchors.fill: parent
                anchors.margins: 16
                spacing: 8

                Label {
                    text: "EP10 backend test"
                    color: "#f1f3f5"
                    font.bold: true
                    font.pixelSize: 16
                }

                GridLayout {
                    Layout.fillWidth: true
                    columns: 2
                    columnSpacing: 16
                    rowSpacing: 3

                    Label { text: "Connected"; color: "#aeb4bd" }
                    Label { text: root.backend === null ? "Unknown" : (root.backend.connected ? "Yes" : "No"); color: "#f1f3f5" }
                    Label { text: "Left"; color: "#aeb4bd" }
                    Label { text: root.backend === null ? "Unknown" : root.batteryText(root.backend.batteryLeft); color: "#f1f3f5" }
                    Label { text: "Right"; color: "#aeb4bd" }
                    Label { text: root.backend === null ? "Unknown" : root.batteryText(root.backend.batteryRight); color: "#f1f3f5" }
                    Label { text: "Case"; color: "#aeb4bd" }
                    Label { text: root.backend === null ? "Unknown" : root.batteryText(root.backend.batteryCase); color: "#f1f3f5" }
                    Label { text: "Commanded"; color: "#aeb4bd" }
                    Label { text: root.backend === null ? "Unknown" : root.modeText(root.backend.commandedMode); color: "#f1f3f5" }
                    Label { text: "Observed"; color: "#aeb4bd" }
                    Label { text: root.backend === null ? "Unknown" : root.modeText(root.backend.observedMode); color: "#f1f3f5" }
                    Label { text: "Pending"; color: "#aeb4bd" }
                    Label { text: root.backend === null ? "Unknown" : String(root.backend.pending); color: "#f1f3f5" }
                    Label { text: "Stale"; color: "#aeb4bd" }
                    Label { text: root.backend === null ? "Unknown" : String(root.backend.stale); color: "#f1f3f5" }
                    Label { text: "Error"; color: "#aeb4bd" }
                    Label {
                        Layout.maximumWidth: 180
                        elide: Text.ElideRight
                        text: root.backend === null || root.backend.error.length === 0 ? "None" : root.backend.error
                        color: "#ff9b9b"
                    }
                }

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 6
                    Button {
                        text: "Normal"
                        enabled: root.backend !== null && !root.backend.pending
                        onClicked: root.backend.setNormal()
                    }
                    Button {
                        text: "ANC"
                        enabled: root.backend !== null && !root.backend.pending
                        onClicked: root.backend.setAnc()
                    }
                    Button {
                        text: "Transparency"
                        enabled: root.backend !== null && !root.backend.pending
                        onClicked: root.backend.setTransparency()
                    }
                }

                Item { Layout.fillHeight: true }
            }
        }
    }
}
