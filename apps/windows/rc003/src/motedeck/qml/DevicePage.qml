import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Dialogs
import QtQuick.Effects
import QtQuick.Shapes
import OvbRc003Settings 1.0

Item {
    id: root
    property var tokens
    property QtObject mouseControl: null
    property var backTabTarget: null
    property var tabTarget: null
    readonly property var firstFocusItem: openBluetoothSettingsButton
    readonly property var lastFocusItem: selectRemoteButton
    readonly property int deviceStateColumnWidth: 96
    readonly property int deviceActionColumnWidth: tokens.buttonWidth4Chars
    signal openButtonsRequested()

    function checkResult(checkId) {
        const rows = DiagnosticsController.checkResults
        for (var i = 0; i < rows.length; i++) {
            if (String(rows[i].checkId) === checkId)
                return rows[i]
        }
        return null
    }

    // 红/黄都是需要用户接手才能恢复的状态：此时横幅右上角给出「求助 AI」
    // 入口。绿（已连接）、灰（未检查/等待就绪）和未选设备都不算卡住；
    // 「未连接」只是遥控器关机/断开了，等它回来接上即可，同样不算卡住。
    readonly property bool deviceStateStuck: {
        const code = currentDeviceStateCode()
        return code !== "paired" && code !== "unchecked"
            && code !== "pending" && code !== "unselected"
            && code !== "disconnected"
    }

    // 万能求助提示词：项目仓库、当前状态快照、日志分流口诀、提权专项和
    // 分层排查清单，一次性交给 AI，让它能按步骤接手排查。
    function aiHelpPromptText() {
        if (Qt.platform.os === "linux") {
            return [
                qsTr("请排查 ButtonPoint Linux 客户端。先读日志和只读环境检查结果，不要改权限、重配对或重启其它应用。"),
                qsTr("应用版本：%1；当前设备：%2；连接状态：%3；输入捕获：%4；注入通道：%5。")
                    .arg(SettingsController.applicationVersion).arg(SettingsController.activeRemoteLabel)
                    .arg(currentDeviceStateText()).arg(SettingsController.hidTapState).arg(SettingsController.rawInputState),
                qsTr("使用 python -m motedeck --linux-runtime-check 检查 BlueZ 系统总线、配对记录、当前用户的 evdev/uinput 权限及音频服务器；缺少条件不能当作通过。"),
                qsTr("日志位于当前 XDG 配置目录的 ButtonPoint 私有配置下，可通过设置页打开日志位置。给出时间和关键行；不要收集原始蓝牙地址或键盘输入内容。"),
                qsTr("语音目标应选择 ButtonPoint Virtual Microphone；它不是 Windows 的 VB-CABLE。请区分音频流、Linux 识别程序、快捷键与真实文字插入，未实测的步骤保持未验证。"),
                qsTr("按权限、选中设备、事件捕获、共享手势引擎、uinput 注入、目标应用的顺序排查。未知键码、输入丢失或清理未确认时停止，不能靠合成点击或放宽权限绕过。"),
                qsTr("不要使用 Windows 注册表、UAC 或管理员驱动安装步骤；最终说明已确认原因、证据、未验证项及需要修复的代码。")
            ].join("\n")
        }
        return [
            qsTr("你好，请帮我排查 ButtonPoint（小米或谷歌蓝牙遥控器的 Windows 客户端）无法正常接收遥控器按键的问题。"),
            qsTr("项目仓库在 GitHub：ButtonPoint（PySide6/QML 桌面应用，客户端核心逻辑在 apps/windows/rc003/src/motedeck 目录，含后台服务 bridge 和按键注入模块）。本机是安装版、没有源码；如果日志指向代码问题，请给出结论和日志证据（时间+关键行），我来转给开发者，不要让我改代码。"),
            qsTr("应用版本：%1；当前设备：%2（型号由软件按蓝牙广播名/GATT 型号串实际读取，分不清时由我手选，可能与实物不符）。")
                .arg(SettingsController.applicationVersion).arg(SettingsController.activeRemoteLabel),
            qsTr("当前状态快照：界面显示=%1；服务进程运行=%2；服务已连接遥控器=%3；按键注入通道=%4；标准输入通道=%5。")
                .arg(currentDeviceStateText()).arg(SettingsController.bridgeRunning)
                .arg(SettingsController.bridgeConnected).arg(SettingsController.hidTapState)
                .arg(SettingsController.rawInputState),
            qsTr("日志文件在 %LOCALAPPDATA%\\ClickPilot\\logs\\（app.log、hid-helper.log），请先读日志再下结论。"),
            qsTr("排查规则：按键要过几道关才能到达目标应用。每一步先告诉我要做什么，一步一步来，不要一次性丢一堆命令。"),
            qsTr("第 0 步（永远先做）：在两个日志文件里搜 PhysicalKeyInUseError、injection_attempt_id、hid_copy_health、connect_gatt、waiting_neutral、cleanup_pending、ERROR、Traceback，以及“服务无法在此时接受控制信息”，告诉我命中哪些，再按下面分类排查。"),
            qsTr("【专项】仅当界面显示「待启动服务」/「未完成管理员授权」，或启动服务、以管理员身份运行报“服务无法在此时接受控制信息”时才进入（否则跳过）。这是提权通道问题，按顺序走："),
            qsTr("1. 查注册表：reg query \"HKLM\\SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\Policies\\System\"，看 EnableLUA、ConsentPromptBehaviorAdmin、FilterAdministratorToken 三个值（EnableLUA=0x1、ConsentPromptBehaviorAdmin=0x5 是正常；FilterAdministratorToken=1 是已知元凶之一）。"),
            qsTr("2. 让我重启电脑试一次（Appinfo 审批服务卡死，重启即活）。"),
            qsTr("3. 重启后无效、管理员命令行还报“服务无法在此时接受控制信息”→ 走恢复环境：开始菜单按住 Shift 点重启 → 疑难解答 → 高级选项 → 命令提示符（恢复环境权限全开）。先 dir C:\\Windows / dir D:\\Windows 确认系统盘符（恢复环境里盘符可能变），再 reg load HKLM\\TEMP <系统盘>\\Windows\\System32\\config\\SOFTWARE 离线加载，把 FilterAdministratorToken 改回 0；顺带 reg load HKLM\\SYSTMP <系统盘>\\Windows\\System32\\config\\SYSTEM 查 Services\\Appinfo 的 Start（0x4 是被禁用，改回 3），改完 reg unload HKLM\\TEMP 和 reg unload HKLM\\SYSTMP 卸载，退出重启。"),
            qsTr("4. 回到系统后跑 sfc /scannow 修系统文件（蓝牙栈异常也可能被它顺带修好）。"),
            qsTr("5. 检查杀毒软件是否拦截了 helper 程序启动（查杀软隔离/拦截记录，把安装目录加白名单）。"),
            qsTr("【主分类】服务正常运行但按键没反应时，按此排查："),
            qsTr("一、遥控器和蓝牙链路（收不到事件）：遥控器没电/深度休眠→换电池或按键唤醒再试；配对记录损坏或被删→删除配对重连；蓝牙适配器省电/驱动异常→设备管理器关闭“允许计算机关闭此设备以节约电源”；Bluetooth Support Service 未运行→启动并设为自动；日志反复出现 connect_gatt ConnectionError→跑 sfc /scannow；距离远/2.4G 干扰→靠近主机、远离 USB3.0 设备再试。"),
            qsTr("二、ButtonPoint 应用层（收到了但没处理）：日志里 hid_copy_health 心跳的 injection_attempt_id 长时间不变 + 反复 PhysicalKeyInUseError = 拦截会话挂死（已知软件 bug，表现为时好时坏、过阵子自己恢复）→ 重启 ButtonPoint 绕过，不要折腾系统设置；日志出现 cleanup_pending 长期不释放 = 语音键状态锁死（已上报）→ 重启 ButtonPoint 绕过；部分按键行为不对（某些键没反应/功能错乱）且设备名可能与实物不符 = 型号判错导致映射不对 → 用设备页的型号确认功能改对型号；界面“未选择设备”或选择报错 → 设备页重新“选择设备”。"),
            qsTr("三、注入到达目标应用（注入了但应用没收到）：目标应用以管理员身份运行会吞掉低权限注入 → 改为普通权限；目标应用在后台没焦点 → 点一下目标应用窗口再按；快捷键被截图工具/输入法/其他全局热键抢占 → 换一个快捷键试试；游戏独占全屏 → 改为无边框窗口。"),
            qsTr("四、语音链路特有（按键活了但没有声音）：声音设置里找不到 CABLE Output → 重装虚拟声卡驱动；目标应用的麦克风要选 CABLE Output 不是物理麦克风；设置→隐私→麦克风，允许桌面应用访问。"),
            qsTr("五、系统环境（特殊情况）：锁屏/UAC 安全桌面弹出时注入被拦截属正常现象，回桌面再试；远程桌面/快速用户切换下注入可能无效 → 在物理会话里试。"),
            qsTr("输出要求：最后给结论——命中哪几条（可多选，软件 bug 靠重启绕过、系统问题优先修）、每条的日志证据（时间+关键行）、我接下来要执行的操作、需要开发者修复的具体问题。")
        ].join("\n")
    }

    function currentDeviceStateCode() {
        if (!SettingsController.activeRemoteKey)
            return "unselected"
        if (!SettingsController.activeRemoteReady)
            return "pending"
        if (!SettingsController.bridgeRunning && !SettingsController.bridgeLaunchBusy)
            return "service_stopped"
        if (!SettingsController.isRc003Device) {
            // 谷歌遥控器：管理员授权没完成（UAC 被取消或失败）时按键收不
            // 进来，跟小米一样退回「待启动服务」，不能显示成「已连接」。
            if (SettingsController.bridgeRunning
                    && SettingsController.rawInputState
                        === "chromecast_permission_cancelled")
                return "service_stopped"
            if (SettingsController.bridgeConnected)
                return "paired"
            // 服务在跑却没连上：以实连为准，别拿扫描快照里的配对记录
            // 冒充「已连接」，否则连接中/重连时会来回闪。
            if (SettingsController.bridgeRunning)
                return "disconnected"
            return SettingsController.activeRemotePairingState
        }
        // 服务已经连上遥控器时以实连为准：启动时那次探测失败，不能把已连上
        // 的链路显示成「点击“重新检查”」。但管理员授权停在未完成/已取消时
        // 按键收不进来，不能显示成「已连接」，退回「待启动服务」。
        if (sourceAuthorizationRetryAvailable())
            return "service_stopped"
        if (SettingsController.bridgeConnected)
            return "paired"
        if (DiagnosticsController.isRefreshing)
            return "checking"
        const row = checkResult("ble_candidate")
        if (!row)
            return "unchecked"
        const resultCode = String(row.resultCode || "")
        if (resultCode === "selected_missing")
            return "selected_missing"
        if (resultCode === "ambiguous")
            return "conflict"
        if (resultCode === "no_candidate")
            return "unpaired"
        if (row.status === "pass") {
            // 探测结果只是上一次扫描留下的快照，遥控器关机/拔电池后不会
            // 自动失效。服务在跑、而实连（bridgeConnected）没建立，就说明
            // 此刻确实没连上——直接按断开显示，不要拿旧快照冒充「已连接」，
            // 否则启动时会在「连接中 / 等待重连」之间不停闪烁。
            return "disconnected"
        }
        if (row.status === "manual")
            return "waiting"
        return "error"
    }

    function currentDeviceStateText() {
        switch (currentDeviceStateCode()) {
        case "unselected": return qsTr("请选择设备")
        case "pending": return qsTr("接收尚未接入")
        case "selected_missing": return qsTr("所选设备未连接")
        case "checking": return qsTr("正在检查")
        case "paired": return qsTr("已连接")
        case "disconnected": return qsTr("未连接")
        case "waiting": return qsTr("正在确认")
        case "service_stopped": return qsTr("待启动服务")
        case "receiver_failed": return qsTr("接收失败")
        case "conflict": return qsTr("设备识别异常")
        case "unpaired": return qsTr("点击“蓝牙设置”")
        case "error": return qsTr("点击“重新检查”")
        default: return qsTr("未检查")
        }
    }

    function currentDeviceDetailText() {
        return SettingsController.activeRemoteLabel
    }

    function currentDeviceStateColor() {
        const code = currentDeviceStateCode()
        if (code === "paired")
            return tokens.successColor
        if (code === "checking" || code === "waiting")
            return tokens.voiceAccent
        if (code === "service_stopped")
            return tokens.darkMode ? "#facc15" : "#ca8a04"
        if (code === "unchecked" || code === "pending")
            return tokens.disabledText
        return tokens.errorColor
    }

    function valueIn(value, choices) {
        return choices.indexOf(String(value)) >= 0
    }

    function rawInputReady() {
        return SettingsController.rawInputState === "ready"
    }

    function hidTapReady() {
        return valueIn(SettingsController.hidTapState, [
            "attached_waiting_for_hid_io", "ready"
        ])
    }

    function rawInputWaitsForRemote() {
        return valueIn(SettingsController.rawInputState, [
            "no_device", "device_removed"
        ])
    }

    function hidTapWaitsForRemote() {
        return valueIn(SettingsController.hidTapState, [
            "waiting_for_rc003_host", "waiting_for_gadget_connection"
        ])
    }

    function buttonReceiverWaitsForRemote() {
        return hidTapWaitsForRemote()
            && (rawInputWaitsForRemote() || rawInputReady())
    }

    function rawInputChecking() {
        return valueIn(SettingsController.rawInputState, [
            "unknown", "starting", "recovering"
        ])
    }

    function hidTapChecking() {
        return valueIn(SettingsController.hidTapState, [
            "unknown", "verified_not_started", "starting", "injecting", "recovering"
        ])
    }

    function voiceKeyChecking() {
        return valueIn(SettingsController.voiceKeyPhysicalizerState, [
            "unknown", "starting", "recovering"
        ])
    }

    function voiceKeyFailed() {
        return valueIn(SettingsController.voiceKeyPhysicalizerState, [
            "failed", "stopped"
        ])
    }

    function buttonReceiverStateCode() {
        if (!SettingsController.activeRemoteKey)
            return "unselected"
        if (!SettingsController.activeRemoteReady)
            return "pending"
        if (SettingsController.bridgeRunning) {
            if (SettingsController.hidTapState === "authorization_cancelled")
                return "source_authorization_cancelled"
            if (SettingsController.hidTapState === "authorization_failed")
                return "source_authorization_failed"
            if (SettingsController.hidTapState === "unavailable_gadget_not_verified")
                return "component_unavailable"
            if (SettingsController.hidTapState === "selected_device_shared_host")
                return "shared_host"
            if (SettingsController.hidTapState === "restart_required")
                return "restart_computer"
            if (SettingsController.bridgeLaunchBusy
                    || SettingsController.bridgeReconnectBusy)
                return "checking"
            if (SettingsController.rawInputState === "ambiguous")
                return "conflict"
            const rawReady = rawInputReady()
            const tapReady = hidTapReady()
            const deviceCode = currentDeviceStateCode()
            if (SettingsController.buttonReceiverUsable)
                return "ready"
            if (rawReady && tapReady) {
                if (voiceKeyFailed())
                    return "voice_error"
                if (voiceKeyChecking())
                    return "checking"
                return "checking"
            }
            if (buttonReceiverWaitsForRemote()) {
                if (deviceCode === "unpaired")
                    return "unpaired"
                if (deviceCode === "conflict")
                    return "conflict"
                return "waiting_remote"
            }
            if (rawReady)
                return hidTapChecking() || hidTapWaitsForRemote()
                    ? "checking" : "original_only"
            if (tapReady)
                return rawInputWaitsForRemote() ? "recovering"
                    : rawInputChecking() ? "checking" : "custom_only"
            if (rawInputChecking() || hidTapChecking())
                return "checking"
            return "error"
        }
        if (DiagnosticsController.isRefreshing)
            return "checking"
        const osRow = checkResult("os_version")
        if (osRow && (osRow.status === "fail" || osRow.status === "unsupported"))
            return "system_error"
        const rawRow = checkResult("raw_input")
        if (!rawRow)
            return "unchecked"
        const rawCode = String(rawRow.resultCode || "")
        if (rawCode === "ambiguous")
            return "conflict"
        if (rawCode === "no_device") {
            const deviceCode = currentDeviceStateCode()
            if (deviceCode === "unpaired")
                return "unpaired"
            if (deviceCode === "conflict")
                return "conflict"
            return "waiting_remote"
        }
        if (rawRow.status === "pass")
            return "service_stopped"
        return "error"
    }

    function buttonReceiverStateText() {
        switch (buttonReceiverStateCode()) {
        case "unselected": return qsTr("请先选择设备")
        case "pending": return qsTr("接收尚未接入")
        case "source_authorization_cancelled": return qsTr("授权已取消")
        case "source_authorization_failed": return qsTr("授权未完成")
        case "checking": return qsTr("正在检查")
        case "recovering": return qsTr("正在恢复")
        case "component_unavailable": return qsTr("按键组件不完整")
        case "restart_computer": return qsTr("请重启电脑一次")
        case "shared_host": return qsTr("按键来源待区分")
        case "waiting_remote": return qsTr("未连接")
        case "unpaired": return qsTr("请先配对遥控器")
        case "conflict": return qsTr("设备识别异常")
        case "ready": return qsTr("正常")
        case "service_stopped": return qsTr("待启动服务")
        case "custom_only": return qsTr("点击“重启服务”")
        case "original_only": return qsTr("点击“重启服务”")
        case "voice_error": return qsTr("点击“重启服务”")
        case "system_error": return qsTr("请升级系统")
        case "error": return SettingsController.bridgeRunning
            ? qsTr("点击“重启服务”") : qsTr("点击“重新检查”")
        default: return qsTr("未检查")
        }
    }

    function buttonReceiverStateColor() {
        const code = buttonReceiverStateCode()
        if (code === "ready")
            return tokens.successColor
        if (code === "checking" || code === "waiting_remote" || code === "recovering"
                || code === "custom_only"
                || code === "original_only")
            return tokens.voiceAccent
        if (code === "unchecked" || code === "pending"
                || code === "service_stopped")
            return tokens.disabledText
        return tokens.errorColor
    }

    function buttonReceiverDescription() {
        switch (buttonReceiverStateCode()) {
        case "source_authorization_cancelled":
            return qsTr("未完成管理员授权。请在“遥控器服务”中重新授权。")
        case "source_authorization_failed":
            return qsTr("未取得按键权限。请在“遥控器服务”中重新授权。")
        case "restart_computer":
            return qsTr("旧按键组件未释放，请重启电脑")
        case "component_unavailable":
            return qsTr("组件缺失或校验失败")
        case "recovering":
            return qsTr("按键设备尚未就绪，正在自动重试")
        case "custom_only":
        case "original_only":
        case "voice_error":
            return qsTr("请在“遥控器服务”中重启服务。")
        case "service_stopped":
            return qsTr("请打开“遥控器服务”的开关。")
        case "error":
            return SettingsController.bridgeRunning
                ? qsTr("请在“遥控器服务”中重启服务。")
                : qsTr("请在上方“当前设备”中重新检查。")
        default:
            return qsTr("让遥控器按键在电脑上生效")
        }
    }

    function bridgeStateText() {
        if (sourceAuthorizationRetryAvailable())
            return qsTr("等待按键授权")
        if (SettingsController.activeRemoteKey && !SettingsController.activeRemoteReady)
            return qsTr("接收尚未接入")
        if (SettingsController.bridgeReconnectBusy)
            return qsTr("连接中")
        if (SettingsController.bridgeLaunchPhase === "stopping")
            return qsTr("正在停止")
        if (SettingsController.bridgeLaunchBusy)
            return qsTr("启动中")
        if (!SettingsController.bridgeRunning)
            return SettingsController.bridgeLaunchPhase === "failed"
                ? qsTr("启动失败") : qsTr("已关闭")
        if (bridgeNeedsRestartAction())
            return qsTr("点击“重启服务”")
        const receiverCode = buttonReceiverStateCode()
        if (SettingsController.bridgeConnected)
            return qsTr("已连接")
        if (SettingsController.bridgeRunning) {
            const connectionCode = String(SettingsController.bridgeConnectionState)
            if (connectionCode === "retry_wait")
                return qsTr("点击“重新连接”")
            if (connectionCode === "connecting")
                return qsTr("正在连接遥控器")
            if (receiverCode === "waiting_remote")
                return qsTr("正在等待连接")
            if (receiverCode === "unpaired" || receiverCode === "conflict")
                return qsTr("请先处理设备")
            if (bridgeReconnectActionAvailable())
                return qsTr("点击“重新连接”")
            return qsTr("正在等待连接")
        }
        return qsTr("已关闭")
    }

    function bridgeReconnectActionAvailable() {
        if (!SettingsController.bridgeReconnectAvailable)
            return false
        const code = currentDeviceStateCode()
        if (code === "unpaired" || code === "conflict" || code === "error")
            return false
        const connectionCode = String(SettingsController.bridgeConnectionState)
        if (connectionCode === "retry_wait")
            return true
        if (connectionCode !== "waiting_for_device")
            return false
        return SettingsController.buttonReceiverUsable
    }

    function bridgeNeedsRestartAction() {
        if (sourceAuthorizationRetryAvailable())
            return false
        if (!SettingsController.bridgeRunning)
            return false
        if (SettingsController.hidTapState === "restart_required")
            return false
        if (SettingsController.isRc003Device
                && SettingsController.hidTapState === "unavailable_gadget_not_verified")
            return false
        if (SettingsController.bridgeRestartRecommended)
            return true
        const code = buttonReceiverStateCode()
        return code === "custom_only" || code === "original_only"
            || code === "voice_error" || code === "error"
    }

    function bridgeActionVisible() {
        if (!SettingsController.bridgeRunning)
            return false
        if (sourceAuthorizationRetryAvailable())
            return true
        if (SettingsController.bridgeLaunchPhase === "stopping")
            return false
        if (SettingsController.bridgeLaunchBusy
                || SettingsController.bridgeReconnectBusy)
            return true
        if (bridgeNeedsRestartAction())
            return true
        if (SettingsController.bridgeConnected)
            return false
        return bridgeReconnectActionAvailable()
    }

    function bridgeActionText() {
        if (SettingsController.bridgeReconnectBusy)
            return qsTr("连接中…")
        if (SettingsController.bridgeLaunchBusy)
            return qsTr("启动中…")
        if (sourceAuthorizationRetryAvailable())
            return qsTr("重新授权")
        if (bridgeNeedsRestartAction())
            return qsTr("重启服务")
        return qsTr("重新连接")
    }

    function bridgeStateColor() {
        if (!SettingsController.bridgeRunning)
            return tokens.darkMode ? "#facc15" : "#ca8a04"
        if (sourceAuthorizationRetryAvailable())
            return tokens.errorColor
        if (bridgeNeedsRestartAction())
            return tokens.errorColor
        if (SettingsController.bridgeConnectionState === "retry_wait")
            return tokens.errorColor
        if (SettingsController.bridgeConnected)
            return tokens.successColor
        const receiverCode = buttonReceiverStateCode()
        if (receiverCode === "unpaired" || receiverCode === "conflict")
            return tokens.errorColor
        if (SettingsController.bridgeLaunchPhase === "unknown"
                || SettingsController.bridgeLaunchPhase === "failed")
            return tokens.errorColor
        if (SettingsController.bridgeReconnectBusy
                || SettingsController.bridgeRunning
                || SettingsController.bridgeLaunchBusy
                || !SettingsController.bridgeRunning)
            return tokens.voiceAccent
        return tokens.disabledText
    }

    function sourceAuthorizationRetryAvailable() {
        return SettingsController.isRc003Device && SettingsController.bridgeRunning
            && valueIn(SettingsController.hidTapState, ["authorization_cancelled", "authorization_failed"])
    }

    RemoteDeviceDialog {
        id: remoteDeviceDialog
        tokens: root.tokens
        anchors.centerIn: parent
    }

    SettingsDialog {
        id: stopBridgeConfirmDialog
        objectName: "stopBridgeConfirmDialog"
        tokens: root.tokens
        preferredWidth: 390
        title: qsTr("关闭遥控器服务？")
        modal: true
        standardButtons: Dialog.Ok | Dialog.Cancel
        onAccepted: SettingsController.stopBridge()

        contentItem: UiLabel {
            tokens: root.tokens
            kind: bodyKind
            wrapMode: Text.WordWrap
            text: qsTr("关闭后会暂停接收按键、语音和鼠标控制。可随时启动服务恢复。")
        }
    }

    // 「卡住了？求助AI」的二级弹窗：展示万能排查提示词，一键复制后
    // 用户直接粘给任意 AI 助手，让 AI 按提示词里的清单接手排查。
    SettingsDialog {
        id: aiHelpDialog
        objectName: "aiHelpDialog"
        tokens: root.tokens
        preferredWidth: 680
        title: qsTr("把这段话发给 AI")
        titleNote: qsTr("点“复制提示词”，粘贴给任意 AI 助手让它接手排查")

        property bool aiHelpCopied: false

        Timer {
            id: aiHelpCopiedTimer
            interval: 2000
            onTriggered: aiHelpDialog.aiHelpCopied = false
        }
        onClosed: aiHelpCopied = false

        contentItem: ColumnLayout {
            spacing: root.tokens.spacingMedium

            ScrollView {
                id: aiHelpPromptScroll
                objectName: "aiHelpPromptScroll"
                Layout.fillWidth: true
                Layout.preferredHeight: 300
                ScrollBar.horizontal.policy: ScrollBar.AlwaysOff

                TextArea {
                    objectName: "aiHelpPromptTextArea"
                    readOnly: true
                    text: root.aiHelpPromptText()
                    wrapMode: TextEdit.WordWrap
                    selectByMouse: true
                    color: root.tokens.textPrimary
                    font.family: root.tokens.fontFamily
                    font.pixelSize: root.tokens.fontSizeBody
                    leftPadding: 12
                    rightPadding: 12
                    topPadding: 10
                    bottomPadding: 10
                    background: Rectangle {
                        radius: root.tokens.cornerRadiusSmall
                        color: root.tokens.surfaceMuted
                        border.width: root.tokens.hairlineWidth
                        border.color: root.tokens.border
                    }
                }
            }

            RowLayout {
                Layout.fillWidth: true
                spacing: root.tokens.spacingMedium

                CompactButton {
                    id: copyAiHelpPromptButton
                    objectName: "copyAiHelpPromptButton"
                    tokens: root.tokens
                    text: aiHelpDialog.aiHelpCopied
                        ? qsTr("已复制") : qsTr("复制提示词")
                    Accessible.name: text
                    onClicked: {
                        SettingsController.copyTextToClipboard(
                            root.aiHelpPromptText())
                        aiHelpDialog.aiHelpCopied = true
                        aiHelpCopiedTimer.restart()
                    }
                }

                UiLabel {
                    tokens: root.tokens
                    kind: noteKind
                    Layout.fillWidth: true
                    text: qsTr("发给 AI 后，它会按提示词里的清单逐步帮你排查")
                }
            }
        }
    }

    // 小米两款遥控器分不清时的型号确认：蓝牙名相同、型号串没读到，
    // 让用户对着实物拍板；点设备卡右上角的问号也能随时打开这里改。
    SettingsDialog {
        id: remoteModelDialog
        objectName: "remoteModelDialog"
        tokens: root.tokens
        preferredWidth: 440
        title: qsTr("确认遥控器型号")
        titleNote: qsTr("对照实物遥控器选一个")
        standardButtons: Dialog.Ok | Dialog.Cancel

        property int pendingIndex: 0

        readonly property string savedProfile: {
            const key = SettingsController.remoteModelConfirmKey
            for (const row of SettingsController.remoteDeviceChoices) {
                if (row.key === key)
                    return row.profile
            }
            return ""
        }

        onAboutToShow: {
            pendingIndex = SettingsController.remoteModelOptions.findIndex(
                option => option.profile === savedProfile)
            if (pendingIndex < 0)
                pendingIndex = 0
        }
        onAccepted: {
            const options = SettingsController.remoteModelOptions
            if (pendingIndex >= 0 && pendingIndex < options.length)
                SettingsController.confirmRemoteModel(
                    SettingsController.remoteModelConfirmKey,
                    options[pendingIndex].profile)
        }

        contentItem: ColumnLayout {
            spacing: root.tokens.spacingMedium

            UiLabel {
                tokens: root.tokens
                kind: bodyKind
                Layout.fillWidth: true
                wrapMode: Text.WordWrap
                text: qsTr("这台遥控器广播的蓝牙名和型号串都没能确认具体型号，请对照实物遥控器选一个。选错了可以随时点设备卡右上角的问号改回来。")
            }

            Repeater {
                model: SettingsController.remoteModelOptions

                delegate: AbstractButton {
                    id: modelOption
                    required property int index
                    required property var modelData
                    readonly property bool on: index === remoteModelDialog.pendingIndex
                    Layout.fillWidth: true
                    implicitHeight: 40
                    Accessible.role: Accessible.RadioButton
                    Accessible.name: qsTr(modelData.label)
                    Accessible.checked: on
                    onClicked: remoteModelDialog.pendingIndex = index

                    background: Rectangle {
                        radius: root.tokens.cornerRadiusSmall
                        color: modelOption.on ? root.tokens.surfaceMuted : "transparent"
                        border.width: modelOption.on ? 1 : root.tokens.hairlineWidth
                        border.color: modelOption.on ? root.tokens.accent : root.tokens.border
                    }
                    contentItem: RowLayout {
                        spacing: root.tokens.spacingSmall

                        Rectangle {
                            width: 14
                            height: 14
                            radius: 7
                            color: "transparent"
                            border.width: modelOption.on ? 5 : 1.5
                            border.color: modelOption.on
                                ? root.tokens.accent : root.tokens.border
                        }
                        UiLabel {
                            tokens: root.tokens
                            kind: bodyKind
                            Layout.fillWidth: true
                            text: qsTr(modelOption.modelData.label)
                        }
                    }
                }
            }
        }
    }

    Connections {
        target: SettingsController
        function onRemoteModelConfirmRequested() {
            remoteModelDialog.open()
        }
    }

    QuickSetupDialog {
        id: quickSetupDialog
        tokens: root.tokens
    }

    ScrollView {
        id: deviceScroll
        objectName: "deviceScroll"
        anchors.fill: parent
        clip: true
        contentWidth: availableWidth
        ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
        ScrollBar.vertical.policy: ScrollBar.AsNeeded

        ColumnLayout {
            id: devicePageContent
            objectName: "devicePageContent"
            width: deviceScroll.availableWidth
            spacing: 0

            // ── 页面标题 ──
            Item {
                id: devicePageHeader
                objectName: "devicePageHeader"
                Layout.fillWidth: true
                Layout.preferredHeight: 60

                Rectangle {
                    anchors.left: parent.left
                    anchors.right: parent.right
                    height: 46
                    visible: tokens.editorialDevicePage
                    color: tokens.sidebar

                    Shape {
                        id: titleWedge
                        anchors.right: parent.right
                        height: parent.height
                        width: Math.min(215, parent.width * 0.25)
                        ShapePath {
                            strokeColor: "transparent"
                            fillColor: tokens.accent
                            startX: 42
                            startY: 0
                            PathLine { x: titleWedge.width; y: 0 }
                            PathLine { x: titleWedge.width; y: titleWedge.height }
                            PathLine { x: 0; y: titleWedge.height }
                            PathLine { x: 42; y: 0 }
                        }
                    }
                }

                RowLayout {
                    anchors.left: parent.left
                    anchors.right: parent.right
                    anchors.leftMargin: tokens.editorialDevicePage ? 12 : 0
                    anchors.rightMargin: tokens.editorialDevicePage ? titleWedge.width : 0
                    height: tokens.editorialDevicePage ? 46 : 40
                    spacing: 12

                    Label {
                        objectName: "devicePageTitle"
                        text: qsTr("设备")
                        font.family: tokens.editorialDevicePage ? tokens.editorialFont : tokens.fontFamilyDisplay
                        font.pixelSize: tokens.fontSizePageTitle
                        font.weight: tokens.editorialDevicePage ? Font.Bold : Font.DemiBold
                        color: tokens.editorialDevicePage ? tokens.sidebarText : tokens.textPrimary
                        Layout.alignment: Qt.AlignBaseline
                    }
                    Label {
                        id: devicePageSubtitle
                        objectName: "devicePageSubtitle"
                        SkinTextPlate {
                            label: devicePageSubtitle
                            tokens: root.tokens
                            requiredForTexture: !!root.tokens.imageAsset("surfaces/page").source
                            preferredFill: root.tokens.surface
                        }
                        text: qsTr("服务、连接与授权")
                        font.family: tokens.fontFamily
                        font.pixelSize: tokens.fontSizeBody
                        color: tokens.editorialDevicePage ? tokens.sidebarText : tokens.textTertiary
                        elide: tokens.editorialDevicePage ? Text.ElideRight : Text.ElideNone
                        Layout.alignment: Qt.AlignBaseline
                        Layout.fillWidth: true
                    }
                }
            }

            // ── 墨黑主卡：实物图 + 当前设备 + 右侧操作 ──
            Rectangle {
                id: deviceHero
                objectName: "currentDeviceRow"
                Layout.fillWidth: true
                Layout.preferredHeight: 132
                property string stateText: root.currentDeviceStateText()
                property string descriptionText: qsTr(SettingsController.activeRemoteLabel)
                property color stateColor: root.currentDeviceStateColor()
                readonly property bool editorial: tokens.editorialDevicePage
                readonly property bool ownsHero: !editorial && tokens.ownsPlate("device/hero-bg")
                readonly property color ink: "#f2f2f2"
                radius: root.tokens.cornerRadiusCard
                clip: true
                color: editorial ? tokens.contrastPlate(ink, tokens.accent) : "transparent"

                // linear-gradient(135deg, …)：Rectangle.gradient 只能横/竖，
                // 斜向底色用 Shape 的 LinearGradient 画。CSS 135° 的渐变线过中心、
                // 方向 (1,1)，长度 (W+H)/√2，起止点即中心 ∓ (W+H)/4。
                Shape {
                    id: heroBackdrop
                    anchors.fill: parent
                    visible: !deviceHero.editorial && !deviceHero.ownsHero
                    preferredRendererType: Shape.CurveRenderer
                    readonly property real reach: (width + height) / 4
                    ShapePath {
                        strokeColor: "transparent"
                        fillGradient: LinearGradient {
                            x1: heroBackdrop.width / 2 - heroBackdrop.reach
                            y1: heroBackdrop.height / 2 - heroBackdrop.reach
                            x2: heroBackdrop.width / 2 + heroBackdrop.reach
                            y2: heroBackdrop.height / 2 + heroBackdrop.reach
                            GradientStop {
                                position: 0.0
                                color: root.tokens && root.tokens.darkMode ? "#2a2a2a" : "#262626"
                            }
                            GradientStop {
                                position: 0.45
                                color: root.tokens && root.tokens.darkMode ? "#1c1c1c" : "#161616"
                            }
                            GradientStop {
                                position: 1.0
                                color: root.tokens && root.tokens.darkMode ? "#141414" : "#0c0c0c"
                            }
                        }
                        PathRectangle {
                            width: deviceHero.width
                            height: deviceHero.height
                            radius: deviceHero.radius
                        }
                    }
                }

                // 设计稿的两层径向柔光：
                //   radial-gradient(120% 140% at 12% 0%, rgba(255,255,255,.13), transparent 55%)
                //   radial-gradient(80% 120% at 100% 100%, rgba(255,255,255,.05), transparent 60%)
                // 用 HeroGlow 还原成真正的椭圆径向渐变，亮部从左上斜向衰减，
                // 不能再用整宽的竖向渐变（那会让卡片看起来是「上亮下暗」的直上直下）。
                HeroGlow {
                    hero: deviceHero
                    visible: !deviceHero.editorial && !deviceHero.ownsHero
                    centerXFactor: 0.12
                    centerYFactor: 0.0
                    radiusXFactor: 1.2
                    radiusYFactor: 1.4
                    edgePosition: 0.55
                    glowColor: "#21ffffff"
                }

                HeroGlow {
                    hero: deviceHero
                    visible: !deviceHero.editorial && !deviceHero.ownsHero
                    centerXFactor: 1.0
                    centerYFactor: 1.0
                    radiusXFactor: 0.8
                    radiusYFactor: 1.2
                    edgePosition: 0.6
                    glowColor: "#0dffffff"
                }

                SkinLayer {
                    id: heroTexture
                    tokens: root.tokens
                    slotId: deviceHero.editorial ? "" : "device/hero-bg"
                    textureOpacity: deviceHero.ownsHero ? 1 : 0.19
                }

                // .hero-pic：112 宽，实物图高 280、top 14 只露上半截，
                // 从 60% 处开始透明渐隐（mask-image）；遥控器带投影，
                // 看上去像插在卡槽里，而不是压在卡片边缘上。
                Item {
                    id: heroPhoto
                    objectName: "deviceHeroPhoto"
                    x: 12
                    width: 112
                    height: parent.height
                    clip: true

                    Image {
                        id: heroPhotoImage
                        objectName: "deviceHeroPhotoImage"
                        y: deviceHero.editorial ? 6 : 14
                        // 谷歌实物图是 453×1443 的细长机身，按 280 高放大会盖满卡槽；
                        // 只把谷歌档案放小，小米仍按设计稿的 280。
                        height: deviceHero.editorial ? parent.height - 12 : (SettingsController.isRc003Device ? 280 : 230)
                        width: sourceSize.height > 0
                            ? height * sourceSize.width / sourceSize.height : height * 2 / 3
                        x: (parent.width - width) / 2
                        readonly property var skinnedPhoto: root.tokens.remotePhotoAsset(SettingsController.photoSource)
                        source: SettingsController.photoAvailable
                            ? skinnedPhoto.source || SettingsController.photoSource : ""
                        asynchronous: !!skinnedPhoto.source
                        retainWhileLoading: true
                        readonly property int skinRenderState: !skinnedPhoto.source ? 0
                            : status === Image.Error ? 2 : status === Image.Ready ? 0 : 1
                        onSkinRenderStateChanged: {
                            if (skinRenderState === 2 && root.tokens.skinController)
                                root.tokens.skinController.visualError(root.tokens.skinController.presentationEpoch, "device")
                        }
                        fillMode: Image.PreserveAspectFit
                        smooth: true
                        mipmap: true
                        layer.enabled: !deviceHero.editorial && source.toString().length > 0
                        layer.effect: MultiEffect {
                            shadowEnabled: true
                            shadowColor: "#73000000"
                            shadowVerticalOffset: 10
                            shadowBlur: 0.9
                            blurMax: 18
                            autoPaddingEnabled: true
                        }
                    }

                    // 真正的 alpha 蒙版：linear-gradient(#000 60%, transparent)。
                    // 实物图到卡片底边时已完全透明，不会从圆角处露出，
                    // 也不会因斜向底色而出现一块颜色对不上的方块。
                    layer.enabled: !deviceHero.editorial && heroPhotoImage.source.toString().length > 0
                    layer.effect: MultiEffect {
                        maskEnabled: true
                        maskSource: heroPhotoMask
                        // MultiEffect 掩码 = smoothstep(min·(1+s)−s, min·(1+s), α)；
                        // min 0.5、s 1 即 smoothstep(0, 1, α)，渐隐连续不截断。
                        maskThresholdMin: 0.5
                        maskSpreadAtMin: 1.0
                    }
                }

                Rectangle {
                    id: heroPhotoMask
                    objectName: "deviceHeroPhotoFade"
                    width: heroPhoto.width
                    height: heroPhoto.height
                    visible: false
                    layer.enabled: true
                    gradient: Gradient {
                        GradientStop { position: 0.0; color: "#ffffffff" }
                        GradientStop { position: 0.6; color: "#ffffffff" }
                        GradientStop { position: 1.0; color: "#00ffffff" }
                    }
                }

                // .hero-body：两行（当前设备 + pill / 设备名），垂直居中
                Column {
                    anchors.left: heroPhoto.right
                    anchors.leftMargin: 20
                    anchors.right: heroActions.left
                    anchors.rightMargin: 16
                    anchors.verticalCenter: parent.verticalCenter
                    spacing: 6

                    Row {
                        spacing: 10
                        height: 22

                        Label {
                            id: deviceHeroCaption
                            objectName: "deviceHeroCaption"
                            SkinTextPlate {
                                label: deviceHeroCaption
                                tokens: root.tokens
                                requiredForTexture: heroTexture.hasTexture
                                preferredFill: "#262626"
                            }
                            text: qsTr("当前设备")
                            font.family: tokens.fontFamily
                            font.pixelSize: 12
                            font.weight: Font.Medium
                            color: deviceHero.editorial ? deviceHero.ink : "#a3a3a3"
                            anchors.verticalCenter: parent.verticalCenter
                        }
                        StatusPill {
                            tokens: root.tokens
                            onHero: true
                            protectText: heroTexture.hasTexture
                            ok: root.currentDeviceStateCode() === "paired"
                            severe: root.currentDeviceStateCode() === "error"
                                || root.currentDeviceStateCode() === "conflict"
                                || root.currentDeviceStateCode() === "receiver_failed"
                            label: root.currentDeviceStateText()
                            Accessible.name: label
                            Accessible.description: ok
                                ? qsTr("已连接。绿色圆勾。")
                                : (severe
                                    ? qsTr("故障。红色圆圈内有叹号。")
                                    : qsTr("未连接。橙色圆圈内有横杠。"))
                            visible: label.length > 0
                            anchors.verticalCenter: parent.verticalCenter
                        }
                    }

                    Label {
                        objectName: "currentDeviceNameLabel"
                        width: parent.width
                        text: SettingsController.currentRemoteModelName.length > 0
                            ? qsTr(SettingsController.currentRemoteModelName)
                            : qsTr(SettingsController.activeRemoteLabel)
                        font.family: deviceHero.editorial ? tokens.editorialFont : tokens.fontFamilyDisplay
                        font.pixelSize: deviceHero.editorial ? tokens.fontSizeHeroTitle - 2 : tokens.fontSizeHeroTitle
                        font.weight: Font.DemiBold
                        font.letterSpacing: -0.24
                        lineHeight: 32
                        lineHeightMode: Text.FixedHeight
                        color: deviceHero.ink
                        elide: Text.ElideRight
                    }
                }

                // .hero .act：贴底，margin-bottom 20，gap 4
                Row {
                    id: heroActions
                    anchors.right: parent.right
                    anchors.rightMargin: 20
                    anchors.bottom: parent.bottom
                    anchors.bottomMargin: 20
                    spacing: 4

                    IconButton {
                        id: refreshDeviceChecksButton
                        objectName: "refreshDeviceChecksButton"
                        tokens: root.tokens
                        inverse: true
                        iconName: "refresh"
                        text: qsTr("重新检查")
                        enabled: !DiagnosticsController.isRefreshing
                            && !DiagnosticsController.vbCableTestRunning
                            && !SettingsController.configurationReadOnly
                        Accessible.name: DiagnosticsController.isRefreshing
                            ? qsTr("检查中…") : qsTr("重新检查")
                        onClicked: {
                            DiagnosticsController.refreshDiagnostics()
                            if (!SettingsController.isRc003Device)
                                SettingsController.refreshRemoteDevices()
                        }
                        KeyNavigation.backtab: root.backTabTarget
                        KeyNavigation.tab: openBluetoothSettingsButton
                    }

                    CompactButton {
                        id: openBluetoothSettingsButton
                        objectName: "openBluetoothSettingsButton"
                        tokens: root.tokens
                        inverse: true
                        flat: true
                        trailingIcon: "external"
                        text: qsTr("蓝牙设置")
                        Accessible.name: text
                        onClicked: SettingsController.openBluetoothSettings()
                        KeyNavigation.backtab: refreshDeviceChecksButton
                        KeyNavigation.tab: selectRemoteButton
                    }

                    CompactButton {
                        id: selectRemoteButton
                        objectName: "selectRemoteButton"
                        enabled: !SettingsController.configurationReadOnly
                        tokens: root.tokens
                        inverse: true
                        text: qsTr("选择设备")
                        onClicked: remoteDeviceDialog.open()
                        KeyNavigation.backtab: openBluetoothSettingsButton
                        KeyNavigation.tab: changeRemoteModelButton.visible
                            ? changeRemoteModelButton
                            : (root.deviceStateStuck
                                ? askAiHelpButton : buttonReceiverPrimaryButton)
                    }
                }

                // 右上角问号：随时手动改当前设备的型号。小米两款遥控器的
                // 蓝牙广播名相同、型号串也可能读不到，分不清时让用户自己拍板。
                IconButton {
                    id: changeRemoteModelButton
                    objectName: "changeRemoteModelButton"
                    tokens: root.tokens
                    inverse: true
                    iconName: "help"
                    visible: SettingsController.activeRemoteModelSelectable
                    anchors.top: parent.top
                    anchors.topMargin: 10
                    anchors.right: parent.right
                    anchors.rightMargin: 12
                    Accessible.name: qsTr("确认遥控器型号")
                    Accessible.role: Accessible.Button
                    onClicked: remoteModelDialog.open()
                    KeyNavigation.backtab: selectRemoteButton
                    KeyNavigation.tab: root.deviceStateStuck
                        ? askAiHelpButton : buttonReceiverPrimaryButton
                }

                // 卡住时（红/黄状态）在横幅右上角给一个「求助 AI」入口：
                // 二级弹窗里是一段可直接复制给 AI 的万能排查提示词。
                CompactButton {
                    id: askAiHelpButton
                    objectName: "askAiHelpButton"
                    tokens: root.tokens
                    inverse: true
                    flat: true
                    text: qsTr("卡住了？求助AI")
                    Accessible.name: text
                    visible: root.deviceStateStuck
                    anchors.top: parent.top
                    anchors.topMargin: 10
                    anchors.right: changeRemoteModelButton.visible
                        ? changeRemoteModelButton.left : parent.right
                    anchors.rightMargin: changeRemoteModelButton.visible ? 4 : 20
                    onClicked: aiHelpDialog.open()
                    KeyNavigation.backtab: changeRemoteModelButton.visible
                        ? changeRemoteModelButton : selectRemoteButton
                    KeyNavigation.tab: buttonReceiverPrimaryButton
                }

                // 1px 描边：放在最上层，避免被斜向底色 Shape 盖住；
                // 深色界面下靠它区分卡片和页面背景。
                Rectangle {
                    objectName: "deviceHeroBorder"
                    anchors.fill: parent
                    radius: parent.radius
                    color: "transparent"
                    border.width: 1
                    border.color: "#14ffffff"
                }
            }

            GridLayout {
                id: deviceTiles
                objectName: "deviceTiles"
                Layout.fillWidth: true
                Layout.topMargin: 16
                columns: width < 760 ? 1 : (root.mouseControl ? 3 : 2)
                uniformCellWidths: true
                columnSpacing: 12
                rowSpacing: 12

                DeviceTile {
                    objectName: "buttonReceiverRow"
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    Layout.preferredWidth: 0
                    tokens: root.tokens
                    iconName: "keys"
                    titleText: qsTr("按键接收")
                    descriptionText: root.buttonReceiverDescription()
                    stateText: root.buttonReceiverStateText()
                    stateColor: root.buttonReceiverStateColor()

                    CompactButton {
                        id: buttonReceiverPrimaryButton
                        objectName: "openButtonSettingsButton"
                        tokens: root.tokens
                        flat: true
                        text: qsTr("语音应用配置向导")
                        onClicked: quickSetupDialog.open()
                    }
                }

                DeviceTile {
                    objectName: "remoteServiceRow"
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    Layout.preferredWidth: 0
                    tokens: root.tokens
                    focusTile: root.bridgeActionVisible()
                    iconName: "remote"
                    titleText: qsTr("遥控器服务")
                    descriptionText: SettingsController.bluetoothConnectionText
                        ? qsTr(SettingsController.bluetoothConnectionText)
                        : qsTr("自动连接已选遥控器，接收按键和语音")
                    stateText: root.bridgeStateText()
                    stateColor: root.bridgeStateColor()

                    Row {
                        height: root.tokens.buttonHeight
                        spacing: 8

                        CompactSwitch {
                            objectName: "remoteServiceSwitch"
                            anchors.verticalCenter: parent.verticalCenter
                            tokens: root.tokens
                            // Confirm first; reflect completion rather than the requested state.
                            checkable: false
                            checked: SettingsController.bridgeRunning
                            enabled: !SettingsController.bridgeLaunchBusy
                                && !SettingsController.bridgeReconnectBusy
                                && !SettingsController.configurationReadOnly
                                && (SettingsController.bridgeRunning || !SettingsController.activeRemoteKey
                                    || SettingsController.activeRemoteReady)
                                && !DiagnosticsController.vbCableTestRunning
                                && !DiagnosticsController.driverActionRunning
                                && !SettingsController.voiceHotkeyBusy
                                && !SettingsController.endpointPreflightBusy
                            Accessible.name: qsTr("遥控器服务")
                            Accessible.checkable: true
                            Accessible.checked: checked
                            Accessible.description: root.bridgeStateText()
                            onClicked: {
                                if (SettingsController.bridgeRunning)
                                    stopBridgeConfirmDialog.open()
                                else
                                    SettingsController.startBridge()
                            }
                        }

                        Label {
                            objectName: "remoteServiceToggleLabel"
                            anchors.verticalCenter: parent.verticalCenter
                            text: SettingsController.bridgeRunning ? qsTr("已开启") : qsTr("已关闭")
                            font.family: root.tokens.fontFamily
                            font.pixelSize: root.tokens.fontSizeBody
                            color: root.tokens.textSecondary
                        }
                    }

                    CompactButton {
                        objectName: "bridgeActionButton"
                        visible: root.bridgeActionVisible()
                        tokens: root.tokens
                        highlighted: true
                        text: root.bridgeActionText()
                        enabled: !SettingsController.bridgeLaunchBusy
                            && !SettingsController.configurationReadOnly
                            && (SettingsController.bridgeRunning || !SettingsController.activeRemoteKey
                                || SettingsController.activeRemoteReady)
                            && !SettingsController.bridgeReconnectBusy
                            && !DiagnosticsController.vbCableTestRunning
                            && !DiagnosticsController.driverActionRunning
                            && !SettingsController.voiceHotkeyBusy
                            && !SettingsController.endpointPreflightBusy
                        onClicked: {
                            if (root.sourceAuthorizationRetryAvailable() || root.bridgeNeedsRestartAction())
                                SettingsController.restartBridge()
                            else if (root.bridgeReconnectActionAvailable())
                                SettingsController.reconnectBridgeNow()
                        }
                    }
                }

                DeviceTile {
                    id: mouseControlTile
                    objectName: "deviceMouseControlRow"
                    visible: root.mouseControl !== null
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    Layout.preferredWidth: 0
                    tokens: root.tokens
                    iconName: "mouse"
                    titleText: (Qt.platform.os === "linux" ? qsTr("Linux 原生指针控制") : qsTr("Mousemaster 指针控制"))
                    descriptionText: root.mouseControl ? qsTr(root.mouseControl.statusText) : ""

                    readonly property string lifecycleState:
                        root.mouseControl ? root.mouseControl.state : "stopped"
                    readonly property bool retryPending: root.mouseControl ? root.mouseControl.retryPending : false
                    readonly property bool engineActive:
                        root.mouseControl ? root.mouseControl.routingActive : false
                    readonly property bool busy: lifecycleState === "starting"
                        || lifecycleState === "stopping" || lifecycleState === "uiaccess_handoff"
                        || lifecycleState === "cleanup_pending"
                    readonly property bool failed: !busy && !retryPending && lifecycleState !== "stopped"
                        && lifecycleState !== "running" && lifecycleState !== "external_running"
                    stateText: lifecycleState === "stopping" ? qsTr("停止中")
                        : busy ? qsTr("处理中")
                        : retryPending ? qsTr("等待重试")
                        : engineActive ? qsTr("运行中")
                        : lifecycleState === "external_running" ? qsTr("外部实例")
                        : failed ? qsTr("未就绪") : qsTr("未运行")
                    stateObjectName: "deviceMouseControlStatus"
                    stateColor: mouseControlTile.engineActive && !mouseControlTile.busy
                        ? tokens.successColor
                        : mouseControlTile.failed ? tokens.errorColor : tokens.disabledText

                    Row {
                        height: root.tokens.buttonHeight
                        spacing: 8

                        CompactSwitch {
                            objectName: "deviceMouseControlSwitch"
                            anchors.verticalCenter: parent.verticalCenter
                            tokens: root.tokens
                            // Keep the switch on while a planned restart can still be cancelled.
                            checkable: false
                            checked: mouseControlTile.engineActive || mouseControlTile.retryPending
                            enabled: root.mouseControl !== null && !mouseControlTile.busy
                                && !SettingsController.configurationReadOnly
                            Accessible.name: (Qt.platform.os === "linux" ? qsTr("Linux 原生指针控制") : qsTr("Mousemaster 指针控制"))
                            Accessible.checkable: true
                            Accessible.checked: checked
                            Accessible.description: mouseControlTile.stateText
                            onClicked: {
                                if (mouseControlTile.engineActive || mouseControlTile.retryPending)
                                    root.mouseControl.stop()
                                else
                                    root.mouseControl.start()
                            }
                        }

                        Label {
                            objectName: "deviceMouseControlToggleLabel"
                            anchors.verticalCenter: parent.verticalCenter
                            text: mouseControlTile.engineActive || mouseControlTile.retryPending
                                ? qsTr("已开启") : qsTr("已关闭")
                            font.family: root.tokens.fontFamily
                            font.pixelSize: root.tokens.fontSizeBody
                            color: root.tokens.textSecondary
                        }
                    }
                }

            }

        }
    }

    component DeviceTile: Rectangle {
        id: tile

        property var tokens
        property string iconName: ""
        property string titleText: ""
        property string descriptionText: ""
        property string stateText: ""
        property color stateColor: tokens.successColor
        property string stateObjectName: objectName + "_stateLabel"
        property bool focusTile: false
        default property alias actions: tileActions.data

        readonly property bool ownsPlate: tokens.ownsPlate("surfaces/card")
        implicitHeight: tileContent.implicitHeight + 26
        radius: tokens.cornerRadiusCard
        color: ownsPlate ? (focusTile ? tokens.accentSoft : "transparent")
            : focusTile ? tokens.accentSoft : tokens.surface
        border.width: ownsPlate ? 0 : 1
        border.color: focusTile ? tokens.accentLine : tokens.border

        SkinLayer {
            tokens: tile.tokens
            slotId: "surfaces/card"
            textureOpacity: tile.ownsPlate ? 1 : 0.24
        }

        ColumnLayout {
            id: tileContent
            anchors.fill: parent
            anchors.leftMargin: 16
            anchors.rightMargin: 14
            anchors.topMargin: 14
            anchors.bottomMargin: 12
            spacing: 0

            RowLayout {
                Layout.fillWidth: true
                spacing: 8

                Rectangle {
                    Layout.preferredWidth: 32
                    Layout.preferredHeight: 32
                    radius: 10
                    color: tile.focusTile ? tokens.accent : tokens.surfaceMuted

                    SvgIcon {
                        anchors.centerIn: parent
                        name: tile.iconName
                        size: 18
                        background: tile.focusTile ? tokens.accent : tokens.surfaceMuted
                        color: tile.focusTile ? tokens.accentText : tokens.textSecondary
                    }
                }

                Label {
                    objectName: tile.objectName + "_titleLabel"
                    Layout.fillWidth: true
                    Layout.minimumWidth: 0
                    text: tile.titleText
                    font.family: tokens.editorialDevicePage ? tokens.editorialFont : tokens.fontFamily
                    font.pixelSize: tokens.fontSizeSection
                    font.weight: Font.DemiBold
                    color: tokens.textPrimary
                    wrapMode: Text.Wrap
                }
            }

            StatusPill {
                objectName: tile.stateObjectName
                Layout.topMargin: 8
                tokens: tile.tokens
                label: tile.stateText
                ok: Qt.colorEqual(tile.stateColor, tile.tokens.successColor)
                severe: Qt.colorEqual(tile.stateColor, tile.tokens.errorColor)
                Accessible.name: label
            }

            Label {
                objectName: tile.objectName + "_descriptionLabel"
                Layout.topMargin: 6
                Layout.fillWidth: true
                Layout.minimumWidth: 0
                lineHeight: 16
                lineHeightMode: Text.FixedHeight
                text: tile.descriptionText
                font.family: tokens.fontFamily
                font.pixelSize: 12
                color: tokens.textTertiary
                wrapMode: Text.Wrap
            }

            Item { Layout.fillHeight: true }

            Flow {
                id: tileActions
                Layout.topMargin: 10
                Layout.fillWidth: true
                Layout.minimumWidth: 0
                Layout.minimumHeight: tokens.buttonHeight
                spacing: 4
            }
        }
    }

    // CSS radial-gradient 的椭圆径向渐变：Qt Shape 的 RadialGradient 只能画正圆，
    // 这里先把形状按半径比例画成正圆，再对 Shape 做纵向缩放，渐变随之变成椭圆。
    component HeroGlow: Shape {
        id: heroGlow
        required property Rectangle hero
        // 渐变中心相对卡片宽/高的比例（对应 CSS 的 at x% y%）
        required property real centerXFactor
        required property real centerYFactor
        // 椭圆半径相对卡片宽/高的比例（对应 CSS 的 120% 140%）
        required property real radiusXFactor
        required property real radiusYFactor
        // 相对半径的衰减位置（对应 CSS 的 transparent 55%）
        property real edgePosition: 0.55
        property color glowColor: "#21ffffff"

        preferredRendererType: Shape.CurveRenderer
        readonly property real radiusX: hero.width * radiusXFactor
        readonly property real radiusY: hero.height * radiusYFactor
        readonly property real yScale: radiusX > 0 ? radiusY / radiusX : 1
        readonly property real cornerX: hero.radius
        readonly property real cornerY: yScale > 0 ? hero.radius / yScale : hero.radius

        width: hero.width
        height: hero.height / yScale
        transform: Scale {
            origin.x: 0
            origin.y: 0
            yScale: heroGlow.yScale
        }

        ShapePath {
            strokeColor: "transparent"
            fillGradient: RadialGradient {
                centerX: heroGlow.width * heroGlow.centerXFactor
                centerY: heroGlow.height * heroGlow.centerYFactor
                centerRadius: heroGlow.radiusX
                // QtQuick.Shapes 的 RadialGradient 焦点默认在 (0,0) 而不是圆心，
                // 不显式对齐的话渐变会变成左上角顶出来的一道锥形。
                focalX: centerX
                focalY: centerY
                focalRadius: 0
                GradientStop { position: 0.0; color: heroGlow.glowColor }
                GradientStop { position: heroGlow.edgePosition; color: "#00ffffff" }
            }
            // 柔光层必须和卡片同样圆角，否则亮部所在的左上/右下会露出直角。
            // Shape 之后会纵向缩放 yScale，所以竖直方向的圆角半径要先除以 yScale。
            startX: heroGlow.cornerX
            startY: 0
            PathLine { x: heroGlow.width - heroGlow.cornerX; y: 0 }
            PathArc {
                x: heroGlow.width; y: heroGlow.cornerY
                radiusX: heroGlow.cornerX; radiusY: heroGlow.cornerY
            }
            PathLine { x: heroGlow.width; y: heroGlow.height - heroGlow.cornerY }
            PathArc {
                x: heroGlow.width - heroGlow.cornerX; y: heroGlow.height
                radiusX: heroGlow.cornerX; radiusY: heroGlow.cornerY
            }
            PathLine { x: heroGlow.cornerX; y: heroGlow.height }
            PathArc {
                x: 0; y: heroGlow.height - heroGlow.cornerY
                radiusX: heroGlow.cornerX; radiusY: heroGlow.cornerY
            }
            PathLine { x: 0; y: heroGlow.cornerY }
            PathArc {
                x: heroGlow.cornerX; y: 0
                radiusX: heroGlow.cornerX; radiusY: heroGlow.cornerY
            }
        }
    }
}
