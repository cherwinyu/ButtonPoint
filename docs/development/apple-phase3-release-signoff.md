# ButtonPoint Phase 3 苹果双端发布与视觉签收清单

> 适用基线：`feat/apple-clients`（衔接 [apple-clients-ux-spec.md](apple-clients-ux-spec.md)、[apple-clients-cloud-qa-plan.md](apple-clients-cloud-qa-plan.md)、[ios-phase2-simulator-checklist.md](ios-phase2-simulator-checklist.md) 与 [apple-phase3-device-troubleshooting.md](../guides/apple-phase3-device-troubleshooting.md)）

## 1. macOS Developer ID 公证与 DMG 安装视觉签收

| 签收项 | 资产 / 契约来源 | 验收标准 |
| --- | --- | --- |
| DMG 窗口与背景 | `skin-spec/apple-assets/macos-dmg/dmg-layout-v1.json` + `dmg-background@2x.png` | Finder 打开 `660×400pt` 窗口，`@2x` 背景清晰无拉伸；`ButtonPoint.app` 居中落于 `(175, 200)`、`Applications` 替身落于 `(485, 200)`，居中蓝箭头对齐 |
| 菜单栏 4 态单色图标 | `skin-spec/apple-assets/menubar/buttonpoint-menubar-{idle,active,attention,stopped}.svg` | 在浅色/深色壁纸与不同显示器缩放下自动反色，无彩边或裁切 |
| `Info.plist` 与启动 | `apps/macos/Info.plist.template` | 含 `CFBundleExecutable=ButtonPoint`、`_buttonpoint._tcp` 声明与完整权限用途文案；Finder 双击及 `open ButtonPoint.app` 正常冷启动 |
| 签名与公证（有 Developer ID 后） | `APPLE_SIGNING_IDENTITY` + `notarytool` | `codesign -vvv --deep --strict`、`stapler validate`、`spctl -a -vv` 全绿，首次启动无 Gatekeeper 拦截 |

## 2. iOS App Store / TestFlight 上架与视觉签收

| 签收项 | 资产 / 契约来源 | 验收标准 |
| --- | --- | --- |
| AppIcon 三变体 | `skin-spec/apple-assets/ios-appicon/{AppIcon-Light-1024,AppIcon-Dark-1024,AppIcon-Tinted-1024}.png` + `Contents.json` | 拷入 `AppIcon.appiconset` 后，在主屏浅色、深色、着色三种模式下均无白边/黑边、主体居中落在 `824×824` 安全区内 |
| 审核权限文案 | `Info.plist` | `NSLocalNetworkUsageDescription`（发现并连接同局域网电脑）、`NSCameraUsageDescription`（扫描电脑端 60 秒配对二维码）、`NSMicrophoneUsageDescription`（按住说话推送 16 kHz 语音至已授权电脑）中英文准确无夸大 |
| 商店 / TestFlight 截图（5 帧） | 6.9"（iPhone 16 Pro Max）& 6.3"（iPhone 16 Pro） | ① D-pad + Voice Hold ② Touchpad 防误触大触控区 ③ Keys 31 项 4 分组 ④ Devices Bonjour + 60s 扫码配对 ⑤ EVA 08 双主题皮肤预览 |
| 云端快照硬门禁 | `verify_apple_snapshots.py --check-ios-phase2-dir` | `IOS-P2-01..14`（26 组 PNG + `.meta.json`）在 `ios-ci.yml` 全绿归档 |

## 3. 最小 4 项物理真机抽检视觉签收表

| 编号 | 真机物理项 | 预期界面/交互反馈 | 留证产物 |
| --- | --- | --- | --- |
| `PHYS-01` | macOS 27.3 TCC 弹窗与 `CGEventPost` | 权限卡冷启动不弹窗；点「去授权」先显 1 页前置说明 → 跳 `Privacy_Accessibility` → 授权后 1 秒轮询自动翻绿，实测指针与 `⌘/⌥` 注入生效 | 权限卡前后对比截图 |
| `PHYS-02` | 物理 RC003 / RC001 蓝牙断连重连 | 菜单栏图标在 `active` ↔ `idle` 准确切换；休眠唤醒后不静默替换绑定设备 ID | Device 页绑定状态截图 |
| `PHYS-03` | iOS 真机锁屏 / 切后台恢复 | 锁屏或切后台立即中止重连与麦采集；回前台顶栏清晰提示已安全停止，点击「连接」恢复 | 前后台恢复状态条截图 |
| `PHYS-04` | BlackHole 2ch + 外部输入法焦点打断 | `voice_ready` 前不亮 iOS 橙色麦指示灯；录中切窗触发 `voice_focus_changed` 明确提示且零残留音频 | Voice 页与手机提示截图 |

## 4. 中英文首发 Release Notes 模板

