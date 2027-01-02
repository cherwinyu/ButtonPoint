# ButtonPoint iOS（SwiftUI）Phase 2 实现规格书：AppIcon、无障碍与三路配对状态机

> 适用基线：`feat/apple-clients-p2-design`（承接 `apple-clients-ux-spec.md` 与 `skin-spec/apple-layout-tokens-v1.json`）  
> 机器可读规格：[`skin-spec/ios-appicon-and-a11y-spec-v1.json`](../../skin-spec/ios-appicon-and-a11y-spec-v1.json)  
> 皮肤导出命令：`PYTHONPATH=apps/windows/rc003/src python3 skin-spec/skin-builder.py export-ios <archive.clickpilotskin> <out_dir>`

---

## 1. iOS AppIcon 规格清单（Xcode 27 / iOS 27 `AppIcon.appiconset`）

采用 Apple 单尺寸（Single Size）Asset Catalog 规范，无需手切 18 张历史小尺寸：

| 外观变体（`appearances`） | 文件名 | 尺寸（px） | 色彩空间与通道 | 视觉规范 |
| --- | --- | --- | --- | --- |
| **Light（默认）** | `AppIcon-Light-1024.png` | `1024×1024` | `sRGB` 8-bit，**严禁透明通道（No Alpha）** | 浅底高对比主体，核心图形落在居中 `824×824` 安全区（留白 `100px` 避让系统圆角遮罩） |
| **Dark（深色）** | `AppIcon-Dark-1024.png` | `1024×1024` | `sRGB` 8-bit，无透明通道 | 深灰/纯黑渐变底 + 提亮边缘描边，与深色主屏一致 |
| **Tinted（着色）** | `AppIcon-Tinted-1024.png` | `1024×1024` | `sRGB` 灰度/高对比单色，无透明通道 | 供 iOS 主屏自定义色调渲染，主体与背景亮度差 `≥ 4.5:1` |

- `Contents.json` 必须将 `idiom` 设为 `"universal"`、`platform` 设为 `"ios"`、`size` 设为 `"1024x1024"`，并分别为 Dark（`luminosity: dark`）与 Tinted（`luminosity: tinted`）声明对应条目。

---

## 2. VoiceOver 无障碍规范

所有高频操控与安全控件必须绑定固定 `accessibilityIdentifier`（供云端 XCUITest 与 Snapshot 定位）与中英文双语 `accessibilityLabel` / `accessibilityHint`：

| 控件 | `accessibilityIdentifier` | `accessibilityLabel`（中文 / EN） | `accessibilityTraits` | 朗读/交互要求 |
| --- | --- | --- | --- | --- |
| 全局连接状态胶囊 | `bp.header.status` | 连接状态：已连接 `<主机名>` / Connection status | `.isStaticText` | 状态切换时触发 `UIAccessibility.post(.announcement)` |
| 全局急停按钮 | `bp.header.stop` | 立即急停 / Emergency Stop | `.isButton` | 始终在朗读顺序最前两位；触发重触感并播报「控制已停止」 |
| 底部 4 页 Dock | `bp.dock.<dpad\|touchpad\|keys\|devices>` | 方向环 / 触控板 / 按键库 / 设备 | `.isButton`, `.isSelected` | 热区 `≥ 44×44pt`，绑定 `.accessibilityShowsLargeContentViewer` |
| D-pad 方向环与中心摇杆 | `bp.dpad.ring` / `bp.dpad.stick` | 方向键 / 中心指针摇杆 | `.isAdjustable` / `.allowsDirectInteraction` | 支持 VoiceOver 逐项点击上/下/左/右/确认，不强制连续拖拽 |
| 按住说话按钮 | `bp.dpad.voice_hold` | 按住说话 / Hold to talk | `.isButton` | 提示「收到电脑确认后开始录音，上滑取消」；进入 `voice_ready` 时播报「开始录音」 |
| Touchpad 触控板 | `bp.touchpad.surface` | 触控板 / Touchpad | `.allowsDirectInteraction` | 未连主机时标记 `.isNotEnabled` 并朗读「连接电脑后可使用触控板」 |
| Keys 31 项动作按钮 | `bp.keys.action.<action_id>` | 动作名称（如「左键点击」「切换应用」） | `.isButton` | 分组标题标记 `.isHeader`，便于 VoiceOver 按标题跳转 |
| Devices 配对与皮肤预览 | `bp.devices.scan` / `bp.devices.qr` / `bp.devices.manual` / `bp.devices.skin_preview` | 扫描附近电脑 / 扫码配对 / 手动输入地址 / 预览皮肤 | `.isButton` | 皮肤预览必须朗读当前主题与 fallback 计数 |

