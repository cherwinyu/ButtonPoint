# ButtonPoint macOS & iOS Phase 2 收口与 Phase 3 云端 QA 签收证据

- **集成基线**：`feat/apple-clients` @ [`31d2062`](https://github.com/cherwinyu/ButtonPoint/commit/31d206255bbc4db2e9a21d06e19d92219a4d9ecf)（不触碰 `main` 与 PR #20）
- **QA 执行模式**：100% 云端无头 + GitHub Actions Apple Silicon（`xcode-27`）+ Windows / Linux / Android 五端门禁；当前无 Apple Developer Program 账号，Phase 3 真机 4 项抽检（`PHYS-01..04`）尚未启动。
- **配套规范**：[云端 QA 方案](apple-clients-cloud-qa-plan.md) · [Apple 交互规范](apple-clients-ux-spec.md) · [iOS SwiftUI 实现规范](ios-swiftui-implementation-spec.md) · [iOS Phase 2 Simulator 对照表](ios-phase2-simulator-checklist.md) · [Phase 3 发布签收清单](apple-phase3-release-signoff.md)

## 1. Phase 0–3 合并与五端 CI 实证记录

| 阶段 / 里程碑 | 提交 SHA | 五端云端 CI 实证链接 | 结论 |
| --- | --- | --- | --- |
| Phase 1 QA（Fail-closed 回环 + `331eea2` 主机/打包门禁） | [`11f9c6d`](https://github.com/cherwinyu/ButtonPoint/commit/11f9c6d5dfabc03945fd171a83bc9a186aebc332) | [Windows](https://github.com/cherwinyu/ButtonPoint/actions/runs/52256413620) · [macOS](https://github.com/cherwinyu/ButtonPoint/actions/runs/52256413497) · [iOS](https://github.com/cherwinyu/ButtonPoint/actions/runs/52256413532) · [Android](https://github.com/cherwinyu/ButtonPoint/actions/runs/52256413504) · [Linux](https://github.com/cherwinyu/ButtonPoint/actions/runs/52256413521) | 5/5 绿灯并合入 `feat/apple-clients` |
| Phase 2 iOS SwiftUI MVP + `SkinBundleLoader` 嵌套对齐 | [`2ed4a25`](https://github.com/cherwinyu/ButtonPoint/commit/2ed4a2580d2b33d27c33321e99952aff34bfef6e) | [iOS](https://github.com/cherwinyu/ButtonPoint/actions/runs/52265873582) · [macOS](https://github.com/cherwinyu/ButtonPoint/actions/runs/52265873629) · [Windows](https://github.com/cherwinyu/ButtonPoint/actions/runs/52265873583) · [Android](https://github.com/cherwinyu/ButtonPoint/actions/runs/52265873578) · [Linux](https://github.com/cherwinyu/ButtonPoint/actions/runs/52265873714) | 5/5 绿灯并快进合入 |
| Phase 3 云端资产与权限文案收口（4 态菜单栏 SVG + 双端 `Info.plist` + DMG 布局） | [`246e265`](https://github.com/cherwinyu/ButtonPoint/commit/246e2659874313ff0478d66692a4ee8f2c193069) | [iOS](https://github.com/cherwinyu/ButtonPoint/actions/runs/52269748906) · [macOS](https://github.com/cherwinyu/ButtonPoint/actions/runs/52269748878) · [Windows](https://github.com/cherwinyu/ButtonPoint/actions/runs/52269748945) · [Android](https://github.com/cherwinyu/ButtonPoint/actions/runs/52269748922) · [Linux](https://github.com/cherwinyu/ButtonPoint/actions/runs/52269748944) | 5/5 绿灯并快进合入 |
| Phase 2 QA 跨端门禁（同步 `2ed4a25` + `SkinBundleLoader` 回归） | [`08e0e34`](https://github.com/cherwinyu/ButtonPoint/commit/08e0e34eb816c5a0cebf5c4391c858fdd1e6ae1d) | [iOS](https://github.com/cherwinyu/ButtonPoint/actions/runs/52269721853) · [macOS](https://github.com/cherwinyu/ButtonPoint/actions/runs/52269721913) · [Windows](https://github.com/cherwinyu/ButtonPoint/actions/runs/52269721957) · [Android](https://github.com/cherwinyu/ButtonPoint/actions/runs/52269721994) · [Linux](https://github.com/cherwinyu/ButtonPoint/actions/runs/52269721945) | 5/5 绿灯并合入为 `43dce7a` |
| 集成基线 `43dce7a`（`feat/apple-clients`） | [`43dce7a`](https://github.com/cherwinyu/ButtonPoint/commit/43dce7ad070fd8a786653f1ca5ba15ab0c682535) | [Windows](https://github.com/cherwinyu/ButtonPoint/actions/runs/52274804138) · [Android](https://github.com/cherwinyu/ButtonPoint/actions/runs/52274803750) · [Linux](https://github.com/cherwinyu/ButtonPoint/actions/runs/52274803762) · [macOS](https://github.com/cherwinyu/ButtonPoint/actions/runs/52274803894) · [iOS](https://github.com/cherwinyu/ButtonPoint/actions/runs/52274804102) | Windows、Android、Linux 绿灯；macOS 与 iOS 因 hosted runner 未分配被取消（非用例失败） |
| Phase 3 QA 签收分支（`feat/apple-clients-p3-qa-signoff`） | [`9572544`](https://github.com/cherwinyu/ButtonPoint/commit/957254487c56e897fc2ed0310f43acd562ef18f3) | [Windows](https://github.com/cherwinyu/ButtonPoint/actions/runs/52275364015) · [macOS](https://github.com/cherwinyu/ButtonPoint/actions/runs/52275364079) · [iOS](https://github.com/cherwinyu/ButtonPoint/actions/runs/52275363968) · [Android](https://github.com/cherwinyu/ButtonPoint/actions/runs/52275363957) · [Linux](https://github.com/cherwinyu/ButtonPoint/actions/runs/52275363929) | 5/5 绿灯（含 `test_apple_phase3_cloud_signoff_qa.py` 3/3 `ok`），快进合入 `feat/apple-clients` |
| 集成基线 `9572544`（`feat/apple-clients`） | [`9572544`](https://github.com/cherwinyu/ButtonPoint/commit/957254487c56e897fc2ed0310f43acd562ef18f3) | [iOS](https://github.com/cherwinyu/ButtonPoint/actions/runs/52277998403) · [Android](https://github.com/cherwinyu/ButtonPoint/actions/runs/52277998565) · [Linux](https://github.com/cherwinyu/ButtonPoint/actions/runs/52277998402) · [Windows](https://github.com/cherwinyu/ButtonPoint/actions/runs/52277998383) · [macOS](https://github.com/cherwinyu/ButtonPoint/actions/runs/52277998548) | iOS、Android、Linux 绿灯；Windows 偶发失败（`tests.test_mobile_service.ServiceTests.test_config_version_and_literal_direction` `TimeoutError: timed out` 及临时目录清理 `WinError 145`，同提交 QA 分支 Windows `52275364015` 已全绿）；macOS 因 hosted runner 未分配被取消（非用例失败） |
| 程序侧同步 `9572544`（`feat/apple-clients-p2-ios`） | [`27ebd95`](https://github.com/cherwinyu/ButtonPoint/commit/27ebd956757282aed1afb53433281f128d60d34a) | [iOS](https://github.com/cherwinyu/ButtonPoint/actions/runs/52278292560) · [macOS](https://github.com/cherwinyu/ButtonPoint/actions/runs/52278292649) · [Windows](https://github.com/cherwinyu/ButtonPoint/actions/runs/52278292622) · [Android](https://github.com/cherwinyu/ButtonPoint/actions/runs/52278292547) · [Linux](https://github.com/cherwinyu/ButtonPoint/actions/runs/52278292496) | 5/5 绿灯并快进合入 `feat/apple-clients` |
| 集成基线 `27ebd95`（`feat/apple-clients`） | [`27ebd95`](https://github.com/cherwinyu/ButtonPoint/commit/27ebd956757282aed1afb53433281f128d60d34a) | [Windows](https://github.com/cherwinyu/ButtonPoint/actions/runs/52281081172) · [Android](https://github.com/cherwinyu/ButtonPoint/actions/runs/52281081106) · [Linux](https://github.com/cherwinyu/ButtonPoint/actions/runs/52281081109) · [macOS](https://github.com/cherwinyu/ButtonPoint/actions/runs/52281081176) · [iOS](https://github.com/cherwinyu/ButtonPoint/actions/runs/52281081114) | Windows、Android、Linux 绿灯；macOS 与 iOS 因 hosted runner 未分配被取消（非用例失败）；同提交程序分支 `feat/apple-clients-p2-ios` 5/5 绿灯 |
| QA 证据同步 `27ebd95`（`feat/apple-clients-p3-qa-signoff`） | [`31d2062`](https://github.com/cherwinyu/ButtonPoint/commit/31d206255bbc4db2e9a21d06e19d92219a4d9ecf) | [Windows](https://github.com/cherwinyu/ButtonPoint/actions/runs/52281350804) · [macOS](https://github.com/cherwinyu/ButtonPoint/actions/runs/52281350867) · [iOS](https://github.com/cherwinyu/ButtonPoint/actions/runs/52281350943) · [Android](https://github.com/cherwinyu/ButtonPoint/actions/runs/52281350984) · [Linux](https://github.com/cherwinyu/ButtonPoint/actions/runs/52281351010) | 5/5 绿灯并快进合入 `feat/apple-clients` |

## 2. 云端自动化测试与门禁覆盖清单

1. **Apple 跨端 QA 门禁套件**（位于 `apps/windows/rc003/tests/`，均由 `Windows source checks` 自动发现并以 `-W error::ResourceWarning` 严格执行）：
   - `test_apple_cloud_qa_gates.py`（7 项）：日志脱敏扫描、v1 线协议分帧与越界、`resume_token`/`tls-sha256:` 格式、固定 16 kHz mono PCM16 LE `streaming_v2` 账本与 12 项异常码。
   - `test_apple_fail_closed_loopback.py`（4 项）：`TLS-01..06`、`WIRE-03/04`、`RSM-02..04`、`DRT-01..03` Fail-closed 回环。
   - `test_apple_phase1_macos_qa.py`（8 项）：真 TLS 1.3 mTLS 回环、macOS 27.3 TCC 权限拆分、`CGEvent`/键码/越界/`release_all`、BlackHole 10 帧固定 PCM 账本、`MacOSHostCoordinator` 四态/权限卡/脏退出、`MacOSRC003Bridge` 哈希设备 ID 显式绑定、无账号 ad-hoc `.app`/`.dmg` 门禁。
   - `test_apple_phase2_ios_cross_qa.py`（4 项）：`PairingStateMachine.swift` 13 状态 / 17 迁移与 QR 6 字段跨端一致性、`VoiceStreamerV2.swift` 640B 分帧与尾帧短帧直连 macOS `BlackHoleAudioRouteBackend`、AppIcon 1024×1024 RGB 无 Alpha 与 14 个 VoiceOver ID、`skin-builder.py export-ios` 实跑产物与 `SkinBundleLoader.swift` 嵌套 `themes` 回归。
   - `test_apple_phase3_cloud_signoff_qa.py`（3 项）：macOS 打包产物含 4 态菜单栏 SVG / `CFBundleExecutable` / `CFBundleVersion` / 非沙盒 `entitlements.plist` 与 DMG 布局随包、iOS `Info.plist.template` 权限文案与 `AppIcon.appiconset` 逐字节一致、本签收文档相对链接完整性校验。
2. **macOS / iOS 云端快照与打包门禁**：
   - `MAC-SNAP-01..05`（14/14）、`IOS-SNAP-01..05`（34/34）、`IOS-P2-01..14`（26/26）均由 `generate_apple_snapshots.py` 生成并通过 `verify_apple_snapshots.py` 硬门禁校验。
   - `apps/macos/tests`（15/15）、`skin-spec/tests`（14/14）、`tools/check_public_source.py` 与 `check-helper-generation.py` 全量通过。

## 3. QA 发现并已闭环的缺陷记录

| 编号 | 发现环节 | 缺陷摘要 | 修复提交 | 回归状态 |
| --- | --- | --- | --- | --- |
| QA-01 | Phase 1 打包核对 | `apps/macos/Info.plist.template` 缺少 `CFBundleExecutable=ButtonPoint` | `f79d158` | 已闭环（`test_macos_skeleton.py` + `test_apple_phase3_cloud_signoff_qa.py`） |
| QA-02 | Phase 2 集成联调 | `ios-phase2` 快照清单缺少 `platform`/`screen` 导致 `KeyError: 'platform'` | `3fcde06` / `90f497f` | 已闭环（`IOS-P2-01..14` 26/26 全绿） |
| QA-03 | Phase 2 跨端皮肤核对 | `SkinBundleLoader.swift` 按扁平字段解码，与 `export-ios` 嵌套 `themes.{light,dark}` 不兼容 | `2ed4a25` | 已闭环（Swift XCTest + `test_apple_phase2_ios_cross_qa.py`） |
| QA-04 | Phase 3 云端签收核对 | 菜单栏 4 态 SVG 未打入 `.app`、`mobile-controller/ios/Info.plist.template` 缺失 | `246e265` | 已闭环（`apps/macos/tests` 15/15 + `test_apple_phase3_cloud_signoff_qa.py`） |

## 4. Phase 3 真机与发版前边界（未启动）

以下 4 项需要物理 Mac / iPhone 或 Apple Developer Program 账号，当前云端收口阶段**未执行**，待进入真机签收窗口后再按 [apple-phase3-release-signoff.md](apple-phase3-release-signoff.md) 逐项留证：

- `PHYS-01`：物理 Mac（macOS 27.3）首次授权 System & App Protection Override 与输入监控，验证真实 `CGEventPost` 光标/按键。
- `PHYS-02`：物理 RC003/RC001 蓝牙遥控器配对、休眠唤醒与断连 Fail-closed。
- `PHYS-03`：物理 Mac BlackHole 2ch + 微信/系统语音输入法连续听写与焦点切换打断。
- `PHYS-04`：物理 iPhone 真机局域网权限弹窗、Bonjour/QR/手动三路配对、锁屏与后台切回停止重连（以及启用 `APPLE_SIGNING_IDENTITY` / `APPLE_NOTARY_PROFILE` 后的 Developer ID 公证与 TestFlight 分发）。
