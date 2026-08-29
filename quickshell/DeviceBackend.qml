import QtQuick
import Quickshell
import Quickshell.Io

// Structured, asynchronous integration for ep10ctl. This component deliberately
// knows nothing about the Bluetooth protocol; the session process owns that
// boundary and is the only RFCOMM owner.
QtObject {
    id: root

    property bool connected: false
    property int batteryLeft: -1
    property int batteryRight: -1
    property int batteryCase: -1
    property string commandedMode: ""
    property string observedMode: ""
    property bool pending: false
    property bool stale: true
    property string error: ""
    // Unix seconds, updated when a valid observation event is received.
    property double lastUpdated: 0

    // Leave empty to resolve ep10ctl through PATH. An absolute path is useful
    // while developing a local checkout.
    property string executablePath: ""
    property bool autoStart: true

    // Extra diagnostic API for isolated probes and integration tests.
    property bool sessionStarted: false
    property var outstandingRequests: ({})

    property int _requestSerial: 0
    property int _sessionBackoffMs: 1000
    property int _connectionGeneration: 0

    function effectiveExecutable() {
        return executablePath.length > 0 ? executablePath : "ep10ctl";
    }

    function _now() {
        return Date.now() / 1000.0;
    }

    function _recordError(message) {
        error = String(message);
    }

    function _knownMode(value) {
        if (value === "normal" || value === "anc" || value === "transparency")
            return value;
        return "";
    }

    function _intOrUnknown(value) {
        if (typeof value === "number" && isFinite(value))
            return Math.trunc(value);
        return -1;
    }

    function _jsonLine(line) {
        try {
            var value = JSON.parse(line);
            if (value === null || typeof value !== "object" || Array.isArray(value)) {
                _recordError("session stdout JSON was not an object");
                return null;
            }
            if (value.schema_version !== 1) {
                _recordError("session stdout JSON had unsupported schema_version");
                return null;
            }
            return value;
        } catch (exception) {
            _recordError("session stdout malformed JSON: " + exception);
            return null;
        }
    }

    function _errorMessage(value, fallback) {
        if (value && typeof value === "object" && typeof value.message === "string")
            return value.message;
        if (typeof value === "string" && value.length > 0)
            return value;
        return fallback;
    }

    function _setFresh() {
        lastUpdated = _now();
        stale = false;
    }

    function _clearObserved() {
        batteryLeft = -1;
        batteryRight = -1;
        batteryCase = -1;
        observedMode = "";
    }

    function _copyRequests() {
        var copy = {};
        for (var id in outstandingRequests)
            copy[id] = outstandingRequests[id];
        return copy;
    }

    function _updatePending() {
        var hasModeRequest = false;
        for (var id in outstandingRequests) {
            if (outstandingRequests[id].kind === "mode") {
                hasModeRequest = true;
                break;
            }
        }
        pending = hasModeRequest;
    }

    function _trackRequest(requestId, kind) {
        var requests = _copyRequests();
        requests[requestId] = {"kind": kind};
        outstandingRequests = requests;
        _updatePending();
    }

    function _removeRequest(requestId) {
        var requests = _copyRequests();
        if (requests[requestId] === undefined)
            return false;
        delete requests[requestId];
        outstandingRequests = requests;
        _updatePending();
        return true;
    }

    function _clearRequests() {
        outstandingRequests = {};
        _updatePending();
    }

    function _nextRequestId() {
        _requestSerial += 1;
        return "qml-" + _requestSerial;
    }

    function _sessionCanWrite() {
        if (sessionStarted)
            return true;
        _recordError("session process is not started; request was not retained");
        return false;
    }

    function _writeRequest(request, kind) {
        if (!_sessionCanWrite())
            return false;
        _trackRequest(request.request_id, kind);
        // Process.write is intentionally used only after onStarted.
        sessionProcess.write(JSON.stringify(request) + "\n");
        return true;
    }

    function setNormal() {
        _setMode("normal");
    }

    function setAnc() {
        _setMode("anc");
    }

    function setTransparency() {
        _setMode("transparency");
    }

    function _setMode(mode) {
        commandedMode = mode;
        var request = {
            "schema_version": 1,
            "request_id": _nextRequestId(),
            "command": "set_noise_control",
            "noise_control": mode,
        };
        _writeRequest(request, "mode");
    }

    function refreshStatus() {
        var request = {
            "schema_version": 1,
            "request_id": _nextRequestId(),
            "command": "get_status",
        };
        _writeRequest(request, "status");
    }

    function _applyCachedStatus(value) {
        if (value.device && typeof value.device.connected === "boolean")
            connected = value.device.connected;

        var observed = value.observed;
        if (!observed || typeof observed !== "object") {
            batteryLeft = -1;
            batteryRight = -1;
            batteryCase = -1;
            observedMode = "";
            return;
        }
        var batteries = observed.battery;
        batteryLeft = batteries && typeof batteries === "object"
                ? _intOrUnknown(batteries.left) : -1;
        batteryRight = batteries && typeof batteries === "object"
                ? _intOrUnknown(batteries.right) : -1;
        batteryCase = _intOrUnknown(observed.case_battery);
        // Cached status is not a noise_control event, so it cannot change the
        // observed mode. The session event stream is the only RX evidence.
        // Cached status is not fresh RX evidence and does not update stale or
        // lastUpdated.
    }

    function _isCurrentGeneration(value) {
        if (typeof value.connection_generation !== "number")
            return true;
        if (_connectionGeneration === 0)
            return true;
        return Math.trunc(value.connection_generation) === _connectionGeneration;
    }

    function _handleResult(value) {
        var requestId = value.request_id;
        if (typeof requestId !== "string" || outstandingRequests[requestId] === undefined) {
            _recordError("session result had no matching request");
            return;
        }

        var request = outstandingRequests[requestId];
        _removeRequest(requestId);
        if (value.ok !== true) {
            _recordError("session request " + requestId + " failed: "
                         + _errorMessage(value.error, "request failed"));
            return;
        }

        if (request.kind === "status") {
            if (value.disposition !== "cached") {
                _recordError("status request " + requestId + " had unexpected disposition");
                return;
            }
            _applyCachedStatus(value);
        } else if (request.kind === "mode" && value.disposition !== "sent") {
            _recordError("mode request " + requestId + " had unexpected disposition");
        }
        // A successful mode result confirms only local session delivery. It
        // never changes observedMode or freshness.
    }

    function _handleSessionError(value) {
        if (typeof value.request_id === "string")
            _removeRequest(value.request_id);
        var code = value.error && typeof value.error.code === "string"
                ? value.error.code : "";
        var message = _errorMessage(value.error, "structured session error");
        _recordError("session" + (code.length > 0 ? " [" + code + "]" : "")
                     + ": " + message);
    }

    function _handleSessionEvent(value) {
        var type = value.type;
        if (type === "connected" || type === "reconnected") {
            if (typeof value.connection_generation === "number")
                _connectionGeneration = Math.trunc(value.connection_generation);
            _clearObserved();
            connected = true;
            stale = true;
            error = "";
            _sessionBackoffMs = 1000;
            return;
        }

        if (type === "reset" || type === "reconnecting") {
            if (typeof value.connection_generation === "number")
                _connectionGeneration = Math.trunc(value.connection_generation);
            connected = false;
            stale = true;
            _clearObserved();
            return;
        }

        if (!_isCurrentGeneration(value))
            return;

        if (type === "battery") {
            batteryLeft = _intOrUnknown(value.left);
            batteryRight = _intOrUnknown(value.right);
            _setFresh();
            return;
        }

        if (type === "case_battery") {
            batteryCase = _intOrUnknown(value.case);
            _setFresh();
            return;
        }

        if (type === "noise_control") {
            var mode = _knownMode(value.noise_control);
            if (mode === "") {
                _recordError("session noise_control event was not a known mode");
                return;
            }
            observedMode = mode;
            _setFresh();
            return;
        }

        _recordError("session JSON had unknown event type: " + String(type));
    }

    function _handleSessionLine(line) {
        var value = _jsonLine(line);
        if (value === null)
            return;
        if (value.type === "result") {
            _handleResult(value);
            return;
        }
        if (value.type === "error") {
            _handleSessionError(value);
            return;
        }
        _handleSessionEvent(value);
    }

    function _handleStderrLine(line) {
        if (String(line).length > 0)
            _recordError("session stderr: " + String(line));
    }

    function _scheduleSessionRestart(delayMs) {
        if (!autoStart || sessionRestart.running)
            return;
        sessionRestart.interval = Math.max(250, Math.min(30000, delayMs));
        sessionRestart.start();
    }

    function _startSession() {
        if (autoStart && !sessionProcess.running && !sessionRestart.running)
            sessionProcess.running = true;
    }

    property Timer sessionRestart: Timer {
        repeat: false
        onTriggered: root._startSession()
    }

    property Process sessionProcess: Process {
        command: [root.effectiveExecutable(), "session", "--jsonl", "--reconnect", "--forever"]
        stdinEnabled: true

        stdout: SplitParser {
            onRead: function(line) { root._handleSessionLine(line); }
        }

        stderr: SplitParser {
            onRead: function(line) { root._handleStderrLine(line); }
        }

        onStarted: {
            root.sessionStarted = true;
        }

        onExited: function(exitCode, exitStatus) {
            root.sessionStarted = false;
            if (root.autoStart) {
                var canceled = 0;
                for (var requestId in root.outstandingRequests)
                    canceled += 1;
                root._recordError("session process exited unexpectedly (exit code "
                                  + String(exitCode) + ", status " + String(exitStatus)
                                  + "); canceled " + String(canceled)
                                  + " outstanding request(s)");
            }
            root._clearRequests();
            root.connected = false;
            root.stale = true;
            root._clearObserved();
            if (!root.autoStart)
                return;
            var delay = root._sessionBackoffMs;
            root._sessionBackoffMs = Math.min(30000, root._sessionBackoffMs * 2);
            root._scheduleSessionRestart(delay);
        }
    }

    onAutoStartChanged: {
        if (autoStart) {
            _startSession();
        } else {
            sessionRestart.stop();
            if (sessionProcess.running)
                sessionProcess.running = false;
        }
    }

    Component.onCompleted: {
        if (autoStart)
            _startSession();
    }
}