---

## 3. Dynamic Type 与超大字号（`AX1`–`AX5`）降级规则

遵循「**安全与防误触红线绝对不可让步**」原则，按字号区间分级降级：

| 字号档位 | 顶栏与 Stop 按钮 | 底部 4 页 Dock | Touchpad & D-pad | Keys 按键库 | Devices & 配对 Sheet |
| --- | --- | --- | --- | --- | --- |
| **Default – XXXL** | 左侧状态胶囊单行显示，右侧 Stop 胶囊固定 `≥ 76×36pt` | 图标 + 1 行短标签，高度 `56pt` | Touchpad 距底边 `≥ 110pt`；D-pad `min(W-64, 280)pt` | 2 列圆角网格，最小行高 `44pt` | 配对码 6 位单行等宽 `28pt`，指纹 2 行分组 |
| **AX1 – AX3（辅助大字）** | 状态胶囊限 1 行尾部省略（`.lineLimit(1)`），**Stop 按钮绝不换行或被挤出屏幕** | Dock 保持 `56pt` 高度，隐藏副标题仅保留清晰图标 + 精简短词，长按弹出 Large Content Viewer | **Touchpad `≥ 110pt` 底部安全区与 `20pt` 边缘保护硬性不变**；顶部工具条改为可横向滚动胶囊 | 自动退化为 **1 列纵向列表**，每行文字最多 2 行，热区 `≥ 52pt` | 配对 Sheet 启用 `ScrollView`，6 位码分组 `XXX XXX` 居中，三路降级按钮全宽纵向堆叠 |
| **AX4 – AX5（最大辅助字）** | 顶栏右侧 Stop 退化为高对比红底「停 / Stop」紧凑胶囊（热区仍 `≥ 44×44pt`） | Dock 仅显示高对比图标（长按触发 Large Content Viewer 大字浮层） | D-pad 方向环与 Voice Hold 允许垂直滚动避让，严禁裁切按钮 | 1 列全宽按钮，分组头自动换行 | 证书指纹自动按 4 组/行换行，所有表单按钮全宽不截断 |

---

## 4. 三路配对降级状态机表（Bonjour / 扫码 / 手动 `IP:port`）

与 `mobile-controller/docs/protocol.md`（LAN TLS 1.3 mTLS + `tls-sha256:<64-hex>` + 60 秒一次性配对码）严格对齐：

