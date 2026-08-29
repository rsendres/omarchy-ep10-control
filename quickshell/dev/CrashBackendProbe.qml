import QtQuick
import Quickshell

ShellRoot {
    id: root

    property string crashExecutablePath: Quickshell.shellDir + "/ep10ctl-crash-mock.py"
    property var backendComponent: Qt.createComponent("file://" + Quickshell.shellDir
                                                       + "/../DeviceBackend.qml")
    property var backend: null
    property int sessionStarts: 0
    property bool verificationReported: false
    property bool replayDetected: false

    function instantiateBackend() {
        if (backend !== null)
            return;
        if (backendComponent.status === Component.Ready) {
            backend = backendComponent.createObject(root, {
                "executablePath": crashExecutablePath,
                "autoStart": true,
            });
        } else if (backendComponent.status === Component.Error) {
            console.log("crash backend component unavailable:", backendComponent.errorString());
        }
    }

    Component.onCompleted: instantiateBackend()

    Connections {
        target: root.backendComponent
        function onStatusChanged() { root.instantiateBackend(); }
    }

    Timer {
        id: verificationTimer
        interval: 300
        repeat: false
        onTriggered: root.verifyCrashRecovery()
    }

    function verifyCrashRecovery() {
        if (verificationReported || backend === null || sessionStarts < 2)
            return;
        verificationReported = true;
        var outstandingCount = Object.keys(backend.outstandingRequests).length;
        var canceled = backend.error.indexOf("canceled 2 outstanding request(s)") >= 0;
        if (!backend.pending && outstandingCount === 0 && canceled && !replayDetected) {
            console.log("crash probe verified: outstanding cleared, pending false, error visible, no replay");
        } else {
            console.log("crash probe FAILED: outstanding=" + outstandingCount
                        + " pending=" + backend.pending + " error=" + backend.error);
        }
    }

    Connections {
        target: root.backend
        function onSessionStartedChanged() {
            if (!root.backend.sessionStarted)
                return;
            root.sessionStarts += 1;
            console.log("crash probe: session started #" + root.sessionStarts);
            if (root.sessionStarts === 1) {
                console.log("crash probe: issuing rapid setAnc/setTransparency");
                root.backend.setAnc();
                root.backend.setTransparency();
            } else if (root.sessionStarts === 2) {
                verificationTimer.start();
            }
        }
        function onOutstandingRequestsChanged() {
            console.log("crash probe outstanding:", JSON.stringify(root.backend.outstandingRequests));
        }
        function onPendingChanged() { console.log("crash probe pending:", root.backend.pending); }
        function onErrorChanged() {
            if (root.backend.error !== "")
                console.log("crash probe error:", root.backend.error);
            if (root.backend.error.indexOf("replayed_request") >= 0)
                root.replayDetected = true;
            if (root.backend.error.indexOf("replayed_request") >= 0)
                console.log("crash probe FAILED: restarted session received a replayed request");
        }
    }
}
