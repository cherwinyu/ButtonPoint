import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import OvbRc003Settings 1.0

SettingsDialog {
    id: root
    objectName: "playbackUnmuteAppsDialog"
    title: qsTr("管理播放白名单")
    closeButtonObjectName: "playbackUnmuteAppsCloseButton"
    preferredWidth: 520
    height: Math.min(420, parent.height - 32)

    property string statusText: ""
    readonly property bool editable: !SettingsController.configurationReadOnly

    function addProcess() {
        const result = SettingsController.addPlaybackUnmuteProcess(processField.text)
        statusText = result.message
        if (result.ok)
            processField.clear()
    }

    function removeProcess(process) {
        const result = SettingsController.removePlaybackUnmuteProcess(process)
        statusText = result.message
    }

    onOpened: processField.forceActiveFocus()
    onClosed: {
        processField.clear()
        statusText = ""
    }

    contentItem: ColumnLayout {
        spacing: root.tokens.spacingSmall

        UiLabel {
            Layout.fillWidth: true
            tokens: root.tokens
            kind: noteKind
            text: qsTr("播放声音时，可在任务管理器的「详细信息」里查看进程文件名。")
            wrapMode: Text.WordWrap
        }

        RowLayout {
            Layout.fillWidth: true
            CompactTextField {
                id: processField
                objectName: "playbackUnmuteProcessField"
                tokens: root.tokens
                Layout.fillWidth: true
                Layout.minimumWidth: 0
                maximumLength: 255
                enabled: root.editable
                placeholderText: qsTr("进程文件名，例如 player.exe")
                Accessible.name: qsTr("要添加的播放进程")
                onAccepted: root.addProcess()
            }
            CompactButton {
                objectName: "addPlaybackUnmuteProcessButton"
                tokens: root.tokens
                text: qsTr("添加")
                enabled: root.editable && processField.text.trim().length > 0
                onClicked: root.addProcess()
            }
        }

        UiLabel {
            objectName: "playbackUnmuteAppsStatus"
            Layout.fillWidth: true
            tokens: root.tokens
            kind: noteKind
            visible: text.length > 0
            text: qsTr(root.statusText)
            textFormat: Text.PlainText
            wrapMode: Text.WrapAnywhere
        }

        ScrollView {
            id: appsScroll
            Layout.fillWidth: true
            Layout.fillHeight: true
            contentWidth: availableWidth
            clip: true
            ScrollBar.horizontal.policy: ScrollBar.AlwaysOff

            ColumnLayout {
                width: appsScroll.availableWidth
                spacing: root.tokens.spacingSmall

                UiLabel {
                    tokens: root.tokens
                    text: qsTr("自定义")
                }
                UiLabel {
                    tokens: root.tokens
                    kind: noteKind
                    visible: SettingsController.playbackUnmuteCustomProcesses.length === 0
                    text: qsTr("还没有添加进程")
                }
                Repeater {
                    model: SettingsController.playbackUnmuteCustomProcesses
                    delegate: RowLayout {
                        id: customRow
                        required property string modelData
                        Layout.fillWidth: true
                        UiLabel {
                            Layout.fillWidth: true
                            Layout.minimumWidth: 0
                            tokens: root.tokens
                            text: customRow.modelData
                            textFormat: Text.PlainText
                            wrapMode: Text.WrapAnywhere
                        }
                        CompactButton {
                            objectName: "removePlaybackUnmuteProcessButton-" + customRow.modelData
                            tokens: root.tokens
                            text: qsTr("移除")
                            Accessible.name: qsTr("移除 %1").arg(customRow.modelData)
                            enabled: root.editable
                            onClicked: root.removeProcess(customRow.modelData)
                        }
                    }
                }

                UiLabel {
                    tokens: root.tokens
                    text: qsTr("内置")
                }
                UiLabel {
                    Layout.fillWidth: true
                    Layout.minimumWidth: 0
                    tokens: root.tokens
                    kind: noteKind
                    text: SettingsController.playbackUnmuteBuiltInApps.map(function(name) {
                        return qsTr(name)
                    }).join("\n")
                    textFormat: Text.PlainText
                    wrapMode: Text.WrapAnywhere
                }
            }
        }
    }
}
