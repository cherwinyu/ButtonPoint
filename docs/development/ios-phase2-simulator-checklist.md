# Phase 2 iOS Simulator 可执行截图与无障碍验收对照清单

> 机器可读清单：[`skin-spec/ios-phase2-simulator-acceptance-v1.json`](../../skin-spec/ios-phase2-simulator-acceptance-v1.json)  
> 云端校验入口：`python3 skin-spec/verify_apple_snapshots.py --check-ios-phase2-dir <dir>`

## 1. 程序侧 Simulator 产物约定

每条验收用例在云端 `xcode-27` Simulator XCUITest / Snapshot 运行后，向输出目录写入成对文件：
- `<ID>__<device>__<theme>__<dynamicType>__<skin>.png`（非空白、分辨率不低于目标机型最小像素）
- `<ID>__<device>__<theme>__<dynamicType>__<skin>.meta.json`（由 XCUITest 导出的真实视图几何与无障碍遥测：`caseId`, `page`, `device`, `theme`, `dynamicType`, `skinId`, `stopButtonVisible`, `presentAccessibilityIdentifiers`, `metrics`）

## 2. 14 组必检场景对照表

| 用例 ID | 类别 | 页面 / 状态 | 机型 & 主题 & 字号 & 皮肤 | 必查 `accessibilityIdentifier` | 硬性几何 / 降级红线 |
| --- | --- | --- | --- | --- | --- |
| `IOS-P2-01` | 4 页主控 | `dpad` / `ConnectedReady` | iPhone 16 Pro · Light/Dark · Default · Default & EVA 08 | 顶栏状态 + Stop + 4 Dock + `bp.dpad.{ring,stick,voice_hold}` | Dock 距安全区 `≥8pt`、Voice Hold `≥52pt`、D-pad `≤280pt` |
| `IOS-P2-02` | 4 页主控 | `touchpad` / `ConnectedReady` | iPhone 16 Pro Max · Light/Dark · Default · Default & EVA 08 | 顶栏 + Stop + `bp.touchpad.surface` | 触控板距物理底边 `≥110pt`、左右 `≥16pt`、边缘保护 `≥20pt` |
| `IOS-P2-03` | 4 页主控 | `keys` / `ConnectedReady` | iPhone 16 Pro · Light/Dark · Default · Default | 顶栏 + Stop + `bp.dock.keys` | 4 分组、标准字号 2 列、热区 `≥44pt` |
| `IOS-P2-04` | 4 页主控 | `devices` / `BonjourListReady` | iPhone 16 Pro · Light/Dark · Default · Default & EVA 08 | 顶栏 + Stop + `bp.devices.{scan,skin_preview}` | 皮肤预览可见且展示 `fallbackCount` |
| `IOS-P2-05` | 三路配对 | `devices` / `LocalNetworkPrePrompt` | iPhone 16 Pro · Light · Default · Default | Stop + `bp.devices.scan` | 前置局域网说明可见，冷启动不抢弹系统框 |
| `IOS-P2-06` | 三路配对 | `devices` / `LocalNetworkDenied` | iPhone SE 3 · Light/Dark · Large · Default | Stop + `bp.devices.{qr,manual}` | 去设置 / 扫码 / 手动输入三路同屏可见 |
| `IOS-P2-07` | 三路配对 | `devices` / `ScanEmptyFallback` | iPhone 16 Pro · Dark · Default · Default | Stop + `bp.devices.{scan,qr,manual}` | 5s 空扫后自动展开扫码与手动入口 |
| `IOS-P2-08` | 三路配对 | `devices` / `QrScanning` | iPhone 16 Pro · Dark · Default · Default | Stop + `bp.devices.manual` | 扫码页保留退回手动输入入口 |
| `IOS-P2-09` | 三路配对 | `devices` / `ManualInput` | iPhone SE 3 · Light · Large · Default | Stop + `bp.devices.manual` | IP/端口/6 位码表单完整可见 |
| `IOS-P2-10` | 三路配对 | `devices` / `VerifyingFingerprint` | iPhone 16 Pro · Light/Dark · Default · Default | Stop | 6 位等宽配对码 + 8 组 `tls-sha256:` 短指纹核对可见 |
| `IOS-P2-11` | 三路配对 | `devices` / `AwaitingHostApproval` | iPhone 16 Pro · Light · Default · Default | Stop | 60s 倒计时上限明确可见 |
| `IOS-P2-12` | 三路配对 | `devices` / `PairingFailed` | iPhone 16 Pro · Dark · Default · Default | Stop + `bp.devices.{scan,qr}` | 错误原因明确且提供一键重试/重扫 |
| `IOS-P2-13` | 无障碍降级 | `keys` / `ConnectedReady` | iPhone 16 Pro · Light · `accessibility2` · Default | 顶栏 + Stop + `bp.dock.keys` | Keys 自动退化为 **1 列**、热区 `≥52pt`、Stop 不裁切 |
| `IOS-P2-14` | 无障碍降级 | `touchpad` / `ConnectedReady` | iPhone SE 3 · Dark · `accessibility5` · Default | Stop + `bp.dock.touchpad` + `bp.touchpad.surface` | **触控板底部安全区仍 `≥110pt`**、Dock 仅显图标（长按大字浮层）、Stop 不裁切 |

## 3. 云端 CI 一键校验命令

```bash
python3 skin-spec/verify_apple_snapshots.py --list-ios-phase2
python3 skin-spec/verify_apple_snapshots.py --check-ios-phase2-dir artifacts/snapshots/ios-phase2
```
