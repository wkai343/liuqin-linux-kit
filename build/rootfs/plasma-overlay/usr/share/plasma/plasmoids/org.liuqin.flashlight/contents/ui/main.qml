// SPDX-License-Identifier: MIT
pragma ComponentBehavior: Bound

import QtQuick
import QtQuick.Layouts
import org.kde.kirigami as Kirigami
import org.kde.plasma.components as PlasmaComponents
import org.kde.plasma.core as PlasmaCore
import org.kde.plasma.plasma5support as Plasma5Support
import org.kde.plasma.plasmoid

PlasmoidItem {
    id: root

    property int brightness: -1
    property bool writing: false
    property var commands: []
    readonly property bool busy: writing || commands.length > 0
    property bool failed: false
    readonly property bool chinese: Qt.locale().name.startsWith("zh")
    readonly property bool inPanel: Plasmoid.formFactor === PlasmaCore.Types.Horizontal
                                    || Plasmoid.formFactor === PlasmaCore.Types.Vertical
    readonly property string stateText: {
        if (failed) return chinese ? "操作失败，点按重试" : "Failed · tap to retry"
        if (brightness < 0) return chinese ? "不可用" : "Unavailable"
        if (brightness > 0) return chinese ? "已开启" : "On"
        return chinese ? "已关闭" : "Off"
    }

    function readBrightness(data) {
        const value = String(data.stdout).trim()
        return data["exit code"] === 0 && /^\d+$/.test(value) ? Number(value) : -1
    }

    function toggle() {
        commands = commands.concat("toggle " + Plasmoid.configuration.lastBrightness)
        flush()
    }

    function setPercent(percent) {
        const command = "set " + Math.round(percent * 255 / 100)
        const last = commands.length - 1
        // Collapse adjacent slider movements, preserving intervening clicks.
        commands = last >= 0 && commands[last].startsWith("set ")
                 ? commands.slice(0, last).concat(command) : commands.concat(command)
        if (!writeDelay.running) writeDelay.start()
    }

    function flush() {
        if (writing || !commands.length) return
        writing = true
        const args = commands[0]
        commands = commands.slice(1)
        commandSource.connectSource("/usr/libexec/liuqin-flashlight " + args)
    }

    Timer {
        id: writeDelay
        interval: 80
        onTriggered: root.flush()
    }

    Timer {
        interval: 30000
        running: true
        repeat: true
        triggeredOnStart: true
        onTriggered: {
            if (!root.busy) {
                root.commands = ["get"]
                root.flush()
            }
        }
    }

    Plasma5Support.DataSource {
        id: commandSource
        engine: "executable"
        onNewData: (source, data) => {
            disconnectSource(source)
            root.brightness = root.readBrightness(data)
            root.failed = root.brightness < 0
            if (root.brightness > 0 && Plasmoid.configuration.lastBrightness !== root.brightness)
                Plasmoid.configuration.lastBrightness = root.brightness
            root.writing = false
            if (!writeDelay.running) Qt.callLater(root.flush)
        }
    }

    Plasmoid.icon: brightness > 0 ? "flashlight-on" : "flashlight-off"
    Plasmoid.status: brightness >= 0 || failed ? PlasmaCore.Types.ActiveStatus : PlasmaCore.Types.PassiveStatus
    Plasmoid.onActivated: if (!inPanel) toggle()
    Plasmoid.onSecondaryActivated: toggle()
    toolTipMainText: Plasmoid.title
    toolTipSubText: brightness > 0 ? stateText + " · " + Math.round(brightness * 100 / 255) + "%" : stateText

    fullRepresentation: ColumnLayout {
        Layout.minimumWidth: Kirigami.Units.gridUnit * 9
        Layout.minimumHeight: Kirigami.Units.gridUnit * 4
        Layout.preferredWidth: Kirigami.Units.gridUnit * 12
        Layout.preferredHeight: Kirigami.Units.gridUnit * 5
        spacing: root.inPanel ? Kirigami.Units.largeSpacing : 0

        Item { visible: root.inPanel; Layout.fillHeight: true }

        PlasmaComponents.ToolButton {
            Layout.fillWidth: true
            Layout.fillHeight: !root.inPanel
            Layout.alignment: Qt.AlignHCenter
            Layout.preferredHeight: root.inPanel ? Kirigami.Units.gridUnit * 6 : -1
            text: Plasmoid.title + " · " + root.stateText
            display: root.inPanel ? PlasmaComponents.ToolButton.TextUnderIcon : PlasmaComponents.ToolButton.TextBesideIcon
            icon.name: Plasmoid.icon
            icon.width: root.inPanel ? Kirigami.Units.iconSizes.huge : Kirigami.Units.iconSizes.medium
            icon.height: root.inPanel ? Kirigami.Units.iconSizes.huge : Kirigami.Units.iconSizes.medium
            icon.color: root.brightness > 0 ? Kirigami.Theme.highlightColor : Kirigami.Theme.textColor
            onClicked: root.toggle()
        }

        RowLayout {
            Layout.fillWidth: true
            Layout.leftMargin: root.inPanel ? Kirigami.Units.gridUnit : Kirigami.Units.smallSpacing
            Layout.rightMargin: Layout.leftMargin

            PlasmaComponents.Label {
                visible: root.inPanel
                text: root.chinese ? "亮度" : "Brightness"
            }

            PlasmaComponents.Slider {
                id: slider
                Layout.fillWidth: true
                Layout.minimumHeight: Kirigami.Units.gridUnit * 2
                Accessible.name: root.chinese ? "手电筒亮度" : "Flashlight brightness"
                from: 0
                to: 100
                stepSize: 1
                snapMode: PlasmaComponents.Slider.SnapAlways

                property bool syncing: false

                function syncFromDevice() {
                    if (pressed || root.busy || root.brightness < 0) return
                    syncing = true
                    value = Math.round(root.brightness * 100 / 255)
                    syncing = false
                }

                onValueChanged: if (!syncing) root.setPercent(value)
                onPressedChanged: if (!pressed) syncFromDevice()
                Component.onCompleted: syncFromDevice()

                Connections {
                    target: root
                    function onBrightnessChanged() { slider.syncFromDevice() }
                    function onBusyChanged() { slider.syncFromDevice() }
                }
            }

            PlasmaComponents.Label {
                id: percentage
                text: root.brightness < 0 && !root.busy ? "—" : Math.round(slider.value) + "%"
                Layout.minimumWidth: percentMetrics.advanceWidth
                horizontalAlignment: Text.AlignRight
                TextMetrics {
                    id: percentMetrics
                    font: percentage.font
                    text: "100%"
                }
            }
        }

        Item { visible: root.inPanel; Layout.fillHeight: true }
    }
}
