# ButtonPoint macOS & iOS 客户端体验与视觉规格书（Phase 0）

> 适用基线：`feat/apple-clients`（基于 `0.8.122` / PR #20 `37413f3`）  
> 核心硬约束：**全程云端开发、构建与视觉验收，不占用用户本地电脑**；复用仓库既有 `skin-spec/`、`device-profiles/` 与 `mobile-controller/docs/protocol.md`（v1 + `streaming_v2`）契约，不脱离当前核心功能。

---

## 1. 设计目标与跨端边界

1. **体验连续性**：Windows 与 macOS 保持同一套桌面心智（设备/遥控器、按键映射、语音听写、外观与皮肤）；Android 与 iOS 保持同一套 4 页操控心智与安全状态机。
2. **原生习惯尊重**：不照搬 Windows 窗口习惯到 macOS，也不把 Android Material 手势/底部栏直接套到 iOS；权限引导、菜单栏、手势避让、触感反馈与快捷键文案严格遵循 Apple 平台习惯。
3. **无开发者账号阶段（Phase 0–2）透明预期**：
   - macOS 输出 ad-hoc 签名 `.app` / `.dmg`（Phase 3 切换 Developer ID + 公证）；
   - iOS 在云端 Simulator 跑全量 XCTest / XCUITest / Snapshot，并产出未签名构建产物（Phase 3 接入 TestFlight）。
4. **云端可验收**：所有关键页面、主题（Light/Dark）、皮肤（默认 / EVA 08）和权限状态均通过云端 CI 自动渲染截图快照评审，不依赖本地电脑肉眼走查。

---

## 2. macOS 桌面端体验规范（`apps/macos/`）

### 2.1 菜单栏常驻（Status Bar）与主窗口架构

- **常驻入口**：macOS 端默认以菜单栏图标（`NSStatusItem`）常驻，关闭主窗口不退出后台接收服务（可勾选「退出时关闭」）。
- **菜单栏图标规范**：
  - 仅使用**单色 Template Image**（PDF/SVG 矢量或 `18×18pt` `@1x/@2x/@3x`），由系统自动适配浅色/深色壁纸与菜单栏反色；
  - 4 种可区分视觉态：
    1. `idle`（空闲/未连接）：标准轮廓图标；
    2. `active`（已连接手机或 RC003 遥控器）：实心/高亮小圆点标记；
    3. `attention`（权限缺失或脏退出待重新启用）：带角标叹号，点击直接弹出权限状态卡；
    4. `stopped`（急停已触发）：斜线禁用态，防止误以为仍在运行。
- **菜单栏下拉结构**（按高频优先，最多 1 级子菜单）：
  1. 当前状态行（不可点灰字：如 `手机接收已开启 · 已连接 iPhone` / `待授予控制权限`）
  2. **立即急停（Emergency Stop）**（快捷键 `⌘⇧.`，仅在活动会话或接收开启时高亮可用）
  3. 开关手机接收端（`开启 60 秒邀请配对…` / `暂停接收`）
  4. 权限状态检查…（未全绿时显示黄色状态点）
  5. 打开主窗口（Device / Buttons / Voice / Settings）
  6. 退出 ButtonPoint（`⌘Q`）

### 2.2 渐进式权限状态卡与 macOS 27.3 引导（防劝退核心）

> **背景**：macOS 27.3（2026-12 发布）将原「辅助功能」拆分为「输入监控（只读监听）」与「系统与 App 保护覆盖（System & App Protection Override，用于 `CGEventPost` 注入与跨应用控制）」，首次授权需经过系统强警告页与多步确认（约 9 次点击），并伴随菜单栏隐私提示。

