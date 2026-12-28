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
| 云端快照硬门禁 | `verify_apple_snapshots.py --check-ios-phase2-dir` | `IOS-P2-01..14`（24 组 PNG + `.meta.json`）在 `ios-ci.yml` 全绿归档 |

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
