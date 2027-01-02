import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import Qt.labs.platform as Platform
import OvbRc003Settings 1.0

ApplicationWindow {
    id: window
    readonly property string skinWindowTitle: tokens.skinController ? tokens.skinController.windowTitle : ""
    title: skinWindowTitle || SettingsController.applicationPresentationLabel
    width: 1160
    height: 680
    minimumWidth: 1080
    minimumHeight: 660
    visible: true
    color: tokens.background

    background: SkinLayer {
        slotId: "surfaces/window-bg"
        anchors.fill: parent
        tokens: window.tokens
        textureOpacity: 0.19
    }

    // 无边框窗口：标题区由 QML 绘制，拖动交给系统（startSystemMove），
    // 原生边框与圆角由 window_chrome_windows.py 处理。
    readonly property int titleBarHeight: tokens.titleBarHeight
    readonly property bool darkMode: tokens.darkMode
    property Tokens tokens: Tokens {}

    property bool phoneControllerAvailable: false
    signal openPhoneControllerRequested()

    function skinArtworkState(item) {
        if (!item || !item.visible || item.isolatedSkinPreview)
            return 0
        let state = item.skinRenderState || 0
        const items = item.children || []
        for (let i = 0; i < items.length && state < 2; ++i)
            state = Math.max(state, skinArtworkState(items[i]))
        return state
    }

    Timer {
        id: skinVisualConfirmation
        property int readyEpoch: -1
        interval: 35
        repeat: true
        running: !!window.tokens.skinController && window.tokens.skinController.renderingPending
        onRunningChanged: readyEpoch = -1
        onTriggered: {
            const appState = window.visible
                ? Math.max(window.skinArtworkState(window.contentItem),
                           window.skinArtworkState(window.background),
                           window.skinArtworkState(Overlay.overlay)) : 0
            const trayScene = window.trayMenuWindow
            const trayState = trayScene && trayScene.visible
                ? window.skinArtworkState(trayScene.contentItem) : 0
            const state = Math.max(appState, trayState)
            const controller = window.tokens.skinController
            const epoch = controller.presentationEpoch
            if (state === 2)
                controller.visualError(epoch, "")
            else if (state === 0 && readyEpoch === epoch)
                controller.visualReady(epoch)
            readyEpoch = state === 0 ? epoch : -1
        }
    }

    property bool initialDiagnosticsStarted: false
    property string applicationExitError: ""
    property string lifecycleErrorTitle: qsTr("操作未完成")
    property int pendingPageIndex: -1
    property bool pendingExitPrompt: false
    property bool pendingExitAutoSave: false
    property bool applicationExitInProgress: false

    // 最小化 / 隐藏到托盘（含关闭到托盘）：持续检测自动结束。
    onVisibilityChanged: function(visibility) {
        if (visibility === Window.Minimized || !visible) {
            if (SettingsController.keyDetectionActive)
                SettingsController.stopKeyDetection()
        }
    }

    // 按键页拖拽导入的中间态：暗罩和提示卡分两层，
    // 卡片不跟着遮罩一起变透明，文字才清楚。
    readonly property bool mappingImportDragActive: mappingImportDropArea.containsDrag
    readonly property string mappingImportTargetName:
        buttonsPageLoader.item ? (buttonsPageLoader.item.mappingBundleTargetName || "") : ""

    function restoreWindow() {
        // 隐藏到托盘或最小化后都要能重新显示
        if (!window.visible || window.visibility === Window.Minimized)
            window.showNormal()
        window.raise()
        window.requestActivate()
        SettingsController.refreshBridgeState()
    }

    function toggleMaximized() {
        if (window.visibility === Window.Maximized)
            window.showNormal()
        else
            window.showMaximized()
    }

    function buttonsPage() {
        return buttonsPageLoader.status === Loader.Ready
            ? buttonsPageLoader.item : null
    }

    function ensureButtonsPage() {
        buttonsPageLoader.active = true
    }

    function voicePage() {
        return voicePageLoader.status === Loader.Ready
            ? voicePageLoader.item : null
    }

    function currentPageItem() {
        if (tabBar.currentIndex === 0)
            return devicePage
        if (tabBar.currentIndex === 1)
            return buttonsPage()
        if (tabBar.currentIndex === 3)
            return mousePageLoader.item
        if (tabBar.currentIndex === 4)
            return settingsPage
        return voicePage()
    }

    function currentPageFirstFocusItem() {
        const page = currentPageItem()
        return page ? page.firstFocusItem : null
    }

    function currentPageLastFocusItem() {
        const page = currentPageItem()
        return page ? page.lastFocusItem : null
    }

    function hasPendingMappingDraft() {
        const page = buttonsPage()
        return page ? page.hasPendingEditorDraft : false
    }

    function settleInputUiAfterStop() {
        const mappingPage = buttonsPage()
        if (mappingPage)
            mappingPage.settleInputUiAfterStop()
        const voice = voicePage()
        if (voice)
            voice.settleInputUiAfterStop()
    }

    function showLifecycleError(title, message) {
        restoreWindow()
        lifecycleErrorTitle = title
        applicationExitError = message
        exitFailedDialog.open()
    }

    function requestPage(index) {
        if (index < 0 || index > 4 || index === tabBar.currentIndex
                || SettingsController.settingsSaveBusy
                || unsavedExitDialog.exitCommitInProgress
                || window.applicationExitInProgress)
            return
        pendingExitPrompt = false
        pendingExitAutoSave = false
        if (SettingsController.inputCaptureInUse) {
            pendingPageIndex = index
            if (!SettingsController.stopInputCapture()) {
                pendingPageIndex = -1
                showLifecycleError(
                    qsTr("无法切换页面"),
                    qsTr("无法停止正在进行的按键录入或检测。"))
            }
            return
        }
        settleInputUiAfterStop()
        pendingPageIndex = -1
        // 离开按键页前先把编辑面板直接藏起来（不改页面布局），
        // 这样切页那一帧不会看到面板跟着滑出去。
        const currentPage = buttonsPage()
        if (currentPage && tabBar.currentIndex === 1 && index !== 1)
            currentPage.hideEditorForPageSwitch()
        tabBar.currentIndex = index
    }

    function openUnsavedExitPrompt() {
        settleInputUiAfterStop()
        pendingExitPrompt = false
        pendingExitAutoSave = false
        unsavedExitDialog.saveAttempted = false
        unsavedExitDialog.open()
    }

    function requestWindowHide() {
        SettingsController.prepareForWindowHide()
    }

    function beginApplicationExit() {
        window.applicationExitInProgress = true
        window.hide()
        SettingsController.requestApplicationExit()
    }

    function requestFullExit() {
        if (unsavedExitDialog.exitCommitInProgress
                || window.applicationExitInProgress)
            return
        if (SettingsController.settingsSaveBusy) {
            window.beginApplicationExit()
            return
        }
        const pendingDraft = hasPendingMappingDraft()
        const autoSaveBeforeExit =
            SettingsController.canAutoSaveMappingBeforeExit() && !pendingDraft
        if (SettingsController.settingsDirty || pendingDraft) {
            restoreWindow()
            pendingPageIndex = -1
            if (SettingsController.inputCaptureInUse) {
                pendingExitPrompt = !autoSaveBeforeExit
                pendingExitAutoSave = autoSaveBeforeExit
                if (!SettingsController.stopInputCapture()) {
                    pendingExitPrompt = false
                    pendingExitAutoSave = false
                    SettingsController.cancelPendingMaintenanceExit()
                    showLifecycleError(
                        qsTr("无法准备退出"),
                        qsTr("无法停止正在进行的按键录入或检测。"))
                }
            } else if (autoSaveBeforeExit) {
                saveAndExit()
            } else {
                openUnsavedExitPrompt()
            }
            return
        }
        window.beginApplicationExit()
    }

    function saveAndExit() {
        const page = buttonsPage()
        if (page && !page.commitPendingEditorDraft())
            return
        unsavedExitDialog.saveAttempted = true
        unsavedExitDialog.exitCommitInProgress = true
        window.applicationExitInProgress = true
        window.hide()
        SettingsController.saveSettingsAndExit()
    }

    function discardAndExit() {
        const page = buttonsPage()
        if (page)
            page.discardPendingEditorDraft()
        unsavedExitDialog.exitCommitInProgress = true
        unsavedExitDialog.close()
        window.beginApplicationExit()
    }

    Component.onCompleted: {
        if (tokens.skinController) tokens.skinController.registerVisualConsumer()
        Qt.uiLanguage = tokens.uiLanguage
        if (SettingsController.startHidden)
            window.hide()
        SettingsController.startBridgeOnApplicationStart()
    }

    Connections {
        target: tokens
        function onUiLanguageChanged() { Qt.uiLanguage = tokens.uiLanguage }
    }



    onClosing: function(close) {
        if (SettingsController.applicationExitConfirmed) {
            close.accepted = true
            return
        }
        close.accepted = false
        if (SettingsController.closeBehavior === "quit") {
            window.requestFullExit()
        } else {
            window.requestWindowHide()
        }
    }

    Connections {
        target: SettingsController
        function onWindowRestoreRequested() { window.restoreWindow() }
        function onMaintenanceExitRequested() { window.requestFullExit() }
        function onApplicationExitReady() { Qt.quit() }
        function onApplicationExitFailed(message) {
            window.applicationExitInProgress = false
            unsavedExitDialog.exitCommitInProgress = false
            if (unsavedExitDialog.visible)
                unsavedExitDialog.close()
            window.restoreWindow()
            window.lifecycleErrorTitle = qsTr("无法完全退出")
            window.applicationExitError = message
            exitFailedDialog.open()
        }
        function onSaveSettingsAndExitFinished(saved) {
            if (!saved) {
                window.applicationExitInProgress = false
                unsavedExitDialog.exitCommitInProgress = false
                unsavedExitDialog.saveAttempted = true
                window.restoreWindow()
                if (!unsavedExitDialog.visible)
                    unsavedExitDialog.open()
            }
        }
        function onInputCleanupReady() {
            window.settleInputUiAfterStop()
            if (window.pendingExitPrompt) {
                window.openUnsavedExitPrompt()
                return
            }
            if (window.pendingExitAutoSave) {
                window.pendingExitAutoSave = false
                window.saveAndExit()
                return
            }
            if (window.pendingPageIndex >= 0) {
                const index = window.pendingPageIndex
                window.pendingPageIndex = -1
                tabBar.currentIndex = index
            }
        }
        function onInputCleanupFailed(message) {
            const exiting = window.pendingExitPrompt || window.pendingExitAutoSave
            window.pendingExitPrompt = false
            window.pendingExitAutoSave = false
            window.pendingPageIndex = -1
            if (exiting)
                SettingsController.cancelPendingMaintenanceExit()
            window.showLifecycleError(
                exiting ? qsTr("无法准备退出") : qsTr("无法切换页面"),
                message)
        }
        function onWindowHideReady() {
            window.settleInputUiAfterStop()
            window.hide()
        }
        function onWindowHideFailed(message) {
            window.restoreWindow()
            window.lifecycleErrorTitle = qsTr("无法隐藏窗口")
            window.applicationExitError = message
            exitFailedDialog.open()
        }


    }

    // 文件拖到窗口任意位置都接住，交给按键页处理（仅按键页启用）。
    DropArea {
        id: mappingImportDropArea
        objectName: "mappingImportDropArea"
        anchors.fill: parent
        enabled: tabBar.currentIndex === 1
            && buttonsPageLoader.item !== null
            && !SettingsController.configurationReadOnly
        onDropped: function(drop) {
            if (buttonsPageLoader.item)
                buttonsPageLoader.item.handleImportDrop(drop)
        }
    }

    // 拖文件进按键页时的整窗遮罩：铺满窗口，和弹窗那种压暗一致。
    // 必须挂在 Overlay 层并压到所有弹层之上：按键页的编辑抽屉本身也是弹层，
    // 留在普通内容层会被它盖住，拖拽提示就露不出来。
    Rectangle {
        id: mappingImportScrim
        objectName: "mappingImportScrim"
        parent: Overlay.overlay
        anchors.fill: parent
        z: 1000001
        visible: opacity > 0
        color: "#000000"
        opacity: window.mappingImportDragActive ? 0.42 : 0
        Behavior on opacity {
            NumberAnimation { duration: 140; easing.type: Easing.OutCubic }
        }
    }

    // 提示卡单独一层，不继承遮罩的不透明度，保证文字清楚。
    Rectangle {
        id: mappingImportHint
        objectName: "mappingImportHint"
        parent: Overlay.overlay
        anchors.centerIn: parent
        z: 1000002
        width: Math.min(Math.max(360, mappingImportHintColumn.implicitWidth + 48),
                        parent.width - 48)
        implicitHeight: mappingImportHintColumn.implicitHeight + 40
        radius: window.tokens.cornerRadiusCard
        color: window.tokens.surface
        border.width: window.tokens.hairlineWidth
        border.color: window.tokens.borderStrong
        visible: opacity > 0
        opacity: window.mappingImportDragActive ? 1 : 0
        // 轻轻弹一下，给"要接住文件"的反馈，不做整体放大。
        scale: window.mappingImportDragActive ? 1 : 0.95
        Behavior on opacity {
            NumberAnimation { duration: 140; easing.type: Easing.OutCubic }
        }
        Behavior on scale {
            NumberAnimation {
                duration: 180
                easing.type: Easing.OutBack
                easing.overshoot: 1.3
            }
        }

        ColumnLayout {
            id: mappingImportHintColumn
            anchors.centerIn: parent
            width: Math.min(implicitWidth, parent.width - 48)
            spacing: window.tokens.spacingTiny

            UiLabel {
                objectName: "mappingImportHintTitle"
                tokens: window.tokens
                kind: sectionTitleKind
                Layout.alignment: Qt.AlignHCenter
                color: window.tokens.textPrimary
                text: qsTr("松手导入按键配置")
            }
            UiLabel {
                objectName: "mappingImportHintNote"
                tokens: window.tokens
                kind: bodyKind
                Layout.alignment: Qt.AlignHCenter
                wrapMode: Text.NoWrap
                color: window.tokens.textSecondary
                text: qsTr("将覆盖「%1」当前的按键映射")
                    .arg(window.mappingImportTargetName)
            }
        }
    }



    SettingsDialog {
        id: unsavedExitDialog
        tokens: window.tokens
        objectName: "unsavedExitDialog"
        anchors.centerIn: parent
        modal: true
        popupType: Popup.Item
        title: saveAttempted
            ? qsTr("设置保存失败")
            : window.hasPendingMappingDraft()
                ? qsTr("按键编辑尚未完成") : qsTr("设置尚未保存")
        standardButtons: Dialog.NoButton
        property bool saveAttempted: false
        property bool exitCommitInProgress: false
        onClosed: {
            if (!exitCommitInProgress && !window.applicationExitInProgress)
                SettingsController.cancelPendingMaintenanceExit()
        }
        dismissalEnabled: !SettingsController.settingsSaveBusy && !exitCommitInProgress
        width: Math.min(430, window.width - 32)

        contentItem: ColumnLayout {
            spacing: window.tokens.spacingLarge

            UiLabel {
                tokens: window.tokens
                kind: bodyKind
                Layout.fillWidth: true
                wrapMode: Text.WordWrap
                text: SettingsController.settingsSaveBusy
                    ? qsTr("正在保存设置，请稍候…")
                    : unsavedExitDialog.exitCommitInProgress
                        ? qsTr("设置已保存，正在完全退出…")
                        : unsavedExitDialog.saveAttempted
                            && SettingsController.errorMessage.length > 0
                            ? qsTr(SettingsController.errorMessage)
                            : qsTr("退出前要保存当前设置吗？")
                color: unsavedExitDialog.saveAttempted
                    && SettingsController.errorMessage.length > 0
                    && !SettingsController.settingsSaveBusy
                    && !unsavedExitDialog.exitCommitInProgress
                    ? window.tokens.errorColor : window.tokens.textPrimary
            }

            RowLayout {
                Layout.fillWidth: true
                spacing: window.tokens.spacingSmall
                Item { Layout.fillWidth: true }
                CompactButton {
                    objectName: "cancelUnsavedExitButton"
                    tokens: window.tokens
                    text: qsTr("取消")
                    enabled: !SettingsController.settingsSaveBusy
                        && !unsavedExitDialog.exitCommitInProgress
                    onClicked: {
                        unsavedExitDialog.saveAttempted = false
                        unsavedExitDialog.close()
                    }
                }
                CompactButton {
                    objectName: "discardUnsavedExitButton"
                    tokens: window.tokens
                    text: qsTr("不保存并退出")
                    enabled: !SettingsController.settingsSaveBusy
                        && !unsavedExitDialog.exitCommitInProgress
                    onClicked: window.discardAndExit()
                }
                CompactButton {
                    objectName: "saveUnsavedExitButton"
                    tokens: window.tokens
                    text: SettingsController.settingsSaveBusy
                        ? qsTr("保存中…") : qsTr("保存并退出")
                    highlighted: true
                    enabled: !SettingsController.settingsSaveBusy
                        && !unsavedExitDialog.exitCommitInProgress
                    onClicked: window.saveAndExit()
                }
            }
        }
    }

    SettingsDialog {
        id: exitFailedDialog
        tokens: window.tokens
        preferredWidth: 360 + tokens.dialogPadding * 2
        objectName: "exitFailedDialog"
        anchors.centerIn: parent
        modal: true
        title: window.lifecycleErrorTitle
        standardButtons: Dialog.Ok
        Label {
            width: 360
            text: window.applicationExitError
            wrapMode: Text.Wrap
            color: window.tokens.textPrimary
        }
    }

    // 托盘菜单的行与分隔线：与设置界面同一套 tokens 的自绘样式，
    // 不用系统默认菜单。
    component TrayMenuAction: Rectangle {
        id: trayMenuActionRoot
        property string label: ""
        property bool danger: false
        property bool protectedAppearance: false
        property string iconName: ""
        Accessible.role: Accessible.MenuItem
        Accessible.name: label
        Accessible.onPressAction: if (enabled) triggered()
        signal triggered()
        width: 216
        height: 34
        radius: window.tokens.cornerRadiusControl
        color: protectedAppearance
            ? (actionHover.containsMouse ? "#e7e7e7" : "#ffffff")
            : enabled && actionHover.containsMouse ? window.tokens.hover : "transparent"

        SkinLayer {
            tokens: window.tokens
            slotId: trayMenuActionRoot.protectedAppearance ? "" : "menu/item-"
                + (!trayMenuActionRoot.enabled ? "disabled" : actionHover.containsMouse ? "hover" : "normal")
            textureOpacity: 0.25
        }
        SvgIcon {
            anchors.verticalCenter: parent.verticalCenter
            anchors.left: parent.left
            anchors.leftMargin: 10
            name: trayMenuActionRoot.iconName
            visible: name.length > 0
            skinTokens: window.tokens
            size: 14
            color: window.tokens.textSecondary
        }

        Text {
            anchors.verticalCenter: parent.verticalCenter
            anchors.left: parent.left
            anchors.leftMargin: trayMenuActionRoot.iconName.length ? 32 : 10
            text: trayMenuActionRoot.label
            textFormat: Text.PlainText
            color: trayMenuActionRoot.protectedAppearance ? "#121212" : !trayMenuActionRoot.enabled
                ? window.tokens.disabledText
                : (trayMenuActionRoot.danger
                    ? window.tokens.errorColor : window.tokens.textPrimary)
            font.family: window.tokens.fontFamily
            font.pixelSize: window.tokens.fontSizeBody
        }
        MouseArea {
            id: actionHover
            anchors.fill: parent
            hoverEnabled: true
            cursorShape: Qt.PointingHandCursor
            onClicked: trayMenuActionRoot.triggered()
        }
    }

    component TrayMenuSeparator: Rectangle {
        width: 216
        height: 1
        color: window.tokens.line
    }

    Platform.SystemTrayIcon {
        id: systemTrayIcon
        objectName: "systemTrayIcon"
        icon.source: SettingsController.trayIconSource
        visible: Qt.platform.os !== "osx" && available && icon.source.toString().length > 0
        tooltip: SettingsController.trayTooltip
        onActivated: function(reason) {
            if (reason !== Platform.SystemTrayIcon.Context)
                window.restoreWindow()
            else
                window.showTrayMenu()
        }
    }

    // 托盘右键菜单：自绘无边框弹出窗（Qt.Popup），样式跟随设置界面的
    // 深浅色 tokens，替代系统默认菜单 UI。窗口必须用 createObject(null)
    // 建成独立顶层窗口：声明在 ApplicationWindow 里会变成它的子窗口，
    // 主窗口隐藏到托盘时子窗口也跟着隐藏，右键就弹不出菜单来。
    property var trayMenuWindow: null

    function showTrayMenu() {
        if (trayMenuWindow === null)
            trayMenuWindow = trayMenuComponent.createObject(null)
        if (trayMenuWindow !== null)
            trayMenuWindow.toggleAtCursor()
    }

    Component {
        id: trayMenuComponent
        Window {
            id: trayMenuWindowRoot
            objectName: "trayMenuWindow"
            visible: false
            flags: Qt.Popup | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
            color: "transparent"
            width: trayMenuPanel.width
            height: trayMenuPanel.height

            function toggleAtCursor() {
                if (visible) {
                    close()
                    return
                }
                const cursor = SettingsController.cursorPosition()
                const screen = trayMenuWindowRoot.Screen
                // 垂直：任务栏一般在屏幕下缘，菜单底部贴着光标上方一点；
                // 水平：菜单从光标右侧弹出，贴着屏幕右缘放不下时退回左侧，
                // 再夹进当前屏幕的可用区域，任何光标位置都不出屏。
                const pad = window.tokens.spacingSmall
                x = Math.round(Math.max(
                    screen.virtualX + pad,
                    Math.min(cursor.x + pad,
                        screen.virtualX + screen.desktopAvailableWidth
                            - trayMenuPanel.width - pad)))
                y = Math.round(Math.max(
                    screen.virtualY + pad,
                    Math.min(cursor.y - trayMenuPanel.height - pad,
                        screen.virtualY + screen.desktopAvailableHeight
                            - trayMenuPanel.height - pad)))
                visible = true
            }

            // 点击菜单以外或切到别的窗口就收起：popup 失去激活即关闭；
            // callLater 避免在刚弹出的当帧误判成非激活。
            onActiveChanged: {
                if (!active && visible)
                    Qt.callLater(function() {
                        if (!trayMenuWindowRoot.active)
                            trayMenuWindowRoot.close()
                    })
            }

            Rectangle {
                id: trayMenuPanel
                focus: true
                Keys.onEscapePressed: trayMenuWindowRoot.close()
                width: trayMenuColumn.width + 2 * 8
                height: trayMenuColumn.height + 2 * 8
                radius: window.tokens.cornerRadiusCard
                color: window.tokens.darkMode ? "#1f1f1f" : "#f7f7f8"
                border.width: 1
                border.color: window.tokens.darkMode
                    ? "#3a3a3a" : "#d9d9dc"

                SkinLayer {
                    tokens: window.tokens
                    slotId: "surfaces/menu"
                    textureOpacity: 0.22
                }

                Column {
                    id: trayMenuColumn
                    x: 8
                    y: 8
                    spacing: 2

                    TrayMenuAction {
                        objectName: "trayMenuOpenWindow"
                        iconName: window.tokens.hasCustomSkin ? "external" : ""
                        label: qsTr("打开%1").arg(
                            SettingsController.applicationDisplayName)
                        onTriggered: {
                            trayMenuWindowRoot.close()
                            window.restoreWindow()
                        }
                    }
                    TrayMenuAction {
                        objectName: "trayMenuBridgeToggle"
                        enabled: !SettingsController.bridgeLaunchBusy
                            && SettingsController.bridgeLaunchPhase !== "stopping"
                            && !SettingsController.configurationReadOnly
                            && !DiagnosticsController.vbCableTestRunning
                            && !DiagnosticsController.driverActionRunning
                            && !SettingsController.voiceHotkeyBusy
                            && !SettingsController.endpointPreflightBusy
                        label: SettingsController.bridgeLaunchPhase === "stopping"
                            ? qsTr("服务停止中…")
                            : SettingsController.bridgeRunning
                              ? qsTr("关闭服务")
                              : SettingsController.bridgeLaunchBusy
                                ? qsTr("服务启动中…") : qsTr("启动服务")
                        onTriggered: {
                            trayMenuWindowRoot.close()
                            if (SettingsController.bridgeRunning)
                                SettingsController.stopBridge()
                            else
                                SettingsController.startBridge()
                        }
                    }
                    TrayMenuAction {
                        objectName: "trayMenuReconnect"
                        iconName: window.tokens.hasCustomSkin ? "refresh" : ""
                        visible: SettingsController.bridgeReconnectAvailable
                        enabled: !SettingsController.bridgeReconnectBusy
                        label: SettingsController.bridgeReconnectBusy
                            ? qsTr("正在重新连接…") : qsTr("重新连接")
                        onTriggered: {
                            trayMenuWindowRoot.close()
                            SettingsController.reconnectBridgeNow()
                        }
                    }
                    TrayMenuSeparator {}
                    TrayMenuAction {
                        objectName: "trayRestoreAppearance"
                        visible: window.tokens.skinController !== null
                        protectedAppearance: true
                        label: window.tokens.uiLanguage === "en"
                            ? "Restore default appearance" : "恢复默认外观"
                        onTriggered: {
                            trayMenuWindowRoot.close()
                            window.tokens.skinController.restoreDefault()
                        }
                    }
                    TrayMenuAction {
                        objectName: "trayMenuFullExit"
                        danger: true
                        protectedAppearance: true
                        label: qsTr("完全退出")
                        onTriggered: {
                            trayMenuWindowRoot.close()
                            window.requestFullExit()
                        }
                    }
                }
            }
        }
    }

    onFrameSwapped: {
        if (!initialDiagnosticsStarted) {
            initialDiagnosticsStarted = true
            DiagnosticsController.startInitialDiagnostics()
        }
    }
    font.family: tokens.fontFamily

    palette.window: tokens.background
    palette.windowText: tokens.textPrimary
    palette.button: tokens.surfaceMuted
    palette.buttonText: tokens.textPrimary
    palette.base: tokens.fieldBackground
    palette.text: tokens.textPrimary
    palette.highlight: tokens.accent
    palette.highlightedText: tokens.accentText

    Timer {
        id: bridgeStatusRefreshTimer
        objectName: "bridgeStatusRefreshTimer"
        // 托盘徽章要跟着语音模式走，轮询必须足够密才能跟手。
        interval: SettingsController.bridgeLaunchPhase === "saving"
            || SettingsController.bridgeLaunchPhase === "starting"
            || SettingsController.bridgeLaunchPhase === "waiting"
            || SettingsController.bridgeLaunchPhase === "reconnecting"
            ? 500 : 600
        repeat: true
        running: true
        onTriggered: SettingsController.refreshBridgeState()
    }

    Timer {
        id: windowRestoreRequestTimer
        objectName: "windowRestoreRequestTimer"
        interval: 150
        repeat: true
        running: true
        onTriggered: SettingsController.pollWindowRestoreRequest()
    }

    Timer {
        id: bridgeLaunchPollTimer
        objectName: "bridgeLaunchPollTimer"
        interval: 150
        repeat: true
        running: SettingsController.bridgeLaunchBusy
        onTriggered: SettingsController.pollBridgeLaunch()
    }

    onActiveChanged: {
        if (active) SettingsController.refreshBridgeState()
    }

    Item {
        id: tabBar
        objectName: "tabBar"
        visible: false
        property int currentIndex: 0
        onCurrentIndexChanged:
            SettingsController.activePageIndex = currentIndex
    }

    // ── 窗口外壳：左侧 72px 导航整列 + 上方 72px 标题区 ──
    Row {
        id: shell
        objectName: "clientShell"
        anchors.fill: parent
        spacing: 0

        Rectangle {
            id: navigationBar
            objectName: "navigationBar"
            width: window.tokens.navigationWidth
            height: parent.height
            color: window.tokens.sidebar
            enabled: !SettingsController.settingsSaveBusy
                && !unsavedExitDialog.exitCommitInProgress
                && !window.applicationExitInProgress

            Rectangle {
                anchors.right: parent.right
                anchors.top: parent.top
                anchors.bottom: parent.bottom
                width: window.tokens.structuralDividerWidth
                color: window.tokens.border
            }

            SkinLayer {
                tokens: window.tokens
                slotId: "surfaces/sidebar"
                id: sidebarTexture
                textureOpacity: 0.13
            }
            Rectangle {
                anchors.fill: appLogo
                visible: sidebarTexture.hasTexture
                color: "#161616"
                radius: 8
            }

            Image {
                id: appLogo
                objectName: "appLogo"
                x: 52
                y: 16
                width: 64
                height: 64
                source: window.darkMode
                    ? "assets/brand-mark-dark.svg" : "assets/brand-mark.svg"
                visible: !sidebarAppMark.hasTexture
                sourceSize.width: width * Screen.devicePixelRatio
                sourceSize.height: height * Screen.devicePixelRatio
                smooth: true
                fillMode: Image.PreserveAspectFit
                Accessible.name: qsTr("ButtonPoint 标记，瘫坐工作椅剪影")
            }
            SkinLayer {
                id: sidebarAppMark
                objectName: "skinAppMark"
                anchors.fill: appLogo
                tokens: window.tokens
                slotId: "app/icon"
                Accessible.name: SettingsController.applicationDisplayName
            }

            Column {
                id: navigationItems
                anchors.top: parent.top
                anchors.topMargin: 96
                anchors.left: parent.left
                anchors.right: parent.right
                spacing: 4

                NavButton {
                    id: deviceTabButton
                    objectName: "deviceTabButton"
                    tokens: window.tokens
                    text: qsTr("设备")
                    iconName: "link"
                    checked: tabBar.currentIndex === 0
                    onPressed: window.requestPage(0)
                    Accessible.name: text
                    KeyNavigation.tab: mappingTabButton
                }
                NavButton {
                    id: mappingTabButton
                    objectName: "mappingTabButton"
                    tokens: window.tokens
                    text: qsTr("按键")
                    iconName: "keys"
                    checked: tabBar.currentIndex === 1
                    onPressed: window.requestPage(1)
                    Accessible.name: text
                    KeyNavigation.tab: voiceTabButton
                    KeyNavigation.backtab: deviceTabButton
                }
                NavButton {
                    id: voiceTabButton
                    objectName: "voiceTabButton"
                    tokens: window.tokens
                    text: qsTr("语音")
                    iconName: "mic"
                    checked: tabBar.currentIndex === 2
                    onPressed: window.requestPage(2)
                    Accessible.name: text
                    KeyNavigation.backtab: mappingTabButton
                    KeyNavigation.tab: mouseTabButton
                }
                NavButton {
                    id: mouseTabButton
                    objectName: "mouseTabButton"
                    tokens: window.tokens
                    text: qsTr("指针")
                    iconName: "mouse"
                    checked: tabBar.currentIndex === 3
                    onPressed: window.requestPage(3)
                    Accessible.name: text
                    KeyNavigation.backtab: voiceTabButton
                    KeyNavigation.tab: settingsTabButton
                }
                NavButton {
                    id: settingsTabButton
                    objectName: "settingsTabButton"
                    tokens: window.tokens
                    text: qsTr("设置")
                    iconName: "sliders"
                    checked: tabBar.currentIndex === 4
                    onPressed: window.requestPage(4)
                    Accessible.name: text
                    KeyNavigation.backtab: mouseTabButton
                    KeyNavigation.tab: deviceTabButton
                }
            }

            // 共享选中竖条：切换页面时上下滑动到对应导航项（上下各留 12）
            Rectangle {
                id: navigationIndicator
                objectName: "navigationIndicator"
                readonly property Item target: [deviceTabButton, mappingTabButton, voiceTabButton, mouseTabButton, settingsTabButton][tabBar.currentIndex] || deviceTabButton
                x: 0
                y: navigationItems.y + target.y + 8
                width: 3
                height: Math.max(12, target.height - 16)
                topRightRadius: 3
                bottomRightRadius: 3
                color: window.tokens.hasCustomSkin ? "#ffffff" : window.tokens.sidebarAccent
                border.color: "#161616"
                border.width: window.tokens.hasCustomSkin ? 1 : 0
                Behavior on y { NumberAnimation { duration: 260; easing.type: Easing.OutCubic } }
            }

            BatteryGauge {
                id: remoteBatteryGauge
                objectName: "remoteBatteryGauge"
                anchors.horizontalCenter: parent.horizontalCenter
                anchors.bottom: parent.bottom
                anchors.bottomMargin: 16
                tokens: window.tokens
                level: SettingsController.remoteBatteryLevel
                visible: SettingsController.remoteBatteryLevel >= 0
            }
        }

        Column {
            width: shell.width - window.tokens.navigationWidth
            height: shell.height
            spacing: 0

            // 自绘标题栏：系统标题栏已由 DWM 去掉
            Item {
                id: titleBar
                objectName: "titleBar"
                width: parent.width
                height: window.titleBarHeight

                SkinLayer {
                    tokens: window.tokens
                    slotId: "surfaces/titlebar"
                    id: titleTexture
                    textureOpacity: 0.25
                }
                Rectangle {
                    anchors.fill: titleWordmark
                    anchors.margins: -4
                    visible: titleTexture.hasTexture
                    color: window.tokens.background
                    radius: 4
                }

                // 品牌字标（矢量），尺寸与配色沿用原标题文字
                ButtonPointWordmark {
                    objectName: "titleWordmark"
                    id: titleWordmark
                    anchors.left: parent.left
                    anchors.leftMargin: Qt.platform.os === "osx" ? 78 : 20
                    anchors.verticalCenter: parent.verticalCenter
                    markHeight: 10.5
                    color: window.tokens.textSecondary
                    labelText: window.skinWindowTitle || "ButtonPoint"
                    maximumLabelWidth: Math.min(
                        340,
                        Math.max(
                            0,
                            titleBar.width
                            - (windowControls.visible ? windowControls.width : 0)
                            - (Qt.platform.os === "osx" ? 98 : 70)
                        )
                    )
                    markSource: window.tokens.imageAsset("app/icon").source || "assets/brand-mark.svg"
                    artTokens: window.tokens
                    useTitleArt: true
                    Accessible.name: window.skinWindowTitle || SettingsController.applicationDisplayName
                }

                Item {
                    objectName: "titleBarDragArea"
                    anchors.fill: parent
                    anchors.leftMargin: Qt.platform.os === "osx" ? 78 : 0
                    anchors.rightMargin: windowControls.visible ? windowControls.width + 20 : 20

                    DragHandler {
                        target: null
                        acceptedButtons: Qt.LeftButton
                        onActiveChanged: if (active) window.startSystemMove()
                    }
                    TapHandler {
                        acceptedButtons: Qt.LeftButton
                        onDoubleTapped: window.toggleMaximized()
                    }
                }

                Row {
                    id: windowControls
                    visible: Qt.platform.os !== "osx"
                    anchors.right: parent.right
                    anchors.rightMargin: 20
                    anchors.verticalCenter: parent.verticalCenter
                    spacing: 2

                    TitleBarButton {
                        objectName: "minimizeWindowButton"
                        tokens: window.tokens
                        kind: "minimize"
                        onClicked: window.showMinimized()
                        Accessible.name: qsTr("最小化")
                    }
                    TitleBarButton {
                        objectName: "maximizeWindowButton"
                        tokens: window.tokens
                        kind: window.visibility === Window.Maximized ? "restore" : "maximize"
                        onClicked: window.toggleMaximized()
                        Accessible.name: window.visibility === Window.Maximized
                            ? qsTr("还原") : qsTr("最大化")
                    }
                    TitleBarButton {
                        objectName: "closeWindowButton"
                        tokens: window.tokens
                        kind: "close"
                        onClicked: window.close()
                        Accessible.name: qsTr("关闭")
                    }
                }
            }

            // 内容区
            Item {
                id: contentArea
                objectName: "contentArea"
                width: parent.width
                height: parent.height - window.titleBarHeight

                UiLabel {
                    objectName: "configurationWarning"
                    tokens: window.tokens
                    kind: noteKind
                    anchors.top: parent.top
                    anchors.left: parent.left
                    anchors.right: parent.right
                    anchors.leftMargin: window.tokens.pageHorizontalPadding
                    anchors.rightMargin: window.tokens.pageRightPadding
                    anchors.topMargin: visible ? 12 : 0
                    visible: SettingsController.configurationReadOnly
                    text: qsTr(SettingsController.configurationError)
                    wrapMode: Text.WordWrap
                }

                // 反馈的内容和计时由主窗口统一管理。按键和语音页为反馈留出一行。
                Popup {
                    id: globalStatusBar
                    objectName: "globalStatusBar"
                    readonly property bool feedbackBelongsToCurrentPage:
                        SettingsController.feedbackPageIndex === tabBar.currentIndex
                    readonly property bool hasError:
                        feedbackBelongsToCurrentPage
                        && SettingsController.errorMessage.length > 0
                    readonly property bool hasDirtySettings:
                        tabBar.currentIndex === 1 && SettingsController.mappingDirty
                    readonly property bool hasMessage:
                        feedbackBelongsToCurrentPage
                        && SettingsController.statusMessage.length > 0
                    readonly property bool hasStatus:
                        hasError || hasDirtySettings || hasMessage
                    readonly property bool hasKeyDetection:
                        tabBar.currentIndex === 1 && SettingsController.keyDetectionActive
                    readonly property bool canRetryMappingSave:
                        tabBar.currentIndex === 1 && SettingsController.mappingAutoSaveRetryAvailable
                    readonly property bool showFeedback:
                        (active && hasStatus) || hasKeyDetection || canRetryMappingSave
                    readonly property bool useInlineFeedback:
                        tabBar.currentIndex === 1 || tabBar.currentIndex === 2
                    readonly property string message: (hasError
                        ? qsTr(SettingsController.errorMessage)
                        : hasKeyDetection
                            ? (SettingsController.isRc003Device
                                ? qsTr(SettingsController.keyDetectionText)
                                : qsTr(SettingsController.keyDetectionText) + qsTr("；检测时不启动录音"))
                        : hasMessage
                            ? qsTr(SettingsController.statusMessage)
                        : canRetryMappingSave
                            ? qsTr("按键映射尚未保存")
                        : hasDirtySettings
                            ? qsTr("按键映射正在等待自动保存") : "").replace(/。+$/, "")
                    readonly property color messageColor: hasError
                        ? tokens.errorColor
                        : hasDirtySettings && !hasKeyDetection
                            ? tokens.voiceAccent : tokens.textSecondary
                    property bool active: false
                    parent: Overlay.overlay
                    z: 1000
                    modal: false
                    focus: false
                    closePolicy: Popup.NoAutoClose
                    padding: 0
                    leftInset: 0
                    rightInset: 0
                    topInset: 0
                    bottomInset: 0
                    x: Math.round(contentArea.mapToItem(null, contentArea.width / 2, 0).x
                        - width / 2)
                    y: Math.round(contentArea.mapToItem(null, 0, contentArea.height).y
                        - tokens.pageBottomPadding - 16 - height / 2)
                    width: Math.min(contentArea.width - 40, globalStatusText.width + 22)
                    height: 26
                    function reveal() {
                        if (!feedbackBelongsToCurrentPage && !hasDirtySettings)
                            return
                        active = true
                        statusDismissTimer.restart()
                    }
                    function dismiss() {
                        statusDismissTimer.stop()
                        active = false
                    }
                    visible: showFeedback && !useInlineFeedback
                    // Popup 默认会再画一层带阴影的圆角底，叠在胶囊下面像个双气泡
                    background: null
                    contentItem: Rectangle {
                        anchors.fill: parent
                        radius: height / 2
                        color: globalStatusBar.hasError ? tokens.accentSoft : tokens.surface
                        border.width: 1
                        border.color: globalStatusBar.hasError ? tokens.errorColor : tokens.line

                    // 反馈是“新发布”的才弹；只是切回页面不算新反馈
                    Connections {
                        target: SettingsController
                        function onStatusMessageChanged() {
                            globalStatusBar.reveal()
                        }
                        function onErrorMessageChanged() {
                            globalStatusBar.reveal()
                        }
                        function onMappingDirtyChanged() {
                            globalStatusBar.reveal()
                        }
                    }
                    Connections {
                        target: tabBar
                        function onCurrentIndexChanged() {
                            globalStatusBar.dismiss()
                        }
                    }

                    HoverHandler {
                        id: globalStatusHover
                        onHoveredChanged: {
                            if (hovered)
                                statusDismissTimer.stop()
                            else
                                statusDismissTimer.restart()
                        }
                    }
                    CompactToolTip {
                        tokens: window.tokens
                        active: globalStatusHover.hovered && globalStatusText.truncated
                        text: globalStatusText.text
                    }

                    Timer {
                        id: statusDismissTimer
                        interval: 5000
                        onTriggered: {
                            if (!globalStatusBar.hasError)
                                globalStatusBar.dismiss()
                        }
                    }

                        UiLabel {
                            id: globalStatusText
                            objectName: "globalStatusText"
                            tokens: window.tokens
                            kind: noteKind
                            width: Math.min(implicitWidth, 520)
                            // 默认 note 行高 1.32 会在字下方多留空，胶囊里看着偏上
                            lineHeight: 1
                            verticalAlignment: Text.AlignVCenter
                            anchors.centerIn: parent
                            text: globalStatusBar.message
                            color: globalStatusBar.messageColor
                            elide: Text.ElideRight
                            maximumLineCount: 1
                        }
                    }
                }

                Component {
                    id: inlineFeedbackContent
                    Rectangle {
                        implicitHeight: inlineStatusRow.implicitHeight + 12
                        radius: tokens.cornerRadiusControl
                        color: globalStatusBar.hasError ? tokens.accentSoft : tokens.surface
                        border.width: tokens.hairlineWidth
                        border.color: globalStatusBar.hasError ? tokens.errorColor : tokens.border

                        HoverHandler {
                            onHoveredChanged: {
                                if (hovered)
                                    statusDismissTimer.stop()
                                else
                                    statusDismissTimer.restart()
                            }
                        }

                        RowLayout {
                            id: inlineStatusRow
                            anchors.fill: parent
                            anchors.leftMargin: 10
                            anchors.rightMargin: 10
                            anchors.topMargin: 6
                            anchors.bottomMargin: 6
                            spacing: 8

                            UiLabel {
                                objectName: "inlineFeedbackText"
                                tokens: window.tokens
                                kind: noteKind
                                Layout.fillWidth: true
                                Layout.minimumWidth: 0
                                text: globalStatusBar.message
                                textFormat: Text.PlainText
                                color: globalStatusBar.messageColor
                                wrapMode: Text.Wrap
                            }

                            CompactLink {
                                objectName: "retryMappingAutoSaveButton"
                                tokens: window.tokens
                                visible: globalStatusBar.canRetryMappingSave
                                text: qsTr("重试保存")
                                onClicked: SettingsController.retryMappingAutoSave()
                            }
                        }
                    }
                }

                Item {
                    id: pageHost
                    anchors.top: parent.top
                    anchors.left: parent.left
                    anchors.right: parent.right
                    anchors.bottom: parent.bottom
                    anchors.topMargin: window.tokens.pageVerticalPadding
                    anchors.leftMargin: window.tokens.pageHorizontalPadding
                    anchors.rightMargin: window.tokens.pageRightPadding
                    anchors.bottomMargin: window.tokens.pageBottomPadding

                    SkinLayer {
                        tokens: window.tokens
                        slotId: "surfaces/page"
                        textureOpacity: 0.19
                    }

                    StackLayout {
                        id: pageStack
                        anchors.fill: parent
                        enabled: !SettingsController.settingsSaveBusy
                            && !unsavedExitDialog.exitCommitInProgress
                            && !window.applicationExitInProgress
                        currentIndex: tabBar.currentIndex

                        DevicePage {
                            id: devicePage
                            tokens: window.tokens
                            mouseControl: typeof MouseControlController === "undefined"
                                ? null : MouseControlController
                            backTabTarget: settingsTabButton
                            tabTarget: deviceTabButton
                            onOpenButtonsRequested: window.requestPage(1)
                        }
                        Loader {
                            id: buttonsPageLoader
                            objectName: "buttonsPageLoader"
                            active: tabBar.currentIndex === 1 || status === Loader.Ready
                            sourceComponent: Component {
                                ButtonsPage {
                                    enabled: !SettingsController.configurationReadOnly
                                    tokens: window.tokens
                                    feedbackContent: inlineFeedbackContent
                                    showFeedback: tabBar.currentIndex === 1 && globalStatusBar.showFeedback
                                    backTabTarget: voiceTabButton
                                    tabTarget: deviceTabButton
                                }
                            }
                        }
                        Loader {
                            id: voicePageLoader
                            objectName: "voicePageLoader"
                            active: tabBar.currentIndex === 2 || status === Loader.Ready
                            sourceComponent: Component {
                                VoicePage {
                                    enabled: !SettingsController.configurationReadOnly
                                    tokens: window.tokens
                                    feedbackContent: inlineFeedbackContent
                                    showFeedback: tabBar.currentIndex === 2 && globalStatusBar.showFeedback
                                    backTabTarget: voiceTabButton
                                    tabTarget: deviceTabButton
                                    onOpenDeviceRequested: window.requestPage(0)
                                    onOpenButtonsRequested: window.requestPage(1)
                                }
                            }
                        }
                        Loader {
                            id: mousePageLoader
                            objectName: "mousePageLoader"
                            active: tabBar.currentIndex === 3 || status === Loader.Ready
                            sourceComponent: Component {
                                MouseControlPage {
                                    tokens: window.tokens
                                    backTabTarget: mouseTabButton
                                    tabTarget: settingsTabButton
                                    onRequestDevicePage: window.requestPage(0)
                                }
                            }
                        }
                        SettingsPage {
                            id: settingsPage
                            tokens: window.tokens
                            appearancePageActive: tabBar.currentIndex === 4
                            backTabTarget: settingsTabButton
                            tabTarget: deviceTabButton
                        }
                    }
                }
            }
        }
    }

}
