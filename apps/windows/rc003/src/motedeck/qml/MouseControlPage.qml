import QtQuick
import QtQuick.Controls
import QtQuick.Dialogs
import QtQuick.Layouts
import OvbRc003Settings 1.0

// 私有定制页：管理已经安装的 Mousemaster，不提供命令行窗口。
Item {
    id: root

    property var tokens
    property var backTabTarget: null
    property var tabTarget: null
    readonly property var firstFocusItem: openDeviceLink
    readonly property var lastFocusItem: importButton
    signal requestDevicePage()
    // Drafts must survive blur. The old Binding used `when: !activeFocus`
    // with the default restoreMode, so unfocused boxes showed the saved
    // model while focusing them again restored the unsaved text. Enter
    // also did not save. Apply then read field.text and lost unfocused drafts.
    property bool initialDirty: false
    property bool maxDirty: false
    property bool accelerationDirty: false

    function applyCurrentSpeeds() {
        MouseControlController.applySpeeds(
            initialField.text, maxField.text, accelerationField.text)
        if (initialField.text === String(MouseControlController.initialVelocity)
                && maxField.text === String(MouseControlController.maxVelocity)
                && accelerationField.text === String(MouseControlController.acceleration)) {
            discardSpeedDrafts()
        }
    }

    function discardSpeedDrafts() {
        initialDirty = false
        maxDirty = false
        accelerationDirty = false
    }

    Flickable {
        id: scroller
        anchors.fill: parent
        contentWidth: width
        contentHeight: column.implicitHeight
        clip: true
        boundsBehavior: Flickable.StopAtBounds
        ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }

        ColumnLayout {
            id: column
            objectName: "mousePageContent"
            width: scroller.width
            spacing: 16

            ColumnLayout {
                Layout.fillWidth: true
                spacing: 6

                Label {
                    objectName: "mouseControlTitle"
                    text: qsTr("指针")
                    color: root.tokens.textPrimary
                    font.family: root.tokens.fontFamily
                    font.pixelSize: 20
                    font.weight: Font.DemiBold
                    Layout.fillWidth: true
                }
                Label {
                    id: mousePageSubtitle
                    objectName: "mousePageSubtitle"
                    SkinTextPlate {
                        label: mousePageSubtitle
                        tokens: root.tokens
                        requiredForTexture: !!root.tokens.imageAsset("surfaces/page").source
                        preferredFill: root.tokens.surface
                    }
                    text: Qt.platform.os === "linux"
                        ? qsTr("Linux 使用原生 uinput 指针后端，保留现有方向键手势及速度设置；需要当前用户已有输入设备权限。")
                        : qsTr("指针移动使用本机已安装的 Mousemaster。本程序不附带该程序。")
                    color: root.tokens.textSecondary
                    font.family: root.tokens.fontFamily
                    font.pixelSize: 12
                    wrapMode: Text.WordWrap
                    Layout.fillWidth: true
                }
            }

            SectionFrame {
                tokens: root.tokens
                titleText: qsTr("状态")

                RowLayout {
                    Layout.fillWidth: true
                    Layout.preferredHeight: 64
                    spacing: 12

                    StatusPill {
                        objectName: "mouseStatusPill"
                        tokens: root.tokens
                        label: MouseControlController.state === "running" ? qsTr("运行中")
                            : MouseControlController.state === "external_running" ? qsTr("外部实例")
                            : MouseControlController.state === "uiaccess_handoff" ? qsTr("切换中")
                            : MouseControlController.state === "starting" || MouseControlController.state === "stopping" ? qsTr("处理中")
                            : qsTr("未运行")
                        ok: MouseControlController.statusOk
                    }
                    Label {
                        objectName: "mouseStatusText"
                        text: qsTr(MouseControlController.statusText)
                        color: MouseControlController.state === "invalid_config"
                            || MouseControlController.state === "permission_denied"
                            || MouseControlController.state === "no_executable"
                            || MouseControlController.state === "launch_failed"
                            || MouseControlController.state === "invalid_executable"
                            || MouseControlController.state === "retry_exhausted"
                            ? root.tokens.errorColor : root.tokens.textSecondary
                        font.family: root.tokens.fontFamily
                        font.pixelSize: 12
                        wrapMode: Text.WordWrap
                        Layout.fillWidth: true
                    }
                }
                RowLayout {
                    Layout.fillWidth: true
                    Layout.bottomMargin: 12
                    spacing: 8

                    CompactButton {
                        id: openDeviceLink
                        objectName: "mouseOpenDeviceLink"
                        tokens: root.tokens
                        trailingIcon: "next"
                        text: qsTr("前往设备页")
                        Accessible.description: qsTr("在设备页打开或关闭指针控制。")
                        KeyNavigation.backtab: root.backTabTarget
                        KeyNavigation.tab: panicButton
                        onClicked: root.requestDevicePage()
                    }

                    Item { Layout.fillWidth: true }

                    CompactButton {
                        id: panicButton
                        objectName: "mousePanicButton"
                        tokens: root.tokens
                        flat: true
                        protectedAppearance: true
                        text: qsTr("紧急停止")
                        KeyNavigation.backtab: openDeviceLink
                        onClicked: MouseControlController.panic()
                    }
                }
            }

            SectionFrame {
                tokens: root.tokens
                visible: Qt.platform.os !== "linux"
                titleText: qsTr("可执行文件")

                SettingRow {
                    tokens: root.tokens
                    titleText: qsTr("mousemaster.exe")
                    descriptionText: qsTr("请自行准备 v95 可执行文件。主程序许可证未公开声明，这里只启动你选中的文件。")
                    rowHeight: 72
                    Layout.fillWidth: true

                    CompactTextField {
                        objectName: "mouseExecutableField"
                        tokens: root.tokens
                        text: MouseControlController.executablePath
                        placeholderText: qsTr("尚未选择")
                        Layout.preferredWidth: 280
                        Layout.fillWidth: true
                        readOnly: true
                    }
                    CompactButton {
                        objectName: "mouseBrowseButton"
                        tokens: root.tokens
                        text: qsTr("选择")
                        onClicked: exeDialog.open()
                    }
                    CompactButton {
                        objectName: "mouseDiscoverButton"
                        tokens: root.tokens
                        flat: true
                        text: qsTr("查找")
                        onClicked: MouseControlController.discoverExecutable()
                    }
                }
            }

            SectionFrame {
                tokens: root.tokens
                titleText: qsTr("速度")

                SettingRow {
                    tokens: root.tokens
                    titleText: qsTr("初速度")
                    descriptionText: qsTr("像素/秒，默认 400")
                    rowHeight: 64
                    Layout.fillWidth: true
                    CompactTextField {
                        id: initialField
                        objectName: "mouseInitialField"
                        tokens: root.tokens
                        Layout.preferredWidth: 96
                        inputMethodHints: Qt.ImhDigitsOnly
                        validator: IntValidator { bottom: 1; top: 20000 }
                        onTextEdited: root.initialDirty = true
                        onAccepted: root.applyCurrentSpeeds()
                    }
                }
                SettingRow {
                    tokens: root.tokens
                    titleText: qsTr("最高速度")
                    descriptionText: qsTr("像素/秒，默认 3000，不能低于初速度")
                    rowHeight: 64
                    Layout.fillWidth: true
                    CompactTextField {
                        id: maxField
                        objectName: "mouseMaxField"
                        tokens: root.tokens
                        Layout.preferredWidth: 96
                        inputMethodHints: Qt.ImhDigitsOnly
                        validator: IntValidator { bottom: 1; top: 20000 }
                        onTextEdited: root.maxDirty = true
                        onAccepted: root.applyCurrentSpeeds()
                    }
                }
                SettingRow {
                    tokens: root.tokens
                    titleText: qsTr("加速度")
                    descriptionText: qsTr("像素/秒²，默认 1300")
                    rowHeight: 64
                    Layout.fillWidth: true
                    CompactTextField {
                        id: accelerationField
                        objectName: "mouseAccelerationField"
                        tokens: root.tokens
                        Layout.preferredWidth: 96
                        inputMethodHints: Qt.ImhDigitsOnly
                        validator: IntValidator { bottom: 0; top: 100000 }
                        onTextEdited: root.accelerationDirty = true
                        onAccepted: root.applyCurrentSpeeds()
                    }
                }
                RowLayout {
                    Layout.fillWidth: true
                    Layout.bottomMargin: 12
                    spacing: 8
                    CompactButton {
                        objectName: "mouseApplyButton"
                        tokens: root.tokens
                        highlighted: true
                        text: qsTr("应用")
                        onClicked: root.applyCurrentSpeeds()
                    }
                    CompactButton {
                        objectName: "mouseDefaultsButton"
                        tokens: root.tokens
                        text: qsTr("恢复默认")
                        onClicked: {
                            root.discardSpeedDrafts()
                            MouseControlController.restoreSpeedDefaults()
                        }
                    }
                    CompactButton {
                        objectName: "mouseRollbackButton"
                        tokens: root.tokens
                        flat: true
                        text: qsTr("撤销上次保存")
                        onClicked: {
                            root.discardSpeedDrafts()
                            MouseControlController.restoreBackup()
                        }
                    }
                }
            }

            SectionFrame {
                tokens: root.tokens
                titleText: qsTr("行为")

                SettingRow {
                    objectName: "mouseFollowBridgeRow"
                    tokens: root.tokens
                    titleText: qsTr("跟随遥控器服务")
                    descriptionText: qsTr("遥控器服务启动时自动准备指针控制。日常启停请使用设备页的开关。")
                    rowHeight: 64
                    Layout.fillWidth: true
                }
                SettingRow {
                    tokens: root.tokens
                    visible: Qt.platform.os !== "linux"
                    titleText: qsTr("隐藏控制台")
                    descriptionText: qsTr("使用 Mousemaster 的 hide-console。控制台窗口仍在，只是不显示。")
                    rowHeight: 64
                    Layout.fillWidth: true
                    CompactSwitch {
                        objectName: "mouseHideConsoleSwitch"
                        tokens: root.tokens
                        checked: MouseControlController.hideConsole
                        onToggled: MouseControlController.setHideConsole(checked)
                    }
                }
                SettingRow {
                    tokens: root.tokens
                    titleText: qsTr("方向键")
                    descriptionText: MouseControlController.routingActive
                        ? qsTr("默认方向键单击移动指针 · 双击发送键盘方向键 · 长按连续移动。")
                        : qsTr("当前使用按键方案。启动鼠标控制后，默认方向键会切换为指针操作。")
                    rowHeight: 72
                    Layout.fillWidth: true
                }
                SettingRow {
                    tokens: root.tokens
                    visible: Qt.platform.os !== "linux"
                    titleText: qsTr("紧急退出")
                    descriptionText: qsTr(MouseControlController.exitSummary) + qsTr("。停止时先发这个组合，通知引擎退出。")
                    rowHeight: 64
                    Layout.fillWidth: true
                }
                SettingRow {
                    tokens: root.tokens
                    visible: Qt.platform.os !== "linux"
                    titleText: qsTr("允许模拟按键")
                    descriptionText: qsTr("让 Mousemaster 接收 ButtonPoint 发送的退出组合键。")
                    rowHeight: 64
                    Layout.fillWidth: true
                    showDivider: false
                }
            }

            SectionFrame {
                tokens: root.tokens
                titleText: qsTr("导入")

                SettingRow {
                    tokens: root.tokens
                    titleText: qsTr("已有 properties")
                    descriptionText: qsTr("复制进私有目录并保留备份。不改你原来的文件，也不改语音配置。")
                    rowHeight: 72
                    Layout.fillWidth: true
                    showDivider: false
                    CompactButton {
                        id: importButton
                        objectName: "mouseImportButton"
                        tokens: root.tokens
                        text: qsTr("导入")
                        KeyNavigation.tab: root.tabTarget
                        onClicked: propertiesDialog.open()
                    }
                }
            }
        }
    }

    FileDialog {
        id: exeDialog
        title: qsTr("选择 mousemaster.exe")
        nameFilters: ["mousemaster.exe (mousemaster.exe)"]
        fileMode: FileDialog.OpenFile
        onAccepted: MouseControlController.setExecutablePath(selectedFile)
    }

    Binding {
        target: initialField
        property: "text"
        value: MouseControlController.initialVelocity
        restoreMode: Binding.RestoreNone
        when: !initialField.activeFocus && !root.initialDirty
    }
    Binding {
        target: maxField
        property: "text"
        value: MouseControlController.maxVelocity
        restoreMode: Binding.RestoreNone
        when: !maxField.activeFocus && !root.maxDirty
    }
    Binding {
        target: accelerationField
        property: "text"
        value: MouseControlController.acceleration
        restoreMode: Binding.RestoreNone
        when: !accelerationField.activeFocus && !root.accelerationDirty
    }

    FileDialog {
        id: propertiesDialog
        title: qsTr("导入 mousemaster.properties")
        nameFilters: ["Properties (*.properties)"]
        fileMode: FileDialog.OpenFile
        onAccepted: {
            root.discardSpeedDrafts()
            MouseControlController.importProperties(selectedFile)
        }
    }
}