- **原则 1：冷启动不轰炸弹窗**
  - 首次启动不连续弹出多个系统权限框；先展示主窗口顶部的轻量「**权限状态检查卡**」（也可从菜单栏一键唤出），用 3 行状态灯清晰呈现：
    | 权限项 | 对应能力 | 检测方式 | 触发时机 | 状态灯 |
    | --- | --- | --- | --- | --- |
    | **输入控制权限**（输入监控 + 系统与 App 保护覆盖 / 辅助功能） | 遥控器与手机移动光标、点击、按键注入、焦点检测 | `CGPreflightListenEventAccess()` + `AXIsProcessTrusted()` | 用户点击「去授权」或首次开启操控 | 绿（就绪）/ 黄（仅只读）/ 红（未授） |
    | **蓝牙权限** | 连接 RC003 / RC001 物理遥控器 | `CBManager.authorization` | 用户点击「绑定遥控器」时按需触发 | 绿 / 灰（未使用）/ 红 |
    | **虚拟音频路由（BlackHole）** | 手机/遥控器 16kHz 语音听写推流 | 检测 BlackHole 2ch 虚拟设备 | 用户首次进入 Voice 页或开启听写时按需触发 | 绿 / 灰（可选） |
  - 未授蓝牙或未装 BlackHole 时，**不阻塞**局域网手机键鼠控制。

- **原则 2：针对 macOS 27.3 强警告的前置 1 页说明（Pre-prompt）**
  - 用户点击「去授权输入控制」时，先弹出应用内极简引导 Sheet（不超 3 条短句 + 1 张示意）：
    1. **为什么需要**：仅用于在本机执行你通过遥控器或手机发起的光标移动与快捷键指令。
    2. **不会做什么**：不上传键盘内容、不读取无关文件，随时可点菜单栏「急停」或关闭接收。
    3. **接下来会看到什么**（macOS 27.3+ 提示）：系统会打开「隐私与安全性 → 系统与 App 保护覆盖」，并提示较严格的权限确认，勾选/添加 ButtonPoint 后本页会自动变绿。
  - 点击 Sheet 主按钮「打开系统设置」后：
    1. 先调用 `AXIsProcessTrustedWithOptions` 触发系统注册；
    2. 再打开 `x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility`；
    3. 前台每 1 秒轮询权限状态（最多 60 秒或窗口关闭时停止），授权成功后自动翻绿并收起提示，无需用户手动重启检查。

### 2.3 LAN TLS 60 秒邀请配对与安全提示（桌面端）

- **接收端默认关闭**：与 `protocol.md` 一致，桌面端启动默认关闭手机接收，且检测到 `dirty_shutdown` 脏退出标记时，顶部出现醒目提示条：「上次异常退出，为确保安全已暂停手机控制，请确认后手动重新开启」。
- **60 秒邀请窗口交互**：
  - 点击「邀请新手机（60 秒）」后弹出倒计时卡片，展示：
    1. **6 位一次性配对码**（大号等宽字体）；
    2. **桌面端 TLS 证书短指纹**（如 8 组十六进制校验串）与**配对二维码**（内含 `host:port`、服务名、一次性配对码与证书指纹，供 iOS 局域网拒权或 Bonjour 不可用时扫码直连）；
    3. 收到手机握手后弹出明确确认框（显示手机名称 + 手机证书短指纹），点「允许」后绑定双向 Pinning 身份；超时或点击「取消」立即失效。

### 2.4 macOS 桌面视觉微调（复用 Qt/QML 89 槽位）

- **窗口与标题栏**：保留现有 Qt/QML 主页面（`DevicePage` / `ButtonsPage` / `VoicePage` / `SettingsDialog`）与 `skin-spec` 89 个 `windows` 槽位；标题栏左侧为 macOS 红黄绿交通灯预留 `78pt` 安全宽度，隐藏 Windows 风格右上角最小化/最大化/关闭按钮。
- **快捷键符号本地化**：所有按键标签与映射预览自动将 `Ctrl` / `Alt` / `Win` 渲染为 `⌃` / `⌥` / `⌘`；`window.switch_app` 文案从「任务视图（Task View）」适配为「调度中心（Mission Control）」。
- **图标资产**：产出符合 macOS 规范的 `.icns` 应用图标（含 `16/32/128/256/512/1024px` 及 `@2x` 圆角 Squircle 留白规范）与菜单栏单色 Template Icon。

---

## 3. iOS 客户端体验规范（`mobile-controller/ios/`，SwiftUI）

### 3.1 4 页信息架构与 Android 对齐边界

