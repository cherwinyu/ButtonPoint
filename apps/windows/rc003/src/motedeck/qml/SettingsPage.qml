import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Dialogs
import OvbRc003Settings 1.0

Item {
    id: root
    property var tokens
    property bool appearancePageActive: visible
    property var backTabTarget: null
    property var tabTarget: null
    readonly property var firstFocusItem: deviceUsageLink
    readonly property var lastFocusItem: manageVokieIntegrationButton.enabled
        ? manageVokieIntegrationButton : diagnosticTraceSwitch

    function restoreLogExportFocus() {
        Qt.callLater(function() {
            if (root.Window.window)
                root.Window.window.requestActivate()
            if (deviceOpenLogButton.enabled)
                deviceOpenLogButton.forceActiveFocus()
            else
                diagnosticTraceSwitch.forceActiveFocus()
        })
    }

    function openButtonsTool(which) {
        const win = root.Window.window
        if (!win)
            return
        if (win.ensureButtonsPage)
            win.ensureButtonsPage()
        win.requestPage(1)
        Qt.callLater(function() {
            const page = win.buttonsPage()
            if (!page)
                return
            if (which === "driver" && page.openDriverManager)
                page.openDriverManager()
            else if (which === "restore" && page.openRestoreDefaults)
                page.openRestoreDefaults()
        })
    }

    FileDialog {
        id: logExportDialog
        objectName: "logExportDialog"
        title: qsTr("导出日志（请勿分享未脱敏内容、蓝牙地址或 HID 路径）")
        fileMode: FileDialog.SaveFile
        nameFilters: [qsTr("ZIP 压缩文件 (*.zip)")]
        defaultSuffix: "zip"
        onAccepted: {
            SettingsController.exportLogs(selectedFile)
            root.restoreLogExportFocus()
        }
        onRejected: root.restoreLogExportFocus()
    }

    SettingsDialog {
        id: voiceDiagnosticSummaryDialog
        objectName: "voiceDiagnosticSummaryDialog"
        tokens: root.tokens
        title: qsTr("诊断摘要")
        property string summary: ""
        contentItem: ColumnLayout {
            spacing: root.tokens.spacingMedium

            UiLabel {
                objectName: "voiceDiagnosticSummaryPreview"
                tokens: root.tokens
                kind: bodyKind
                Layout.fillWidth: true
                text: voiceDiagnosticSummaryDialog.summary
                textFormat: Text.PlainText
                wrapMode: Text.WordWrap
            }

            CompactButton {
                objectName: "copyVoiceDiagnosticSummaryButton"
                Layout.alignment: Qt.AlignRight
                tokens: root.tokens
                text: qsTr("复制摘要")
                onClicked: {
                    SettingsController.copyTextToClipboard(voiceDiagnosticSummaryDialog.summary)
                    voiceDiagnosticSummaryDialog.close()
                }
            }
        }
    }

    AboutDialog {
        id: aboutDialog
        tokens: root.tokens
    }

    VokieIntegrationDialog {
        id: vokieIntegrationDialog
        tokens: root.tokens
        onClosed: {
            if (root.visible && manageVokieIntegrationButton.enabled)
                manageVokieIntegrationButton.forceActiveFocus()
        }
    }

    Flickable {
        id: settingsScroll
        objectName: "settingsScroll"
        anchors.fill: parent
        clip: true
        contentWidth: width
        contentHeight: settingsPageContent.implicitHeight
        boundsBehavior: Flickable.StopAtBounds
        ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }

        ColumnLayout {
            id: settingsPageContent
            objectName: "settingsPageContent"
            width: settingsScroll.width
            spacing: 0

            Column {
                objectName: "settingsPageHeader"
                Layout.fillWidth: true
                Layout.topMargin: 8
                Layout.bottomMargin: 16
                spacing: 4
                Label {
                    objectName: "settingsPageTitle"
                    text: qsTr("设置")
                    font.family: tokens.fontFamilyDisplay
                    font.pixelSize: tokens.fontSizePageTitle
                    font.weight: Font.DemiBold
                    color: tokens.textPrimary
                }
                Label {
                    id: settingsPageSubtitle
                    objectName: "settingsPageSubtitle"
                    text: qsTr("外观、启动与高级维护")
                    SkinTextPlate {
                        label: settingsPageSubtitle
                        tokens: root.tokens
                        requiredForTexture: !!root.tokens.imageAsset("surfaces/page").source
                        preferredFill: root.tokens.surface
                    }
                    font.family: tokens.fontFamily
                    font.pixelSize: tokens.fontSizeBody
                    color: tokens.textSecondary
                    wrapMode: Text.WordWrap
                    width: parent.width
                }
            }

            SectionFrame {
                objectName: "aboutSection"
                tokens: root.tokens
                Layout.fillWidth: true
                titleText: qsTr("关于")
                SettingRow {
                    objectName: "runtimeLogRow"
                    tokens: root.tokens
                    Layout.fillWidth: true
                    inlineLabel: true
                    showDivider: false
                    titleText: qsTr("项目信息")
                    descriptionText: qsTr("查看项目、许可和帮助。")
                    CompactButton {
                        id: deviceUsageLink
                        objectName: "deviceUsageLink"
                        tokens: root.tokens
                        flat: true
                        text: qsTr("关于")
                        onClicked: aboutDialog.open()
                    }
                }
            }

            SectionFrame {
                objectName: "phoneControllerSection"
                visible: root.Window.window ? root.Window.window.phoneControllerAvailable === true : false
                tokens: root.tokens
                Layout.fillWidth: true
                Layout.topMargin: 20
                titleText: qsTr("手机蓝牙")
                SettingRow {
                    tokens: root.tokens
                    Layout.fillWidth: true
                    inlineLabel: true
                    showDivider: false
                    titleText: qsTr("手机控制")
                    descriptionText: qsTr("单独启用并管理授权，不要求连接实体遥控器。")
                    CompactButton {
                        objectName: "openPhoneControllerButton"
                        tokens: root.tokens
                        text: qsTr("管理")
                        onClicked: {
                            const win = root.Window.window
                            if (win && win.phoneControllerAvailable)
                                win.openPhoneControllerRequested()
                        }
                    }
                }
            }

            // ── 通用设置 ──
            SectionFrame {
                objectName: "desktopBehaviorSection"
                tokens: root.tokens
                Layout.fillWidth: true
                Layout.topMargin: 20
                titleText: qsTr("常用")
                titleObjectName: "desktopBehaviorSectionTitle"
                titleActions: CompactLink {
                    objectName: "deviceRetrySaveLink"
                    tokens: root.tokens
                    text: qsTr("重试保存")
                    visible: SettingsController.mappingAutoSaveRetryAvailable
                    onClicked: SettingsController.retryMappingAutoSave()
                }

                Row {
                    id: generalDualRow
                    Layout.fillWidth: true
                    Layout.preferredHeight: 48

                    Item {
                        width: Math.floor((generalDualRow.width - 1) / 2)
                        height: generalDualRow.height

                        SettingCell {
                            objectName: "launchAtLoginRow"
                            anchors.fill: parent
                            anchors.rightMargin: 16
                            tokens: root.tokens
                            titleText: (Qt.platform.os === "linux" ? qsTr("随 Linux 登录启动") : qsTr("随 Windows 启动"))
                            descriptionText: qsTr("登录后后台运行")

                            CompactSwitch {
                                id: launchAtLoginSwitch
                                objectName: "launchAtLoginSwitch"
                                tokens: root.tokens
                                checked: SettingsController.launchAtLogin
                                Accessible.name: (Qt.platform.os === "linux" ? qsTr("随 Linux 登录启动") : qsTr("随 Windows 启动"))
                                onToggled: {
                                    if (checked !== SettingsController.launchAtLogin)
                                        SettingsController.setLaunchAtLogin(checked)
                                }
                            }
                        }
                    }

                    Rectangle {
                        width: 1
                        height: parent.height
                        color: root.tokens.border
                    }

                    Item {
                        width: Math.ceil((generalDualRow.width - 1) / 2)
                        height: generalDualRow.height

                        SettingCell {
                            objectName: "launchBridgeOnAppStartRow"
                            anchors.fill: parent
                            anchors.leftMargin: 16
                            tokens: root.tokens
                            titleText: qsTr("遥控器服务自动启动")
                            descriptionText: qsTr("打开应用后自动连接已选遥控器")

                            Rectangle {
                                implicitWidth: startupPolicyLabel.implicitWidth + 16
                                implicitHeight: 22
                                radius: height / 2
                                color: root.tokens.surfaceMuted

                                Label {
                                    id: startupPolicyLabel
                                    objectName: "remoteServiceStartupPolicyLabel"
                                    anchors.centerIn: parent
                                    text: qsTr("固定行为")
                                    font.family: root.tokens.fontFamily
                                    font.pixelSize: 12
                                    font.weight: Font.Medium
                                    color: root.tokens.textSecondary
                                }
                            }
                        }
                    }
                }

                Rectangle {
                    Layout.fillWidth: true
                    Layout.preferredHeight: tokens.hairlineWidth
                    color: root.tokens.border
                }

                Row {
                    id: generalSecondRow
                    Layout.fillWidth: true
                    Layout.preferredHeight: 48

                    Item {
                        width: Math.floor((generalSecondRow.width - 1) / 2)
                        height: generalSecondRow.height

                        SettingCell {
                            objectName: "closeBehaviorRow"
                            anchors.fill: parent
                            anchors.rightMargin: 16
                            tokens: root.tokens
                            titleText: qsTr("关闭窗口后留在托盘")
                            descriptionText: qsTr("点击关闭后继续在后台运行")

                            CompactSwitch {
                                id: closeBehaviorSwitch
                                objectName: "closeBehaviorSwitch"
                                tokens: root.tokens
                                checked: SettingsController.closeBehavior !== "quit"
                                Accessible.name: qsTr("关闭窗口后留在托盘")
                                onToggled: SettingsController.setCloseBehaviorIndex(checked ? 0 : 1)
                            }
                        }
                    }

                    Rectangle {
                        width: 1
                        height: parent.height
                        color: root.tokens.border
                    }

                    Item {
                        width: Math.ceil((generalSecondRow.width - 1) / 2)
                        height: generalSecondRow.height

                        SettingCell {
                            objectName: "appearanceRow"
                            anchors.fill: parent
                            anchors.leftMargin: 16
                            tokens: root.tokens
                            titleText: qsTr("外观")
                            descriptionText: qsTr("界面主题")

                            ChipGroup {
                                objectName: "appearanceChips"
                                tokens: root.tokens
                                model: [qsTr("跟随系统"), qsTr("浅色"), qsTr("深色")]
                                currentIndex: root.tokens.themeMode
                                onActivated: function(index) { root.tokens.setThemeMode(index) }
                            }
                        }
                    }
                }
                InlineSettingsRow {
                    objectName: "taskbarIconRow"
                    visible: Qt.platform.os === "windows"
                    tokens: root.tokens
                    titleText: qsTr("隐藏任务栏图标")
                    descriptionText: qsTr("保留右下角托盘图标，可随时打开窗口")
                    descriptionNeverElide: true

                    CompactSwitch {
                        objectName: "taskbarIconHiddenSwitch"
                        tokens: root.tokens
                        checkable: false
                        checked: SettingsController.taskbarIconHidden
                        enabled: !SettingsController.configurationReadOnly
                        Accessible.name: qsTr("隐藏任务栏图标")
                        Accessible.checkable: true
                        Accessible.checked: checked
                        onClicked: SettingsController.setTaskbarIconHidden(!checked)
                    }
                }
                InlineSettingsRow {
                    objectName: "uiLanguageRow"
                    tokens: root.tokens
                    titleText: qsTr("界面语言")
                    descriptionText: qsTr("更改 ButtonPoint 的菜单、提示和按钮语言。")
                    descriptionNeverElide: true
                    showDivider: false

                    ChipGroup {
                        objectName: "uiLanguageOptions"
                        tokens: root.tokens
                        model: ["简体中文", "English"]
                        currentIndex: root.tokens.uiLanguage === "en" ? 1 : 0
                        onActivated: function(index) {
                            root.tokens.setUiLanguage(index === 1 ? "en" : "zh-CN")
                        }
                    }
                }
            }

            Loader {
                Layout.fillWidth: true
                Layout.topMargin: 12
                active: root.tokens.skinController !== null
                    && (root.appearancePageActive || status === Loader.Ready)
                visible: active
                // Compile with the settings page. A later Python property write
                // holds the GIL, and a background compile of this document then
                // deadlocks on the translator callback.
                sourceComponent: Component {
                    SkinSettings { tokens: root.tokens }
                }
            }

            // ── 高级 ──
            SectionFrame {
                objectName: "softwareAssistSection"
                tokens: root.tokens
                Layout.fillWidth: true
                Layout.topMargin: 12
                titleText: qsTr("高级")
                titleObjectName: "softwareAssistSectionTitle"

                SettingRow {
                    objectName: "diagnosticTraceRow"
                    tokens: root.tokens
                    Layout.fillWidth: true
                    inlineLabel: true
                    showDivider: false
                    titleText: qsTr("诊断日志")
                    descriptionText: qsTr("记录按键与语音排查信息，本地保存。导出前请检查内容与分享范围，不要上传原始蓝牙地址、HID 路径或未脱敏日志。")

                    CompactButton {
                        id: deviceHelpCenterButton
                        objectName: "deviceHelpCenterButton"
                        tokens: root.tokens
                        flat: true
                        trailingIcon: "external"
                        text: qsTr("查看帮助")
                        Accessible.name: qsTr("打开帮助页面")
                        KeyNavigation.backtab: launchAtLoginSwitch
                        KeyNavigation.tab: voiceDiagnosticSummaryButton
                        onClicked: SettingsController.openHelpCenter()
                    }
                    CompactButton {
                        id: voiceDiagnosticSummaryButton
                        objectName: "voiceDiagnosticSummaryButton"
                        tokens: root.tokens
                        flat: true
                        text: qsTr("诊断摘要")
                        KeyNavigation.backtab: deviceHelpCenterButton
                        KeyNavigation.tab: deviceLogLocationLink
                        onClicked: {
                            voiceDiagnosticSummaryDialog.summary = SettingsController.voiceDiagnosticSummary()
                            voiceDiagnosticSummaryDialog.open()
                        }
                    }

                    CompactButton {
                        id: deviceLogLocationLink
                        objectName: "deviceLogLocationLink"
                        tokens: root.tokens
                        flat: true
                        text: qsTr("打开日志位置")
                        KeyNavigation.backtab: voiceDiagnosticSummaryButton
                        KeyNavigation.tab: deviceOpenLogButton
                        onClicked: SettingsController.openLogLocation()
                    }
                    CompactButton {
                        id: deviceOpenLogButton
                        objectName: "deviceOpenLogButton"
                        tokens: root.tokens
                        flat: true
                        text: SettingsController.logExportBusy ? qsTr("导出中…") : qsTr("导出日志")
                        Accessible.description: qsTr("导出前请检查内容与分享范围。不要上传原始蓝牙地址、HID 路径或未脱敏日志。")
                        enabled: !SettingsController.logExportBusy
                        KeyNavigation.backtab: deviceLogLocationLink
                        KeyNavigation.tab: diagnosticTraceSwitch
                        onClicked: {
                            logExportDialog.selectedFile = SettingsController.logExportDefaultFile()
                            logExportDialog.open()
                        }
                    }
                    CompactSwitch {
                        id: diagnosticTraceSwitch
                        objectName: "diagnosticTraceSwitch"
                        enabled: !SettingsController.configurationReadOnly
                        tokens: root.tokens
                        checked: SettingsController.diagnosticTraceEnabled
                        Accessible.name: qsTr("诊断日志")
                        KeyNavigation.backtab: deviceOpenLogButton
                        KeyNavigation.tab: settingsRestoreDefaultsButton
                        onToggled: {
                            if (checked !== SettingsController.diagnosticTraceEnabled)
                                SettingsController.setDiagnosticTraceEnabled(checked)
                        }
                    }
                }

                SettingRow {
                    objectName: "advancedActionsRow"
                    tokens: root.tokens
                    Layout.fillWidth: true
                    inlineLabel: true
                    titleText: qsTr("维护")
                    descriptionText: qsTr("重置当前按键布局或管理输入驱动。")
                    CompactButton {
                        id: settingsRestoreDefaultsButton
                        objectName: "settingsRestoreDefaultsButton"
                        tokens: root.tokens
                        flat: true
                        text: qsTr("重置当前按键布局")
                        Accessible.name: qsTr("重置当前按键布局，会打开确认")
                        KeyNavigation.backtab: diagnosticTraceSwitch
                        KeyNavigation.tab: settingsDriverButton
                        onClicked: root.openButtonsTool("restore")
                    }
                    CompactButton {
                        id: settingsDriverButton
                        objectName: "settingsDriverButton"
                        tokens: root.tokens
                        flat: true
                        text: qsTr("输入驱动")
                        Accessible.name: qsTr("打开输入驱动管理")
                        Accessible.description: qsTr("安装或卸载驱动需要确认，不会静默安装")
                        KeyNavigation.backtab: settingsRestoreDefaultsButton
                        KeyNavigation.tab: manageVokieIntegrationButton
                        onClicked: root.openButtonsTool("driver")
                    }
                }

                InlineSettingsRow {
                    objectName: "vokieIntegrationRow"
                    tokens: root.tokens
                    titleText: qsTr("Vokie 集成（可选）")
                    descriptionText: qsTr("仅用于 Vokie 的语音模式")
                    descriptionNeverElide: true
                    stateText: vokieIntegrationDialog.connectionText
                    stateColor: vokieIntegrationDialog.connectionColor
                    showDivider: false

                    CompactButton {
                        id: manageVokieIntegrationButton
                        objectName: "manageVokieIntegrationButton"
                        tokens: root.tokens
                        text: qsTr("管理 Vokie")
                        enabled: !SettingsController.configurationReadOnly
                            && !DiagnosticsController.driverActionRunning
                            && !DiagnosticsController.vbCableTestRunning
                            && !SettingsController.bridgeLaunchBusy
                            && !SettingsController.endpointPreflightBusy
                        KeyNavigation.backtab: settingsDriverButton
                        KeyNavigation.tab: root.tabTarget
                        onActiveFocusChanged: {
                            if (activeFocus)
                                settingsScroll.contentY = Math.max(0, settingsScroll.contentHeight - settingsScroll.height)
                        }
                        onClicked: vokieIntegrationDialog.open()
                    }
                }
            }

        }
    }
}
