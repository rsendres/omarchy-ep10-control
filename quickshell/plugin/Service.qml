import QtQuick
import Quickshell

Item {
    id: root

    // Injected by the native Omarchy service loader.
    property var shell: null
    property var backend: null
    property var backendComponent: Qt.createComponent(Qt.resolvedUrl("../DeviceBackend.qml"),
                                                       Component.PreferSynchronous)

    readonly property string pluginExecutablePath: _localPath(Qt.resolvedUrl("../../ep10ctl"))

    function _localPath(url) {
        var value = String(url)
        if (value.indexOf("file://") === 0)
            return decodeURIComponent(value.slice(7))
        return value
    }

    function _createBackend() {
        if (backend !== null || backendComponent.status !== Component.Ready)
            return
        backend = backendComponent.createObject(root, {
            "autoStart": true,
            "executablePath": pluginExecutablePath,
        })
        if (backend === null)
            console.warn("EP10 service could not create DeviceBackend")
    }

    Connections {
        target: root.backendComponent
        function onStatusChanged() { root._createBackend() }
    }

    Component.onCompleted: root._createBackend()

    Component.onDestruction: {
        if (backend !== null)
            backend.autoStart = false
    }
}
