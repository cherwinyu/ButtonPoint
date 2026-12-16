import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import OvbRc003Settings 1.0

SettingsDialog {
    id: root
    objectName: "vokieIntegrationDialog"
    title: qsTr("Vokie 集成（可选）")
    preferredWidth: 640
    closeButtonObjectName: "closeVokieIntegrationButton"
    readonly property bool connected: SettingsController.voicePluginConnected
    readonly property bool waiting: SettingsController.voicePluginState === "listening"
    readonly property string connectionText: connected ? qsTr("已连接")
        : waiting ? qsTr("等待 Vokie 连接") : qsTr("未连接")
    readonly property color connectionColor: connected ? tokens.successColor
        : waiting ? tokens.voiceAccent : tokens.textSecondary
    property bool showInstallGuide: false
    property bool connectionFailed: false

    onAboutToShow: {
        showInstallGuide = false
        connectionFailed = false
    }
    onOpened: connectButton.forceActiveFocus()

    contentItem: ColumnLayout {
        spacing: root.tokens.spacingMedium

        InlineSettingsRow {
            objectName: "vokieConnectionRow"
            tokens: root.tokens
            titleText: qsTr("Vokie 插件连接")
            descriptionNeverElide: true
            descriptionBelowControls: true
            descriptionText: root.connected
                ? qsTr("已接收 %1 个 Vokie 模式。可在语音页选择使用。").arg(SettingsController.voicePluginModeCount)
                : root.waiting ? qsTr("请打开 Vokie，在 ButtonPoint2Vokie 插件里点击「开启连接」。")
                    : root.connectionFailed ? qsTr("无法开启插件连接，请稍后重试。")
                        : qsTr("使用遥控器触发 Vokie 的语音输入、翻译或闪记。")
            stateText: root.connectionText
            stateColor: root.connectionColor
            showDivider: false

            CompactButton {
                id: connectButton
                objectName: "vokieConnectButton"
                tokens: root.tokens
                text: root.connected ? qsTr("断开连接")
                    : root.waiting ? qsTr("取消等待") : qsTr("开启连接")
                highlighted: true
                enabled: !SettingsController.configurationReadOnly
                onClicked: {
                    if (root.connected || root.waiting) {
                        SettingsController.disconnectVoicePlugin()
                        root.connectionFailed = false
                    } else {
                        root.connectionFailed = !SettingsController.connectVoicePlugin()
                    }
                }
            }
        }

        UiLabel {
            objectName: "vokieIntegrationScopeNote"
            tokens: root.tokens
            kind: noteKind
            Layout.fillWidth: true
            wrapMode: Text.WordWrap
            text: qsTr("连接会把 Vokie 模式加到现有语音键之后。微信输入法等照常使用 VB-CABLE，无需连接 Vokie。")
        }

        UiLabel {
            objectName: "vokieInstallGuide"
            tokens: root.tokens
            kind: noteKind
            Layout.fillWidth: true
            wrapMode: Text.WordWrap
            visible: root.showInstallGuide
            text: qsTr("使用本仓库提供的 ButtonPoint2Vokie 私有插件。按仓库说明打包后，在 Vokie 的「设备实验室」手动导入。")
        }

        RowLayout {
            Layout.fillWidth: true

            CompactButton {
                objectName: "vokieWebsiteButton"
                tokens: root.tokens
                text: qsTr("Vokie 官网")
                trailingIcon: "external"
                flat: true
                onClicked: SettingsController.openVokieWebsite()
            }

            CompactButton {
                objectName: "vokieInstallGuideButton"
                tokens: root.tokens
                text: root.showInstallGuide ? qsTr("收起安装说明") : qsTr("查看安装说明")
                flat: true
                onClicked: root.showInstallGuide = !root.showInstallGuide
            }

            Item { Layout.fillWidth: true }

            CompactButton {
                objectName: "closeVokieIntegrationDialogButton"
                tokens: root.tokens
                text: qsTr("关闭")
                onClicked: root.reject()
            }
        }
    }
}