iOS 端保持与 Android 相同的 **4 页底部 Dock 结构**，降低跨端学习成本，同时用原生 SwiftUI 重做交互细节：

| 页面 | Android 对应 | 保持一致的核心能力 | 按 iOS 习惯重做的体验 |
| --- | --- | --- | --- |
| **1. D-pad（方向环）** | `directions` | 方向环 + 中心摇杆（Pointing Stick）、左/右键、Enter、按住说话（Voice Hold） | 原生手势优先级隔离、按压/释放分层触感（`UIImpactFeedbackGenerator`）、Dynamic Type 字体防裁切 |
| **2. Touchpad（触控板）** | `touchpad` | 单指移动（`dx/dy ≤ 128`）、双指滚轮（`≤ 8`）、单击/右键、拖拽开关（按主机 `capabilities` 显隐） | 严格边缘/底部安全区避让、顺滑惯性阻尼与清晰禁用态占位 |
| **3. Keys（按键库）** | `library` | 31 个允许动作，保持 4 分组（Mouse / Navigation & input / Windows & editing / Sound & media），发送带 `expected` 校验 | SwiftUI `NavigationStack` + 分组圆角卡片 + 触感点击反馈 + `action_mapping_changed` 轻量 Toast |
| **4. Devices（设备与皮肤）** | `devices` | 保存多台电脑（A/B/C，单活跃目标）、连接/断开、映射同步（`config_get`/`config_update` 冲突刷新）、外观与皮肤（内置默认 / EVA 08、导入 `.clickpilotskin`、Light/Dark 预览与 fallback 计数） | SwiftUI 表单 + 半屏 `Sheet` 配对向导、Bonjour 自动发现列表 + 扫码/手动降级入口 |

- **全局顶栏（4 页常驻）**：
  - 左侧：连接状态胶囊（绿点已连电脑名 / 黄点重连中 / 灰点未连）；
  - 右侧：**急停按钮（Stop）**固定常驻（红色高对比胶囊，单手拇指可触达，点击立即发送急停、释放按键/拖拽、中止语音并清空 `resume_token`）。

### 3.2 单手操控布局、底部安全区与边缘手势避让（硬性尺寸约束）

> iOS 全屏手势（底部 Home Indicator 上滑回桌面、左右边缘侧滑返回）极易与单手触控板/方向环操作冲突，必须以硬性数值写死并纳入云端 Snapshot 检查：

1. **底部 Dock 安全区**：
   - Dock 整体位于 `safeAreaInsets.bottom` 之上，额外保留 `8pt` 呼吸间距；
   - Dock 高度 `56pt`，单个 Tab 点击热区不小于 `44×44pt`。
2. **Touchpad 触控板防误触隔离区**：
   - 触控板容器底部与 Dock 顶部之间保留 `≥ 12pt` 间距（在有 Home Indicator 的机型上，触控板最底端距屏幕物理底边总计 `≥ 110pt`）；
   - 触控板左右两侧距屏幕物理边缘保留 `≥ 16pt` 视觉留白 + `20pt` 边缘手势保护，并在活跃操控页启用 `preferredScreenEdgesDeferringSystemGestures = [.bottom, .left, .right]`，让系统边缘手势需要二次滑动才生效；
   - 顶部工具条（左键 / 右键 / 拖拽 / 急停）与触控板之间保留 `≥ 12pt` 间距，避免点击误漂移光标。
3. **D-pad 与 Voice Hold 单手区**：
   - 方向环居中偏下放置（适配 6.1" 与 6.9" 单手拇指热区），方向环直径按屏宽自适应 `min(screenWidth - 64pt, 280pt)`；
   - 按住说话按钮最小高度 `52pt`，支持滑动上移取消（与 `voice_cancel` 对应），手指滑出安全区或切页时触发 `page_changed` 立即终止活跃输入。

### 3.3 LAN TLS + Bonjour 发现与局域网拒权降级流程

1. **权限前置说明与 `Info.plist` 文案**：
   - 首次进入「添加/搜索电脑」时，先展示 1 行轻量卡片说明「需要局域网权限以自动发现同一 Wi-Fi 下的 Windows/macOS 电脑」，点击「开始扫描」再触发系统 `NSLocalNetworkUsageDescription` 弹窗；
   - `Info.plist` 声明 `NSBonjourServices`（服务类型由程序 Bot 在 `protocol.md` 冻结，如 `_buttonpoint._tcp`）。