- **中文**：新增 ButtonPoint macOS 桌面端（菜单栏常驻、渐进式权限引导、RC003 蓝牙与 BlackHole 语音路由）与 iOS 客户端（LAN TLS 1.3 + Bonjour 自动发现、扫码/手动降级、4 页单手操控、急停保护与 `.clickpilotskin` / EVA 08 双主题皮肤兼容）。
- **English**: Introducing ButtonPoint for macOS (menu bar status host, progressive permission onboarding, RC003 BLE & BlackHole voice routing) and iOS (LAN TLS 1.3 + Bonjour discovery with QR/manual fallback, 4-page one-handed controls, always-reachable Emergency Stop, and `.clickpilotskin` / EVA 08 light & dark skin support).
## 5. 集成枝 `afe982b` 三方一致性核对结论（设计 × 程序 × QA）

> 核对基线：`feat/apple-clients` @ `afe982b`（设计分支 `afe982b` 五项全绿：macOS 22:52、iOS 22:53、Android 22:58、Linux 23:00、Windows 23:01 UTC+8，并已快进合入；合入后集成枝 Windows / Android / Linux 成功，macOS `52322899181` 与 iOS `52322899280` 第 1 次尝试于 23:25 UTC+8 因 hosted runner 未分配被取消、非用例失败；随后 macOS 第 2 次尝试于 23:29 UTC+8 成功，iOS 第 3 次尝试于 23:50 UTC+8 成功，集成枝 `afe982b` 五项全绿）。
> 前序集成实证：`bb44f6a` 设计分支五项全绿并已快进合入；合入后集成枝首次 CI 结论为 Windows / Android / Linux 成功，macOS `52304324586` 与 iOS `52304324672` 于 21:39 UTC+8 因 hosted runner 未分配被取消、非用例失败；随后 macOS 第 2 次尝试于 21:46 UTC+8 成功，iOS 第 2 次尝试于 21:48 UTC+8 成功，集成枝 `bb44f6a` 五项全绿。`9bcf109` 五项全绿（macOS 20:42、iOS 20:43、Android 20:46、Linux 20:48、Windows 20:54 UTC+8）；`f30c1a5` QA 分支五项全绿并合入，合入后集成枝 Windows / Android / Linux 成功，macOS `52300440093` 与 iOS `52300440185` 于 21:17 UTC+8 因 hosted runner 未分配被取消（非用例失败）。

| 核对维度 | 涉及文件 | 核对结果 | 后续动作 |
| --- | --- | --- | --- |
| 快照校验器 ↔ 生成器 ↔ CI 硬门禁 | `skin-spec/verify_apple_snapshots.py`、`apps/macos/build/generate_apple_snapshots.py`、`.github/workflows/{ios,macos}-ci.yml` | **一致且端到端全绿**：`MAC-SNAP-01..05` 14/14、`IOS-SNAP-01..05` 34/34、`IOS-P2-01..14` 26/26 全过；`verify_apple_snapshots.py` 已输出 `platform="ios"` 与 `screen="<page>:<state>"`，生成器侧也已补齐缺省兜底，双方零冲突。 | 无阻塞；注：生成器 `--platform all` 仅覆盖 `macos+ios` 48 组（不含 `ios-phase2`），但 CI 均分平台调用，不影响门禁。 |
| QA 跨端门禁一致性 | `feat/apple-clients-p2-qa`：`test_apple_phase2_ios_cross_qa.py` vs `bb44f6a` | **基本一致**：配对 13 状态 / 17 迁移、QR 6 字段与 `tls-sha256:` 防泄露、`streaming_v2` 640B 分帧账本、3 张 `1024×1024` 无 Alpha AppIcon、14 个 VoiceOver ID 与 Touchpad `≥110pt` 安全区均与设计规范完全对齐；QA 分支 `08e0e34`、`9572544`、`31d2062`、`effa907`、`f30c1a5` 均已 5/5 全绿并快进合入 `feat/apple-clients`（`9bcf109` 集成枝五项全绿，QA `f30c1a5` 已合入）。 | 已随 `9bcf109` 五项全绿，QA `f30c1a5` 已合入。 |
| Phase 3 资产打包接入 | `AppIcon.appiconset/`、`package_macos_adhoc.py`（含 `menubar/` 4 态 SVG）、双端 `Info.plist.template` | **已接入并有单测守门**：iOS AppIcon 三变体与 `skin-spec/apple-assets/ios-appicon/` 逐字节一致且已声明 `resources: [.process("Resources")]`；macOS 打包已纳入菜单栏 4 态单色 SVG、DMG 背景图、`dmg-layout-v1.json` 与 `/Applications` 软链接；双端 `Info.plist.template` 权限文案已接入 `plutil` / 单测门禁。 | 后续若在有 Finder GUI 的发布机打包，可按 `dmg-layout-v1.json` 生成 `.DS_Store` 使窗口坐标自动生效。 |
| 皮肤导出 JSON 跨端契约缺口 | `skin-spec/skin-builder.py`（`export-ios`）vs `mobile-controller/ios/Sources/ButtonPointProtocol/SkinBundleLoader.swift` | **已由 `2ed4a25` 修复并对齐**：`SkinBundleLoader.swift` 已新增 `IOSSkinTheme` / `IOSSkinThemes` 原生解码 `export-ios` 真实输出的 `themes.{light,dark}.{palette, fallbackCount, ...}` 嵌套结构（保留旧扁平字段兼容），且 `SkinBundleLoaderTests.swift` 已补齐 `testLoadRealSkinBuilderExportIOSNestedThemesJSON`。 | 已关闭并随 `08e0e34` → `9bcf109` → `f30c1a5` 全绿合入。 |

