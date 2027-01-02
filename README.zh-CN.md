<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/brand/buttonpoint-logo-dark.png">
    <img src="docs/brand/buttonpoint-logo.png" alt="ButtonPoint 坐椅子剪影标志" width="128">
  </picture>
</p>

# ButtonPoint

[English](README.md) | 简体中文

[![Windows checks](https://github.com/cherwinyu/ButtonPoint/actions/workflows/windows-rc003-ci.yml/badge.svg?branch=main)](https://github.com/cherwinyu/ButtonPoint/actions/workflows/windows-rc003-ci.yml)
[![Android checks](https://github.com/cherwinyu/ButtonPoint/actions/workflows/android-ci.yml/badge.svg?branch=main)](https://github.com/cherwinyu/ButtonPoint/actions/workflows/android-ci.yml)
[![Linux checks](https://github.com/cherwinyu/ButtonPoint/actions/workflows/linux-compatibility.yml/badge.svg?branch=main)](https://github.com/cherwinyu/ButtonPoint/actions/workflows/linux-compatibility.yml)
[![License: GPL-3.0-only](https://img.shields.io/badge/License-GPL--3.0--only-blue.svg)](LICENSE.md)

用兼容的蓝牙遥控器或 ButtonPoint Android 伴侣应用控制 Windows 电脑。支持单击/双击/长按按键映射、可选的 Mousemaster 指针控制，以及将遥控器语音接入支持的桌面输入流程。

> **推荐输入法：微信输入法（WeType）。** ButtonPoint 为微信输入法提供了专门的语音适配，包括遥控器语音键触发语音输入、长语音接续缓存（`WeTypeMicProbe.exe`）以及语音期间恢复播放保护。微信输入法需由用户自行安装，ButtonPoint 与腾讯/微信输入法无官方关联。记事本与 Microsoft Edge 真实编辑器验收已在 `0.8.105` 通过（[#7](https://github.com/cherwinyu/ButtonPoint/issues/7)）；发起语音前请确保目标输入框已切换为微信输入法，以便 `wetype_update.exe` 正常运行并接受音频路由。

> **当前获取方式（仅源码）：** ButtonPoint 目前尚无公开发布的 GitHub Release（0 Release），暂不提供预编译 Windows 安装包或 Android APK。请按下方步骤从源码运行 Windows 端或本地构建 Android 调试 APK。

| 设备或平台 | 当前范围 |
| --- | --- |
| 小米蓝牙语音遥控器 2 Pro（RC003） | Windows 按键映射、指针控制和语音输入的主要目标。实际表现取决于系统、固件与已配置的输入组件。 |
| 小米蓝牙语音遥控器 2（RC001）及兼容的 Chromecast 遥控器 | 按设备配置文件提供部分功能，具体固件和语音能力需分别验收。 |
| Android 8.0 及以上手机 | 蓝牙控制器原型，支持配对、控制申请、切换与停止（从源码构建调试 APK）。 |
| Linux | 实验性源码支持（见 [LINUX.md](apps/windows/rc003/LINUX.md)），硬件与桌面体验尚未验收。 |

## 上游来源与二次开发说明

ButtonPoint 是基于 [`HZDavy/MoteDeck`](https://github.com/HZDavy/MoteDeck) 的**独立维护派生项目**（以 MoteDeck 0.2.3 为基线，并选择性复核并入了 v0.2.3 至 v0.2.8 / 上游 `main` `2d45d5c` 的适用修复），其更上游源自 [`nijez/open-voice-bridge`](https://github.com/nijez/open-voice-bridge)。ButtonPoint **不是** MoteDeck 官方版本，拥有独立的配置目录、品牌资产、文档与问题反馈入口。官方 MoteDeck 安装包仍由 [上游 MoteDeck Releases](https://github.com/HZDavy/MoteDeck/releases) 发布。

- **开源许可与修改声明：** 延续上游的 `GPL-3.0-only`（[LICENSE.md](LICENSE.md)），完整保留原作者版权声明（[COPYRIGHT.md](COPYRIGHT.md)）；按 GPL-3.0 第 5(a) 条标注的修改声明与历史记录见 [apps/windows/rc003/ATTRIBUTION.md](apps/windows/rc003/ATTRIBUTION.md)。
- **ButtonPoint 的核心新增与改动：**
  - 独立品牌与坐椅子剪影图标体系（移除上游托盘角标/图标切换选项）。
  - 按应用区分的按键配置档、鼠标长按动作，以及可选的本地 Mousemaster 指针控制集成。
  - 微信输入法（WeType）语音适配、长语音接续缓存（`WeTypeMicProbe.exe`）与事件驱动的语音期间恢复播放保护。
  - 跨平台皮肤规范、CLI 构建/校验工具及 Windows/Android 端内皮肤预览与导入（`skin-spec/`）。
  - 路径隔离的 Vokie 可选插件（`ButtonPoint2Vokie`，位于 `plugins/MoteDeck2Vokie`）、Android 蓝牙控制器伴侣原型（`mobile-controller/android`）以及实验性 Linux 后端。
  - 已移除上游的应用自动更新与救援安装流程。
- **共存约束：** ButtonPoint 的配置根目录和单实例互斥锁与官方 MoteDeck 相互隔离，**但不能与官方 MoteDeck 同时运行遥控服务**——若检测到官方 MoteDeck 正在运行，ButtonPoint 会拒绝启动遥控服务。

## 外部组件、硬件附件与集成全景

| 组件 / 硬件附件 | 作用 | 来源与获取方式 |
| --- | --- | --- |
| 兼容蓝牙遥控器（RC003 / RC001 / Chromecast） | 物理按键与遥控器麦克风硬件 | 用户自备硬件；请先在 Windows 蓝牙设置中完成配对。 |
| Android 控制器（`mobile-controller/android`） | 将手机作为蓝牙控制器 | 仓库内置源码（暂无预编译 APK，按 [构建说明](docs/development/public-build.md) 本地构建调试 APK）。 |
| [Mousemaster](docs/guides/private-mouse-control.md) | 方向键控制鼠标指针移动 | **外部软件**，用户自行安装；ButtonPoint 仅拉起并配置本机已有的 `mousemaster.exe`（不随仓分发）。 |
| 微信输入法（WeType）与 `WeTypeMicProbe` | 桌面语音听写与长语音接续 | 微信输入法为**外部软件**，由用户自行安装；长语音接续逻辑与 C# 探测源码内置于仓库（[WeTypeAutoContinuation](plugins/WeTypeAutoContinuation/README.md)），Windows 源码运行时会自动在 `apps/windows/rc003/.build/wetype_probe/` 编译刷新 `WeTypeMicProbe.exe`。 |
| VB-CABLE（Basic 经典版） | 语音输入与微信输入法长语音接续的虚拟音频通路 | VB-Audio 提供的**外部捐赠软件**，用户自行安装（打包脚本亦支持显式、哈希校验的 `fetch-vb-cable.ps1` 并经 UAC 确认安装，绝不静默安装）。 |
| Frida Gadget | 管理员按键组件所需的原生组件 | 由 `apps/windows/rc003/build/fetch-frida-gadget.ps1` 拉取并做 SHA-256 校验（不提交入库）。 |
| Interception / WinUHid（可选） | 可选的驱动级按键注入后端 | **外部第三方驱动**；公开源码默认使用 `SendInput`，可选驱动均需用户显式点击并通过 UAC 确认。 |
| `ButtonPoint2Vokie`（[集成说明](plugins/MoteDeck2Vokie/PRIVATE-INTEGRATION.md)） | 与官方路径隔离的 Vokie 可选插件 | 仓库内置源码（`plugins/MoteDeck2Vokie`），需手动打包并安装到用户自备的 Vokie 环境中。 |
| 皮肤系统（[skin-spec/README.md](skin-spec/README.md)） | Windows / Android 双端明暗外观模板 | 仓库内置（`skin-spec/`），支持应用内预览与导入。 |

ButtonPoint 为非官方开源软件，与小米、米家、腾讯/微信输入法、VB-Audio、Mousemaster 及 Vokie 均无官方关联或背书。

## 前置条件与快速开始

**前置条件（Windows）：**
- **操作系统：** 64 位 Windows 10 1809 及以上版本（Linux 实验性源码说明见 [LINUX.md](apps/windows/rc003/LINUX.md)）。
- **系统蓝牙配对：** 请先在 **Windows 设置 → 蓝牙和其他设备** 中完成遥控器配对，再在 ButtonPoint 中选择设备。
- **管理员组件与 UAC：** 启用管理员按键组件或安装可选第三方驱动时会弹出一次 Windows UAC 确认；ButtonPoint 主进程自身不会提权。
- **语音路由（可选）：** 语音输入**推荐使用微信输入法（WeType）**；使用微信输入法虚拟麦克风路由或长语音接续时，需预先安装经典版 **VB-CABLE（Basic）**。

**快速开始（当前为源码运行）：**
1. **启动 Windows 端：** 按 [Windows 源码运行指南](docs/guides/run-from-source.md) 准备 Python 环境并启动 ButtonPoint 设置界面。
2. **配对与配置：** 参考 [首次使用指南](docs/guides/first-use.md) 选择已配对的遥控器，在「按键」配置动作、在「语音」配置音频路由。
3. **Android 控制器（可选）：** 按 [开发构建说明](docs/development/public-build.md) 本地构建调试 APK，再参考 [Android 蓝牙控制指南](docs/guides/android-bluetooth-control.md) 配对使用。
4. **安装、升级与排错：** 参见 [安装与常见问题](docs/guides/install-and-faq.md)。

[文档总索引](docs/README.md) · [安装与常见问题](docs/guides/install-and-faq.md) · [Windows 更新日志](apps/windows/rc003/CHANGELOG.md) · [源码版本](apps/windows/rc003/src/motedeck/VERSION) · [反馈问题](https://github.com/cherwinyu/ButtonPoint/issues) · [参与贡献](CONTRIBUTING.md) · [安全报告](SECURITY.md)

![ButtonPoint 按键映射页面](docs/screenshots/buttonpoint-buttons.png)
![ButtonPoint 语音设置页面](docs/screenshots/buttonpoint-voice.png)

*以上截图来自隔离的 Qt 测试环境，界面展示受控测试数据。*

## 兼容性、历史标识与已知限制

- **为升级兼容保留的 `ClickPilot` 历史标识：** ButtonPoint 早期曾使用 `ClickPilot` 作为内部名称。为避免升级时破坏已有配置、Android 配对关系与皮肤文件，以下三处技术标识保持兼容不变：
  - Windows 配置目录：`%LOCALAPPDATA%\ClickPilot`
  - Android 应用包名：`com.clickpilot.mobile`
  - 历史皮肤扩展名：`.clickpilotskin`
  详见 [安装与常见问题](docs/guides/install-and-faq.md)。
- **外部输入法落字时机：** ButtonPoint 能保护自身音频与输入交接，但微信输入法在停止音频后仍可能提交已接收的文字。真实编辑器、蓝牙设备与安装包验收进展记录在 [现场验收](docs/development/field-acceptance.md)。

## 开源许可与上游致谢

ButtonPoint 源代码采用 [GPL-3.0-only](LICENSE.md) 协议发布。第三方组件与视觉素材均遵循其各自许可与授权，详见 [COPYRIGHT.md](COPYRIGHT.md)、[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)、[THIRD_PARTY_LICENSES/README.md](THIRD_PARTY_LICENSES/README.md) 与 [ASSET_LICENSES.md](ASSET_LICENSES.md)。本项目使用的硬件与系统接口来源于公开资料及开源项目，可能随固件或系统更新而变化，请在遵守当地法律法规与相关软件许可的前提下使用。

感谢 ButtonPoint 所基于或参考的上游与第三方开源项目：

- [`HZDavy/MoteDeck`](https://github.com/HZDavy/MoteDeck) — 直接上游（GPL-3.0-only，0.2.3 基线及至 v0.2.8 的适用修复）。
- [`nijez/open-voice-bridge`](https://github.com/nijez/open-voice-bridge) 及历史仓库 [`ZSTDJan/windows-remote-mic-app`](https://github.com/ZSTDJan/windows-remote-mic-app) — 原始 GPL-3.0-only Windows RC003 实现，完整归属见 [ATTRIBUTION.md](apps/windows/rc003/ATTRIBUTION.md)。
- [`GetSayAll/remote-mic-app-windows`](https://github.com/GetSayAll/remote-mic-app-windows)（由 [Echo / HD838A](https://github.com/HD838A) 贡献）— RC001 支持、GATT `0x2A24` 型号识别与 WeType 热键时序参考。
- [Interception](https://github.com/oblitum/Interception)（LGPL-3.0 非商业）与 [WinUHid](https://github.com/cgutman/WinUHid)（MIT）— 可选第三方驱动级按键注入后端。
- [wetype-audio-guard](https://github.com/epanodos/wetype-audio-guard)（MIT，提交 `128b90ca7beb6bbee1ff9b7495f0afef9a6255c3`）— 「语音期间恢复播放」策略参考（本仓库以 GPL-3.0-only 独立实现了事件驱动的原生与 Python 逻辑）。
