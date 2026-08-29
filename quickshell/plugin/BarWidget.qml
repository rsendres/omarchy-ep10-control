import QtQuick
import Quickshell
import qs.Ui
import qs.Commons
import "../ui"

BarWidget {
    id: root
    moduleName: "dev.ricardo.ep10-control"

    readonly property var ep10Service: bar?.shell?.serviceFor("dev.ricardo.ep10-control")
    readonly property var backend: ep10Service ? ep10Service.backend : null
    readonly property bool batteriesKnown: backend !== null && backend.connected
        && backend.batteryLeft >= 0 && backend.batteryRight >= 0
    property bool popupOpen: false

    function close() { popupOpen = false }

    visible: ep10Service !== null
    implicitWidth: row.implicitWidth + Style.space(14)
    implicitHeight: barSize

    Row {
        id: row
        anchors.centerIn: parent
        spacing: Style.space(5)

        Text {
            text: "󰋋"
            color: root.bar ? root.bar.barForeground : Color.foreground
            opacity: root.backend !== null && root.backend.connected ? 1.0 : 0.58
            font.family: root.bar ? root.bar.fontFamily : Style.font.family
            font.pixelSize: Style.font.body
        }

        Text {
            visible: root.batteriesKnown
            text: root.batteriesKnown ? Math.min(root.backend.batteryLeft, root.backend.batteryRight) + "%" : ""
            color: root.bar ? root.bar.barForeground : Color.foreground
            opacity: root.backend !== null && root.backend.connected ? 1.0 : 0.58
            font.family: root.bar ? root.bar.fontFamily : Style.font.family
            font.pixelSize: Style.font.body
        }
    }

    MouseArea {
        anchors.fill: parent
        hoverEnabled: true
        cursorShape: Qt.PointingHandCursor
        onClicked: root.popupOpen = !root.popupOpen
        onEntered: if (root.bar) root.bar.showTooltip(root, "EP10 noise control")
        onExited: if (root.bar) root.bar.hideTooltip(root)
    }

    PopupCard {
        id: popup
        anchorItem: root
        bar: root.bar
        owner: root
        open: root.popupOpen
        contentWidth: popup.fittedContentWidth(340)
        contentHeight: popup.fittedContentHeight(popupBody.implicitHeight)

        Ep10Popup {
            id: popupBody
            anchors.fill: parent
            padding: 0
            backend: root.backend
        }
    }
}