## 6. `85a90a3` macOS DMG 与截图设计核对结论（run `52414949846`）

> 核对基线：`feat/apple-clients` @ `85a90a3`；下载并核验了 [macOS cloud checks `52414949846`](https://github.com/cherwinyu/ButtonPoint/actions/runs/52414949846) 归档的 `ButtonPoint-0.8.122-macos-adhoc.dmg`（82 MB，SHA-256 `dcfd4fb02f123c136e711451f382c08d508016b73c1b3126a12b54696adaf538`）、`buttonpoint-macos-snapshots`（14 组 `MAC-SNAP-01..05` PNG）与仓外 `--smoke-launch` 日志。结论：**暂不通过最终视觉签收**，已整理以下待修复项交由程序 Bot 处理。

| 核对维度 | 实证结果 | 状态 | 修复建议 |
| --- | --- | --- | --- |
| 菜单栏 4 态单色 SVG 图标 | `buttonpoint-menubar-{idle,active,attention,stopped}.svg` 均为 `18×18` 纯黑 `#000000` 矢量，已打入 `Contents/Frameworks/menubar/`，`macos_app.py` 已设 `setIsMask(True)`，`--smoke-launch` 实证 `menubar_icon_exists: true`。 | 通过 | 保持现状。 |
| 真实主窗口截图证据 | `buttonpoint-macos-snapshots` 中的 `MAC-SNAP-01..05` 仍为 `generate_apple_snapshots.py` 用 PIL 绘制的示意线框图（5 页内容区相同），并非打包后 `ButtonPoint.app` 真实 Qt/QML 窗口截图；`--smoke-launch` 仅输出 JSON，未保存窗口截图。 | **待补齐（P1）** | 在 `--smoke-launch`（或 CI 校验步骤）增加 `root_window.grabWindow().save(...)` 输出真实主窗口 PNG 并作为 CI Artifact 上传，供设计二次视觉签收。 |
| Segoe UI 字体缺失与 macOS 字体链 | 日志实证 `qt.qpa.fonts: Populating font family aliases took 130 ms. Replace uses of missing font family "Segoe UI" with one that exists to avoid this cost.`；根因是 `qt_settings_app.py`（`_apply_ui_font_fallbacks`）、`Tokens.qml`、`ButtonPointWordmark.qml`、`CompactButton.qml`、`CompactToolTip.qml` 共 5 处硬编码 `"Segoe UI"` / `"Segoe UI Variable Display"` / `"Cascadia Mono"`，未对 `darwin` 分支切换原生字体。PIL 示意快照仅含英文，无法证明 Qt 中文回退效果。 | **缺陷（P1）** | 在 `darwin` 平台切换全局与 QML 字体链为 macOS 原生字体（如 `SF Pro Text` / `.AppleSystemUIFont` + `PingFang SC` / `Hiragino Sans GB`，等宽用 `SF Mono` / `Menlo`），消除启动字体警告并结合真实窗口截图验证中文字体渲染。 |
| 主窗口 macOS 标题栏与双托盘风险 | `main.qml` 标题栏仍常驻 Windows 风格右上角最小化/最大化/关闭按钮（`minimizeWindowButton` / `maximizeWindowButton`），未在 macOS 上隐藏或为左侧交通灯预留 `78pt` 安全边距；且 `main.qml` 仍含 `Platform.SystemTrayIcon`，与 `MacOSMenubarShell` 的 `QSystemTrayIcon` 并存，有双菜单栏图标风险。 | **缺陷（P1）** | 在 `Qt.platform.os === "osx"` 时隐藏 Windows 自绘窗口控制按钮、按规范留出左侧 `78pt` 交通灯安全区，并禁用 QML 侧 `Platform.SystemTrayIcon`，由 `MacOSMenubarShell` 唯一承载。 |
| macOS 应用图标（`.icns`） | `apps/macos/build/ButtonPointMacOS.spec` 中 `icon=None`，`Info.plist.template` 未声明 `CFBundleIconFile`，仓库尚无 `.icns` 产物，Finder / DMG 中会显示系统默认通用图标。 | **缺陷（P2）** | 基于现有 `1024×1024` 品牌图标生成符合 macOS Squircle 留白规范的 `ButtonPoint.icns`，接入 `ButtonPointMacOS.spec` 与 `Info.plist.template`。 |
| 菜单栏文案与快捷键 | 6 项结构基本符合 `apple-clients-ux-spec.md` §2.1；小瑕疵：`立即急停 (Emergency Stop)` 使用了半角括号（规范为全角「立即急停（Emergency Stop）」），且急停（`⌘⇧.`）与退出（`⌘Q`）尚未绑定快捷键显示。 | **小瑕疵（P2）** | 统一全角括号文案，并为急停与退出补齐 `QKeySequence` 快捷键提示。 |