2. **正常发现与配对路径（Bonjour 可用）**：
   - 列表展示局域网内开启邀请或已保存的桌面主机（含平台图标 Windows/macOS + 主机名 + 信任状态）；
   - 点击未绑定主机 → 弹出半屏配对 Sheet → 输入桌面端 6 位一次性配对码（或直接扫码填入）→ 展示双向 TLS 证书短指纹核对 → 桌面端点击允许后完成绑定并进入 `ready`。
3. **局域网权限被拒 / Bonjour 不可用时的降级路径（必做）**：
   - 当检测到底层返回 `kDNSServiceErr_PolicyDenied` / `NWError.posix(.EACCES)` 或扫描 5 秒无结果时，**不展示死胡同空态**，在同一页面同时给出：
     1. **路径 A（恢复权限）**：清晰指引「前往系统设置 → ButtonPoint → 开启本地网络」，附一键跳转 `UIApplication.openSettingsURLString`；
     2. **路径 B（扫码直连）**：点击「扫描桌面端配对二维码」直接解析 `host:port` + 一次性配对码 + 证书指纹（若系统仍拦截局域网出站，明确提示需先开启本地网络开关）；
     3. **路径 C（手动输入地址）**：展开表单输入 `IP / 主机名`、`端口`、`6 位配对码` 与证书指纹核对，支持跨子网或公司禁用 mDNS 广播的局域网场景。

### 3.4 安全、重连与语音状态机文案对齐

- **切后台 / 锁屏规则**：与 `protocol.md` 对齐，App 切出前台、切换目标电脑、锁屏或点击急停时，立即中止重连与语音采集，并在恢复前台时于顶栏状态条明确提示（如「已切出前台，控制与语音已安全停止」），不静默重放历史动作。
- **语音 `voice_ready` 门禁**：按下说话按钮后先进入 `准备中（等待电脑确认）` 态；**收到 `voice_ready` 回执前严禁打开 iPhone 麦克风**；达到 60 秒上限或收到 `voice_busy` / `voice_focus_changed` / `voice_route_unavailable` 时，使用与 Android `strings.xml` 对齐的中英文明确提示，并给出单次轻震反馈。
- **映射版本冲突（`profile_conflict`）**：编辑按键映射保存遇到 revision 冲突时，不静默覆盖，弹出提示「电脑端按键映射已更新，请刷新后再保存」并一键重新 `config_get`。

---

## 4. 皮肤系统（`skin-spec/`）Apple 适配规范

- **零重复制作成本**：
  - `macos` profile 继承 `windows` v1 契约（89 个槽位 + `appearance.windows` 标题/editorial 字段）；
  - `ios` profile 继承 `android` v1 契约（67 个槽位 + 4 页/方向环/触控板/Dock 色卡）。
  - 既有 Windows / Android / Dual `.clickpilotskin` 皮肤包（包括内置 EVA 08）可直接导入 macOS 与 iOS，无需作者重画两份素材。
- **机器可读规格文件**：`skin-spec/apple-profiles-v1.json` 冻结了 `macos` 与 `ios` 的继承映射、Apple 专属视觉约束（菜单栏 Template Icon、交通灯安全边距、iOS Home Indicator / 边缘手势保护区）及云端预览命令。
- **CLI 扩展（`skin-spec/skin-builder.py`）**：
  - 支持 `validate --platform macos|ios|apple`、`inspect --platform macos|ios|apple`、`diff --platform macos|ios|apple`；
  - 支持 `preview --platform macos|ios --theme light|dark [--dry-run]`（Phase 0 CI 可用 `--dry-run` 校验云端渲染命令与输出路径，Phase 1/2 接入真实离屏 QML / Simulator Snapshot）。

---

## 5. 云端 UI Snapshot 截图验收矩阵（零占用本地电脑）

所有视觉与交互布局验收均在 GitHub Actions Apple Silicon runner（`macos-latest` / `xcode-27`）上自动产出 PNG 截图并归档为 CI Artifact，评审通过后方可进入合并：

