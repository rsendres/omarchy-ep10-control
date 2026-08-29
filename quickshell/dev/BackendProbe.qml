import QtQuick
import Quickshell

ShellRoot {
    id: root

    // Set this to an absolute checkout path when developing.  Empty uses the
    // ep10ctl executable found through PATH.
    property string developerExecutablePath: ""
    property var backendComponent: Qt.createComponent("file://" + Quickshell.shellDir
                                                      + "/../DeviceBackend.qml")
    property var backend: null

    Component.onCompleted: {
        if (backendComponent.status === Component.Ready)
            backend = backendComponent.createObject(root, {"executablePath": developerExecutablePath,
                                                          "autoStart": true});
        else
            console.log("ep10 backend component unavailable:", backendComponent.errorString());
    }

    Connections {
        target: root.backend
        function onSessionStartedChanged() {
            console.log("ep10 session started:", root.backend.sessionStarted);
            if (root.backend.sessionStarted)
                root.backend.refreshStatus();
        }
        function onOutstandingRequestsChanged() {
            console.log("ep10 outstanding requests:", JSON.stringify(root.backend.outstandingRequests));
        }
        function onConnectedChanged() { console.log("ep10 connected:", root.backend.connected); }
        function onBatteryLeftChanged() { console.log("ep10 left battery:", root.backend.batteryLeft); }
        function onBatteryRightChanged() { console.log("ep10 right battery:", root.backend.batteryRight); }
        function onBatteryCaseChanged() { console.log("ep10 case battery:", root.backend.batteryCase); }
        function onCommandedModeChanged() { console.log("ep10 commanded mode:", root.backend.commandedMode); }
        function onObservedModeChanged() { console.log("ep10 observed mode:", root.backend.observedMode); }
        function onPendingChanged() { console.log("ep10 pending:", root.backend.pending); }
        function onStaleChanged() { console.log("ep10 stale:", root.backend.stale); }
        function onErrorChanged() { if (root.backend.error !== "") console.log("ep10 error:", root.backend.error); }
        function onLastUpdatedChanged() { console.log("ep10 last updated:", root.backend.lastUpdated); }
    }
}
