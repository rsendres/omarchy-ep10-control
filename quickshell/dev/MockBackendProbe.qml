import QtQuick
import Quickshell

ShellRoot {
    id: root

    // These are absolute paths derived from the config directory, so this
    // probe works from the repository root without PATH or hardware setup.
    property string mockExecutablePath: Quickshell.shellDir + "/ep10ctl-mock.py"
    property var backendComponent: Qt.createComponent("file://" + Quickshell.shellDir
                                                       + "/../DeviceBackend.qml")
    property var backend: null

    function instantiateBackend() {
        if (backend !== null)
            return;
        if (backendComponent.status === Component.Ready) {
            backend = backendComponent.createObject(root, {
                "executablePath": mockExecutablePath,
                "autoStart": true,
            });
        } else if (backendComponent.status === Component.Error) {
            console.log("mock backend component unavailable:", backendComponent.errorString());
        }
    }

    Component.onCompleted: instantiateBackend()

    Connections {
        target: root.backendComponent
        function onStatusChanged() { root.instantiateBackend(); }
    }

    // The mock has already emitted connected/battery/case events by this
    // point. Its later noise_control event is the only source of observed anc.
    Timer {
        id: ancTimer
        interval: 250
        repeat: false
        onTriggered: {
            if (root.backend !== null) {
                console.log("mock probe: calling setAnc");
                root.backend.setAnc();
            }
        }
    }

    Connections {
        target: root.backend
        function onSessionStartedChanged() {
            console.log("mock session started:", root.backend.sessionStarted);
            if (root.backend.sessionStarted) {
                root.backend.refreshStatus();
                ancTimer.start();
            }
        }
        function onConnectedChanged() { console.log("mock connected:", root.backend.connected); }
        function onBatteryLeftChanged() { console.log("mock left battery:", root.backend.batteryLeft); }
        function onBatteryRightChanged() { console.log("mock right battery:", root.backend.batteryRight); }
        function onBatteryCaseChanged() { console.log("mock case battery:", root.backend.batteryCase); }
        function onCommandedModeChanged() { console.log("mock commandedMode:", root.backend.commandedMode); }
        function onPendingChanged() { console.log("mock pending:", root.backend.pending); }
        function onObservedModeChanged() { console.log("mock observedMode:", root.backend.observedMode); }
        function onOutstandingRequestsChanged() { console.log("mock outstanding:", JSON.stringify(root.backend.outstandingRequests)); }
        function onStaleChanged() { console.log("mock stale:", root.backend.stale); }
        function onErrorChanged() { if (root.backend.error !== "") console.log("mock error:", root.backend.error); }
    }
}
