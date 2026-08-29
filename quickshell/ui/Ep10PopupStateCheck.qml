import QtQuick

// Offline state-matrix check for the presentation's independent markers.
Item {
    id: root

    QtObject {
        id: state
        property string observedMode: ""
        property string commandedMode: ""
        property bool connected: true
        property bool stale: false
        property bool pending: false
        property string error: ""
        property int batteryLeft: 50
        property int batteryRight: 60
        property int batteryCase: 70
    }

    Ep10Popup {
        id: popup
        backend: state
    }

    function require(value, message) {
        if (!value)
            throw new Error(message);
    }

    function check(observed, commanded, expectedObserved, expectedRequested, label) {
        state.observedMode = observed;
        state.commandedMode = commanded;
        if (expectedObserved !== "")
            require(popup.observedMode(expectedObserved), label + ": observed marker missing");
        if (expectedRequested !== "")
            require(popup.requestedMode(expectedRequested), label + ": requested marker missing");
        if (expectedObserved !== "")
            require(!popup.requestedMode(expectedObserved), label + ": observed marker also marked requested");
        console.log("state check passed:", label);
    }

    Component.onCompleted: {
        check("anc", "normal", "anc", "normal", "observed ANC + commanded Normal");
        check("", "normal", "", "normal", "sent without RX (commanded only)");
        check("anc", "anc", "anc", "", "later observed ANC");
        check("transparency", "transparency", "transparency", "", "later observed Transparency");
        console.log("state matrix passed");
        Qt.quit();
    }
}