| 当前状态 | 触发事件 | 下一状态 | UI 呈现 | 协议 / 系统动作 |
| --- | --- | --- | --- | --- |
| `Idle` | 用户点击「添加/搜索电脑」 | `LocalNetworkPrePrompt`（首次）或 `ScanningBonjour`（已授权） | 首次展示 1 行局域网权限说明卡，含「开始扫描」主按钮 | 不提前触发系统权限弹窗 |
| `LocalNetworkPrePrompt` | 用户点击「开始扫描」 | `ScanningBonjour` | 显示扫描进度条 + 底部固定「扫码 / 手动连接」快捷入口 | 启动 `NWBrowser` 浏览 `_buttonpoint._tcp.` |
| `ScanningBonjour` | 发现桌面端广播主机 | `BonjourListReady` | 列表显示主机名、Windows/macOS 图标、信任状态 | 解析服务端口与主机信息 |
| `ScanningBonjour` | 收到 `PolicyDenied` / `EACCES` | `LocalNetworkDenied` | **立即展示三路降级卡**：① 去系统设置开启本地网络 ② 扫码直连 ③ 手动输入地址 | 停止 `NWBrowser`，记录拒权原因 |
| `ScanningBonjour` | 5 秒内未发现任何主机 | `ScanEmptyFallback` | 保持后台低频扫描，首屏同时展开「扫码配对」与「手动输入 IP:端口」入口 | 允许随时重试扫描 |
| `BonjourListReady` | 用户点击未绑定主机 | `PairingCodeEntry` | 弹出半屏配对 Sheet：6 位配对码输入框 +「切换扫码」入口 | 建立 TLS 1.3 握手预检以读取服务端证书指纹 |
| `LocalNetworkDenied` / `ScanEmptyFallback` / `PairingCodeEntry` | 用户点击「扫码配对」 | `QrScanning` | 打开相机扫码框（若无相机权限则引导设置或退回手动输入） | 解析 `host:port`、6 位配对码与期望 `tls-sha256:` 指纹 |
| `LocalNetworkDenied` / `ScanEmptyFallback` | 用户点击「手动输入」 | `ManualInput` | 表单：`IP/主机名`、`端口`、`6 位配对码`、可选期望指纹 | 本地校验端口范围与 6 位数字格式 |
| `PairingCodeEntry` / `QrScanning` / `ManualInput` | 提交配对信息 | `VerifyingFingerprint` | 展示两端短指纹核对卡（8 组十六进制）+「确认一致并连接」按钮 | 核对 TLS 1.3 服务端证书 `tls-sha256:`（扫码带指纹不匹配时直接 Fail-closed 拦截） |
| `VerifyingFingerprint` | 用户确认指纹 | `AwaitingHostApproval` | 显示 60 秒倒计时与「等待电脑端点击允许…」 | 发送带一次性配对码的 `hello`（mTLS 双向证书） |
| `AwaitingHostApproval` | 收到 `ready`（含 `session` / `resume_token`） | `ConnectedReady` | 关闭 Sheet，顶栏胶囊翻绿，保存目标到 A/B/C 槽位并持久化双向 Pinning 指纹 | 启动心跳（`< 1.65s`）并 `config_get` |
| `AwaitingHostApproval` | 收到 `denied`（配对码错/过期/被拒） | `PairingFailed` | 红字提示原因（如「配对码错误或 60 秒窗口已过期」），保留重试与重扫入口 | 立即关闭 TLS 连接、不保存任何凭据 |
| 任意连接中状态 | App 切后台 / 锁屏 / 点击 Stop 急停 | `Idle` | 顶栏提示「已安全停止连接与配对」 | 中止所有连接尝试与麦克风、清空 `resume_token` |

---

## 5. SwiftUI 皮肤资源包导出格式（`skin-builder.py export-ios`）

运行 `skin-builder.py export-ios <archive> <out_dir> [--skin-id <id>]` 后，输出可直接打包进 Xcode `Bundle.module` 或由 App 运行时导入的目录：

```text
<out_dir>/
├── ios-skin-bundle.json   # 元数据、visualFingerprint、light/dark 命名色卡、fallbackCount、iOS 布局 token
└── assets/
    ├── light/<slot>.png   # 仅包含已通过 v1 校验且非透明的有效槽位图
    └── dark/<slot>.png
```

- 默认皮肤与 EVA 08 皮肤均走同一套 `ios-skin-bundle.json` schema；SwiftUI 只需按 `themes.<light|dark>.palette` 与 `themes.<light|dark>.effectiveAssets` 渲染，未提供的槽位自动回退到系统原生控件样式，并直接展示 `fallbackCount`。
