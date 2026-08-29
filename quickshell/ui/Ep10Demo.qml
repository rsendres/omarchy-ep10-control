import QtQuick
import Quickshell

// Isolated visual demo: it is not a panel or an Omarchy shell integration.
ShellRoot {
    id: root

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

    Component.onCompleted: instantiateBackend()

    Connections {
        target: root.backendComponent
        function onStatusChanged() { root.instantiateBackend(); }
    }

    FloatingWindow {
        id: window
        title: "Baseus Bass EP10 Pro"
        visible: true
        implicitWidth: 360
        implicitHeight: popupBody.implicitHeight
        minimumSize: Qt.size(320, 220)

        onClosed: {
            if (root.backend !== null)
                root.backend.autoStart = false;
        }

        Rectangle {
            anchors.fill: parent
            color: "#101315"
            Ep10Popup { id: popupBody; anchors.fill: parent; backend: root.backend }
        }
    }
}