### 5.1 macOS 离屏 QML 快照矩阵（Phase 1 接入）

| 用例 ID | 页面 / 状态 | 主题 | 皮肤 | 验收要点 |
| --- | --- | --- | --- | --- |
| `MAC-SNAP-01` | 权限状态检查卡（3 项未授 + 27.3 前置引导 Sheet） | Light & Dark | Default | 交通灯 `78pt` 不重叠、3 项状态灯清晰、文案无截断 |
| `MAC-SNAP-02` | 主窗口 Device 页（已开启 60s 邀请二维码 + 6 位码 + 指纹） | Light & Dark | Default & EVA 08 | 二维码与等宽配对码对比度达标、皮肤槽位无 fallback 异常 |
| `MAC-SNAP-03` | 主窗口 Buttons 页（快捷键显示 `⌘/⌥/⌃`） | Light & Dark | Default & EVA 08 | 无残留 Windows `Ctrl/Win` 字样、卡片对齐正常 |
| `MAC-SNAP-04` | 主窗口 Voice 页（未装 BlackHole 提示态 & 就绪态） | Light & Dark | Default | 提示不阻塞键鼠功能、状态层级清晰 |
| `MAC-SNAP-05` | Settings → Appearance & Skins 预览对话框 + 脏退出提示条 | Light & Dark | EVA 08 | 预览图与 fallback 计数准确、脏退出横幅高对比可见 |

### 5.2 iOS Simulator SwiftUI 快照矩阵（Phase 2 接入）

| 用例 ID | 页面 / 状态 | 机型（Simulator） | 主题 / Dynamic Type | 皮肤 | 验收要点 |
| --- | --- | --- | --- | --- | --- |
| `IOS-SNAP-01` | D-pad 方向环 + Voice Hold（空闲 & 按住准备中） | iPhone 16 Pro (6.3") & iPhone SE/小屏 | Light & Dark / Default & Large | Default & EVA 08 | 方向环不裁切、Stop 急停常驻、底部 Dock 避让 Home Indicator |
| `IOS-SNAP-02` | Touchpad 触控板（已连 & 未连占位） | iPhone 16 Pro & iPhone 16 Pro Max | Light & Dark / Default | Default & EVA 08 | 底部距物理底边 `≥ 110pt`、左右边距 `≥ 16pt`、不与顶栏重叠 |
| `IOS-SNAP-03` | Keys 按键库（4 分组 + `action_mapping_changed` Toast） | iPhone 16 Pro | Light & Dark / Large | Default | 31 项动作无截断、热区 `≥ 44pt` |
| `IOS-SNAP-04` | Devices 页（Bonjour 发现列表 + 60s 配对 Sheet） | iPhone 16 Pro | Light & Dark / Default | Default & EVA 08 | 6 位码与证书指纹清晰、皮肤预览开关与 fallback 计数可见 |
| `IOS-SNAP-05` | 局域网拒权降级态（去设置 + 扫码 + 手动输入表单） | iPhone 16 Pro & 小屏 | Light & Dark / Large | Default | 三条恢复/降级路径首屏可见、表单不被键盘遮挡 |

---

## 6. 中英文安装与权限指引文档大纲（供 Phase 1–3 同步落地）

1. `docs/guides/macos-setup.md`（中英双语）：
   - 下载 `.dmg` 安装与 Gatekeeper 说明（区分 Phase 1–2 ad-hoc 验证包与 Phase 3 公证正式包）；
   - 图文分步授予「输入监控」与 macOS 27.3「系统与 App 保护覆盖」；
   - 可选安装 BlackHole 2ch 并配置微信输入法 / 系统听写；
   - RC003 蓝牙绑定与急停/故障排查。
2. `docs/guides/ios-lan-control.md`（中英双语）：
   - 局域网权限授权与 Bonjour 自动发现；
   - 60 秒邀请配对码 + TLS 证书指纹核对；
   - 局域网被拒或跨网段时的扫码 / 手动地址连接；
   - 皮肤导入与 EVA 08 切换、切后台/锁屏安全断连说明。
