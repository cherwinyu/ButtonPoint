// 「语音应用配置向导」按应用列出需要完成的步骤。
// Windows 后端检测安装状态，提供语音键绑定和可选的 Vokie 集成。
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

import OvbRc003Settings 1.0

SettingsDialog {
    id: root
    objectName: "quickSetupDialog"
    title: qsTr("语音应用配置向导")
    titleNote: qsTr("选择要接入的语音应用，按步骤完成配置。")
    preferredWidth: 560
    standardButtons: Dialog.NoButton

    // 图标块：有原版图形标（mark）就放图，否则用线条图标（icon）。
    readonly property int iconSize: 28
    readonly property int iconGap: 10
    // 步骤文字与上方应用名左侧对齐：都从图标块右侧这道线起排。
    readonly property int stepTextIndent: iconSize + iconGap

    // 微信输入法：装没装→建语音键（录一次微信输入法的语音快捷键）→去微信输入法里开全局生效。
    function wetypeSteps() {
        const hotkeyText = SettingsController.wetypeVoiceKeyHotkeyText
        return [
            {
                text: SettingsController.wetypeInstalled
                    ? qsTr("检测微信输入法是否已安装")
                    : qsTr("点击访问官网下载安装软件"),
                done: SettingsController.wetypeInstalled,
                action: "openWetypeWebsite"
            },
            {
                text: hotkeyText
                    ? qsTr("微信输入法语音键已创建（%1）").arg(hotkeyText)
                    : qsTr("点击创建微信输入法语音键，并按下微信输入法的语音快捷键"),
                done: hotkeyText !== "",
                action: "wetypeVoiceKey"
            },
            {
                text: qsTr("去微信输入法里开启“快捷键全局生效”，并取消勾选“启动语音输入”，仅保留“按住说话”，并把麦克风设置为 CABLE Output，注意快捷键要和刚才设置的快捷键一致"),
                done: false,
                // 这一步要用户自己去微信输入法里设置，程序检测不到；前两步做完
                // 后用感叹号提示该去手动完成了。
                manual: SettingsController.wetypeInstalled && hotkeyText !== ""
            }
        ]
    }

    // 豆包输入法：装没装→装驱动级注入→建语音键（注入改成驱动级）→去豆包输入法里手动设置。
    function doubaoSteps() {
        const hotkeyText = SettingsController.doubaoVoiceKeyHotkeyText
        const driverReady = SettingsController.inputDriverInstalled
        return [
            {
                text: SettingsController.doubaoInstalled
                    ? qsTr("检测豆包输入法是否已安装")
                    : qsTr("点击访问官网下载安装软件"),
                done: SettingsController.doubaoInstalled,
                action: "openDoubaoWebsite"
            },
            {
                text: driverReady
                    ? qsTr("驱动级按键注入已安装")
                    : qsTr("点击安装驱动"),
                done: driverReady,
                action: "installInputDriver"
            },
            {
                text: hotkeyText
                    ? qsTr("豆包输入法语音键已创建（%1）").arg(hotkeyText)
                    : qsTr("点击创建豆包输入法语音键，并按下豆包输入法的语音快捷键"),
                done: hotkeyText !== "",
                action: "doubaoVoiceKey"
            },
            {
                text: qsTr("去豆包输入法里禁用免按模式（在免按模式快捷键里点错叉），开启全局唤起语音，并把麦克风设置为 CABLE Output，注意快捷键要和刚才设置的快捷键一致"),
                done: false,
                // 这一步要用户自己去豆包输入法里设置，程序检测不到；前三步做完
                // 后用感叹号提示该去手动完成了。
                manual: SettingsController.doubaoInstalled && driverReady
                    && hotkeyText !== ""
            }
        ]
    }

    // Chatterfly：装没装→装驱动级注入→依次建三个语音键（注入改成驱动级、打开延迟发送）
    // →去 Chatterfly 里手动设置。
    function chatterflySteps() {
        const labels = [qsTr("语音输入"), qsTr("指令模式"), qsTr("翻译")]
        const hotkeyTexts = SettingsController.chatterflyVoiceKeyHotkeyTexts
        const driverReady = SettingsController.inputDriverInstalled
        const steps = [
            {
                text: SettingsController.chatterflyInstalled
                    ? qsTr("检测 Chatterfly 是否已安装")
                    : qsTr("点击访问官网下载安装软件"),
                done: SettingsController.chatterflyInstalled,
                action: "openChatterflyWebsite"
            },
            {
                text: driverReady
                    ? qsTr("驱动级按键注入已安装")
                    : qsTr("点击安装驱动"),
                done: driverReady,
                action: "installInputDriver"
            }
        ]
        for (let i = 0; i < labels.length; ++i) {
            const hotkeyText = hotkeyTexts[i] || ""
            steps.push({
                text: hotkeyText
                    ? qsTr("%1语音键已创建（%2）").arg("Chatterfly" + labels[i]).arg(hotkeyText)
                    : qsTr("点击创建 %1 语音键，并按下它在 Chatterfly 里的语音快捷键").arg("Chatterfly" + labels[i]),
                done: hotkeyText !== "",
                action: "chatterflyVoiceKey",
                actionIndex: i
            })
        }
        steps.push({
            text: qsTr("去Chatterfly里开启快捷键全局可用，并把麦克风设置为 CABLE Output，注意快捷键要和刚才设置的快捷键一致"),
            done: false,
            // 这一步要用户自己去 Chatterfly 里设置，程序检测不到；前五步做完
            // 后用感叹号提示该去手动完成了。
            manual: SettingsController.chatterflyInstalled && driverReady
                && hotkeyTexts.length === 3
                && hotkeyTexts[0] !== "" && hotkeyTexts[1] !== "" && hotkeyTexts[2] !== ""
        })
        return steps
    }

    function vokieSteps() {
        const installed = SettingsController.vokieInstalled
        const connected = SettingsController.voicePluginConnected
        return [
            {
                text: installed
                    ? qsTr("Vokie 已安装")
                    : qsTr("点击访问官网下载安装软件"),
                done: installed,
                action: "openVokieWebsite"
            },
            {
                text: connected
                    ? qsTr("Vokie 已连接")
                    : qsTr("在「设置 → 高级 → Vokie 集成（可选）」查看安装说明和连接插件"),
                done: connected
            }
        ]
    }

    // 后端接入后换成真实数据；每项形如 { name: "", mark, markInset, steps: [{ text: "", done: false }] }
    property var setupTargets: [
        {
            name: qsTr("微信输入法"),
            mark: "W",
            steps: wetypeSteps()
        },
        {
            name: qsTr("豆包输入法"),
            mark: "D",
            steps: doubaoSteps()
        },
        {
            name: qsTr("Chatterfly"),
            mark: "C",
            steps: chatterflySteps()
        },
        {
            name: qsTr("Vokie（可选）"),
            mark: "V",
            steps: vokieSteps()
        }
    ]
    // 同一时间只展开一行；-1 表示全部收起。
    property int expandedIndex: -1

    function toggleRow(index) {
        voiceBindingError = ""
        if (expandedIndex === 0)
            SettingsController.cancelVoiceSetupVerification()
        expandedIndex = expandedIndex === index ? -1 : index
    }

    function voiceCheckMessage(state) {
        switch (state) {
        case "waiting":
            return qsTr("在记事本或要使用的应用里点进空白输入框，长按话筒键说一句。请用遥控器说话。")
        case "mic_received":
            return qsTr("已收到话筒键。继续按住说话，结束时松手。")
        case "mic_unconfirmed":
            return qsTr("已收到遥控器音频，尚未确认话筒键。请在「设备」检查按键接收。")
        case "hotkey_sent":
            return qsTr("已发出语音快捷键，正在等待音频投递完成。")
        case "short_press":
            return qsTr("检测到短按。请切回微信输入法语音方案，长按话筒键说一句。")
        case "no_mic":
            return qsTr("没有收到话筒键。请在「设备」检查遥控器连接和按键接收后重试。")
        case "hotkey_failed":
            return qsTr("语音快捷键发送失败。请在目标输入框用实体键盘验证同一个按住说话快捷键。")
        case "network_blocked":
            return qsTr("网络预检未通过。请确认联网后重新长按话筒键。")
        case "audio_failed":
            return qsTr("音频投递未完成。请在「语音」运行「测试声卡」。")
        case "audio_unconfirmed":
            return qsTr("尚未确认音频投递。请松开话筒键，等当前会话结束后重新验证。")
        case "audio_delivered":
            return qsTr("音频已送达。请等输入框出现刚才说出的文字，再回来确认。")
        case "route_unavailable":
            return qsTr("当前语音未使用遥控器麦克风和虚拟声卡。请确认「语音」里的设置已生效。")
        case "release_failed":
            return qsTr("语音快捷键未正常释放。请在「设备」确认遥控器服务已恢复后重试。")
        case "wrong_slot":
            return qsTr("当前使用了其他语音方案。切换到「微信输入法语音」后重试。")
        case "bridge_unavailable":
            return qsTr("遥控器语音服务未就绪。请在「设备」确认已连接后重试。")
        case "setup_required":
            return qsTr("请启用微信输入法语音键，并确认遥控器麦克风和 VB-CABLE 输出设置已生效。")
        case "confirmed":
            return qsTr("已确认遥控器语音出字。")
        default:
            return ""
        }
    }

    // 需要用户自己去应用里完成的步骤（manual）不计入「x/y 步」，
    // 否则程序检测不到它们，计数永远到不了满。
    function totalStepCount(steps) {
        let total = 0
        for (let i = 0; i < steps.length; ++i) {
            if (!steps[i].manual)
                total += 1
        }
        return total
    }

    function completedCount(steps) {
        let done = 0
        for (let i = 0; i < steps.length; ++i) {
            if (steps[i].done && !steps[i].manual)
                done += 1
        }
        return done
    }

    // 第 2 步：先录一次微信输入法的语音快捷键，再据此创建语音键。
    function startWetypeVoiceKey() {
        wetypeRecorder.openRecorder()
    }

    // 豆包输入法同理，只是建好后会把麦克风键的注入方式切成已装的驱动。
    function startDoubaoVoiceKey() {
        doubaoRecorder.openRecorder()
    }

    // Chatterfly 的三个语音键共用一次录制，用下标区分是哪一个。
    property int chatterflyVoiceKeyIndex: 0

    function startChatterflyVoiceKey(index) {
        chatterflyVoiceKeyIndex = index
        chatterflyRecorder.openRecorder()
    }

    // 豆包第 2 步：没装驱动时点一下，走既有的 WinUHid 安装流程。
    function installInputDriver() {
        driverInstallConfirmDialog.open()
    }

    property string driverInstallMessage: ""
    property string voiceBindingError: ""

    onOpened: {
        voiceBindingError = ""
        expandedIndex = -1
        SettingsController.refreshQuickSetup()
    }

    // 录制微信输入法的语音快捷键；取到和弦后写入语音键配置。
    ShortcutRecorderDialog {
        id: wetypeRecorder
        objectName: "wetypeVoiceKeyRecorder"
        tokens: root.tokens
        onChordAccepted: function(chord) {
            root.voiceBindingError = SettingsController.createWetypeVoiceKey(chord)
                ? "" : SettingsController.errorMessage
        }
    }

    // 录制豆包输入法的语音快捷键。
    ShortcutRecorderDialog {
        id: doubaoRecorder
        objectName: "doubaoVoiceKeyRecorder"
        tokens: root.tokens
        onChordAccepted: function(chord) {
            root.voiceBindingError = SettingsController.createDoubaoVoiceKey(chord)
                ? "" : SettingsController.errorMessage
        }
    }

    // 录制 Chatterfly 里某一个语音功能的快捷键。
    ShortcutRecorderDialog {
        id: chatterflyRecorder
        objectName: "chatterflyVoiceKeyRecorder"
        tokens: root.tokens
        onChordAccepted: function(chord) {
            root.voiceBindingError = SettingsController.createChatterflyVoiceKey(root.chatterflyVoiceKeyIndex, chord)
                ? "" : SettingsController.errorMessage
        }
    }

    SettingsDialog {
        id: driverInstallConfirmDialog
        tokens: root.tokens
        preferredWidth: 340 + root.tokens.dialogPadding * 2
        objectName: "quickSetupDriverInstallDialog"
        title: qsTr("安装驱动？")
        modal: true
        anchors.centerIn: parent
        standardButtons: Dialog.Ok | Dialog.Cancel
        onAccepted: {
            const result = SettingsController.installWinUHidDriver()
            root.driverInstallMessage = result.message
            SettingsController.refreshQuickSetup()
            driverInstallResultDialog.open()
        }

        UiLabel {
            tokens: root.tokens
            kind: bodyKind
            width: 340
            wrapMode: Text.WordWrap
            text: qsTr("安装需要管理员权限，软件只会启动随包附带的安装脚本，绝不会静默安装。确定现在安装吗？")
        }
    }

    SettingsDialog {
        id: driverInstallResultDialog
        tokens: root.tokens
        preferredWidth: 340 + root.tokens.dialogPadding * 2
        objectName: "quickSetupDriverInstallResultDialog"
        title: qsTr("安装结果")
        modal: true
        anchors.centerIn: parent
        standardButtons: Dialog.Ok

        UiLabel {
            tokens: root.tokens
            kind: bodyKind
            width: 340
            wrapMode: Text.WordWrap
            text: qsTr(root.driverInstallMessage)
        }
    }

    onClosed: SettingsController.cancelVoiceSetupVerification()

    Timer {
        interval: 400
        repeat: true
        running: root.opened && root.expandedIndex === 0
            && SettingsController.voiceSetupVerificationState !== "idle"
        onTriggered: SettingsController.refreshVoiceSetupVerification()
    }

    contentItem: ColumnLayout {
        spacing: 0

        ScrollView {
            id: setupScroll
            objectName: "quickSetupList"
            Layout.fillWidth: true
            // 高度跟着内容走，展开才长高；超过上限再滚动。
            Layout.preferredHeight: Math.min(setupList.implicitHeight, 420)
            clip: true
            contentWidth: availableWidth
            ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
            ScrollBar.vertical.policy: ScrollBar.AsNeeded

            ColumnLayout {
                id: setupList
                width: setupScroll.availableWidth
                spacing: root.tokens.spacingSmall

                Repeater {
                    model: root.setupTargets

                    delegate: Rectangle {
                        id: setupRow
                        required property var modelData
                        required property int index
                        readonly property bool expanded: root.expandedIndex === index

                        objectName: "quickSetupRow_" + index
                        Layout.fillWidth: true
                        implicitHeight: setupRowHeader.height
                            + (setupRow.expanded ? setupTimeline.implicitHeight : 0)
                        radius: root.tokens.cornerRadiusControl
                        // 收起时整块浮上变灰提示可点；展开后只有时间轴每一项单独有热区。
                        color: !setupRow.expanded && setupRowHover.hovered
                            ? root.tokens.surfaceMuted : root.tokens.surface
                        border.width: root.tokens.hairlineWidth
                        border.color: setupRow.expanded
                            ? root.tokens.borderStrong : root.tokens.cardBorder
                        clip: true

                        HoverHandler { id: setupRowHover }

                        Behavior on implicitHeight {
                            NumberAnimation { duration: 140; easing.type: Easing.OutCubic }
                        }

                        Item {
                            id: setupRowHeader
                            anchors.left: parent.left
                            anchors.right: parent.right
                            anchors.top: parent.top
                            height: 52

                            Rectangle {
                                id: setupRowIcon
                                anchors.left: parent.left
                                anchors.leftMargin: root.tokens.spacingMedium
                                anchors.verticalCenter: parent.verticalCenter
                                width: root.iconSize
                                height: root.iconSize
                                radius: root.tokens.cornerRadiusSmall
                                color: root.tokens.darkMode ? "#EBEBEB" : "#141414"
                                clip: true

                                Text {
                                    anchors.centerIn: parent
                                    text: setupRow.modelData.mark
                                    color: root.tokens.darkMode ? "#141414" : "#EBEBEB"
                                    font.pixelSize: root.iconSize * 0.54
                                    font.bold: true
                                }
                            }

                            Column {
                                id: setupRowLabels
                                anchors.left: setupRowIcon.right
                                anchors.leftMargin: root.iconGap
                                anchors.right: parent.right
                                anchors.rightMargin: root.tokens.spacingMedium
                                anchors.verticalCenter: parent.verticalCenter
                                spacing: 2

                                UiLabel {
                                    objectName: "quickSetupRowName_" + setupRow.index
                                    width: parent.width
                                    tokens: root.tokens
                                    kind: bodyKind
                                    text: setupRow.modelData.name
                                    elide: Text.ElideRight
                                }
                                UiLabel {
                                    width: parent.width
                                    tokens: root.tokens
                                    kind: noteKind
                                    text: qsTr("%1/%2 步")
                                        .arg(root.completedCount(setupRow.modelData.steps))
                                        .arg(root.totalStepCount(setupRow.modelData.steps))
                                }
                            }

                            // 整行头都是点击区：点一下展开，再点一下收起。
                            MouseArea {
                                objectName: "quickSetupRowToggle_" + setupRow.index
                                anchors.fill: parent
                                cursorShape: Qt.PointingHandCursor
                                Accessible.name: setupRow.modelData.name
                                onClicked: root.toggleRow(setupRow.index)
                            }
                        }

                        Item {
                            id: setupTimeline
                            anchors.left: parent.left
                            anchors.right: parent.right
                            anchors.top: setupRowHeader.bottom
                            anchors.leftMargin: root.tokens.spacingMedium
                            anchors.rightMargin: root.tokens.spacingMedium
                            implicitHeight: setupSteps.implicitHeight
                                + root.tokens.spacingMedium

                            Column {
                                id: setupSteps
                                width: parent.width

                                Repeater {
                                    model: setupRow.modelData.steps

                                    delegate: Item {
                                        id: setupStep

                                        required property var modelData
                                        required property int index
                                        readonly property bool last:
                                            index === setupRow.modelData.steps.length - 1
                                        // 需要用户手动完成、且前序步骤已就绪：圆点显示感叹号。
                                        readonly property bool manualPending:
                                            !!modelData.manual && !modelData.done
                                        // 还没做完的带动作步骤都可点：装驱动、打开官网、
                                        // 下载模型/插件、开启连接。
                                        readonly property bool actionPending:
                                            !!modelData.action && !modelData.done

                                        width: setupSteps.width
                                        // 文字放不下就换行，步高跟着文字长。
                                        height: Math.max(34,
                                            setupStepText.implicitHeight + 12)

                                        HoverHandler { id: setupStepHover }

                                        // 每一项自己的悬停热区。
                                        Rectangle {
                                            anchors.fill: parent
                                            radius: root.tokens.cornerRadiusSmall
                                            color: setupStepHover.hovered
                                                ? root.tokens.hover : "transparent"
                                        }

                                        // 时间轴连线：分两段画，行与行之间就不会因为该行
                                        // 高度不同（文字换行）而断开。
                                        // 上段：行首连到本行圆点上方。
                                        Rectangle {
                                            x: 14 - width / 2
                                            y: 0
                                            width: root.tokens.hairlineWidth
                                            height: setupStep.index > 0
                                                ? setupStep.height / 2 - 8 : 0
                                            visible: setupStep.index > 0
                                            color: root.tokens.border
                                        }
                                        // 下段：本行圆点下方连到行尾，接下一行的上段。
                                        Rectangle {
                                            x: 14 - width / 2
                                            y: setupStep.height / 2 + 8
                                            width: root.tokens.hairlineWidth
                                            height: setupStep.last ? 0
                                                : setupStep.height / 2 - 8
                                            visible: !setupStep.last
                                            color: root.tokens.border
                                        }

                                        // 圆点：做过的步骤显示对勾；需手动完成的步骤显示感叹号。
                                        // 中点对齐上方图标块的竖直中线。
                                        Rectangle {
                                            x: 6
                                            anchors.verticalCenter: parent.verticalCenter
                                            width: 16
                                            height: 16
                                            radius: width / 2
                                            color: setupStep.modelData.done || setupStep.manualPending
                                                ? root.tokens.accent : "transparent"
                                            border.width: root.tokens.hairlineWidth
                                            border.color: setupStep.modelData.done || setupStep.manualPending
                                                ? root.tokens.accent : root.tokens.borderStrong

                                            SvgIcon {
                                                anchors.centerIn: parent
                                                visible: setupStep.modelData.done
                                                name: "check"
                                                size: 10
                                                color: root.tokens.accentText
                                            }

                                            Text {
                                                anchors.centerIn: parent
                                                visible: setupStep.manualPending
                                                text: "!"
                                                font.pixelSize: 11
                                                font.bold: true
                                                color: root.tokens.accentText
                                            }
                                        }

                                        UiLabel {
                                            id: setupStepText
                                            anchors.left: parent.left
                                            anchors.leftMargin: root.stepTextIndent
                                            anchors.right: parent.right
                                            anchors.verticalCenter: parent.verticalCenter
                                            tokens: root.tokens
                                            kind: bodyKind
                                            text: setupStep.modelData.text
                                            wrapMode: Text.WordWrap
                                            color: setupStep.modelData.done
                                                ? root.tokens.textTertiary : root.tokens.textPrimary
                                        }

                                        // 带 action 的步骤可点；语音键建好以后还能重录。
                                        MouseArea {
                                            anchors.fill: parent
                                            visible: setupStep.modelData.action === "wetypeVoiceKey"
                                                || setupStep.modelData.action === "doubaoVoiceKey"
                                                || setupStep.modelData.action === "chatterflyVoiceKey"
                                                || setupStep.actionPending
                                            enabled: visible
                                            cursorShape: Qt.PointingHandCursor
                                            onClicked: {
                                                const action = setupStep.modelData.action
                                                if (action === "wetypeVoiceKey")
                                                    root.startWetypeVoiceKey()
                                                else if (action === "doubaoVoiceKey")
                                                    root.startDoubaoVoiceKey()
                                                else if (action === "chatterflyVoiceKey")
                                                    root.startChatterflyVoiceKey(setupStep.modelData.actionIndex)
                                                else if (action === "installInputDriver")
                                                    root.installInputDriver()
                                                else if (action === "openWetypeWebsite")
                                                    SettingsController.openWetypeWebsite()
                                                else if (action === "openDoubaoWebsite")
                                                    SettingsController.openDoubaoWebsite()
                                                else if (action === "openChatterflyWebsite")
                                                    SettingsController.openChatterflyWebsite()
                                                else if (action === "openVokieWebsite")
                                                    SettingsController.openVokieWebsite()
                                            }
                                        }
                                    }
                                }

                                ColumnLayout {
                                    width: parent.width
                                    visible: setupRow.index === 0
                                        && setupRow.expanded
                                        && SettingsController.activeRemoteProfile === "xiaomi-rc003"
                                    spacing: root.tokens.spacingSmall

                                    UiLabel {
                                        objectName: "wetypeVoiceCheckStatus"
                                        Layout.fillWidth: true
                                        Layout.leftMargin: root.stepTextIndent
                                        visible: text.length > 0
                                        tokens: root.tokens
                                        kind: noteKind
                                        wrapMode: Text.WordWrap
                                        text: root.voiceCheckMessage(SettingsController.voiceSetupVerificationState)
                                    }

                                    RowLayout {
                                        Layout.fillWidth: true
                                        Layout.leftMargin: root.stepTextIndent
                                        spacing: root.tokens.spacingSmall

                                        CompactButton {
                                            objectName: "wetypeVoiceCheckStart"
                                            tokens: root.tokens
                                            text: SettingsController.voiceSetupVerificationState === "idle"
                                                ? qsTr("试说一句") : qsTr("重新验证")
                                            onClicked: SettingsController.startVoiceSetupVerification()
                                        }

                                        CompactButton {
                                            objectName: "wetypeVoiceCheckConfirm"
                                            visible: SettingsController.voiceSetupVerificationState === "audio_delivered"
                                            tokens: root.tokens
                                            text: qsTr("已看到语音文字")
                                            onClicked: SettingsController.confirmVoiceSetupVerification()
                                        }

                                        CompactButton {
                                            objectName: "wetypeVoiceCheckCancel"
                                            visible: SettingsController.voiceSetupVerificationState !== "idle"
                                                && SettingsController.voiceSetupVerificationState !== "confirmed"
                                            tokens: root.tokens
                                            flat: true
                                            text: qsTr("取消")
                                            onClicked: SettingsController.cancelVoiceSetupVerification()
                                        }
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }

        UiLabel {
            objectName: "quickSetupVoiceBindingError"
            Layout.fillWidth: true
            Layout.topMargin: root.tokens.spacingSmall
            visible: root.voiceBindingError !== ""
            tokens: root.tokens
            kind: noteKind
            wrapMode: Text.WordWrap
            text: root.voiceBindingError
        }

        // 底栏：虚拟声卡（VB-CABLE）没装时提示先安装并重启。
        Rectangle {
            Layout.fillWidth: true
            Layout.topMargin: root.tokens.spacingMedium
            Layout.preferredHeight: root.tokens.hairlineWidth
            color: root.tokens.border
        }

        RowLayout {
            Layout.fillWidth: true
            Layout.topMargin: root.tokens.spacingMedium
            visible: !SettingsController.vbCableInstalled
            spacing: root.tokens.spacingMedium

            UiLabel {
                tokens: root.tokens
                kind: bodyKind
                Layout.fillWidth: true
                wrapMode: Text.WordWrap
                text: qsTr("未检测到虚拟声卡（VB-CABLE），要先安装虚拟声卡并重启电脑（如果只用 Vokie，不需要安装虚拟声卡）。")
            }

            CompactButton {
                tokens: root.tokens
                text: qsTr("安装虚拟声卡")
                onClicked: DiagnosticsController.launchVbCableSetup()
            }
        }

        UiLabel {
            Layout.fillWidth: true
            Layout.topMargin: SettingsController.vbCableInstalled
                ? root.tokens.spacingMedium : root.tokens.spacingSmall
            tokens: root.tokens
            kind: noteKind
            wrapMode: Text.WordWrap
            text: qsTr("在「语音 → 编辑语音键」管理快捷键和麦克风。Vokie 模式及其快捷键由插件提供。")
        }
    }
}
