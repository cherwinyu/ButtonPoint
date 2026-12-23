<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/brand/buttonpoint-logo-dark.png">
    <img src="docs/brand/buttonpoint-logo.png" alt="ButtonPoint 坐椅子剪影标志" width="128">
  </picture>
</p>

# ButtonPoint

[English](README.md) | 简体中文

用兼容的蓝牙遥控器或 Android 手机控制 Windows 电脑。你可以为遥控器配置按键动作、控制指针，也可以把遥控器语音接入支持的桌面输入流程。

| 设备或平台 | 当前范围 |
| --- | --- |
| 小米 RC003 | Windows 按键映射、指针和语音的主要目标。实际表现取决于系统、固件和已配置的输入组件。 |
| 小米 RC001、兼容的 Chromecast 遥控器 | 按设备配置文件提供部分功能，具体固件和语音能力需分别验收。 |
| Android 8.0 及以上手机 | 蓝牙控制器原型，包含配对、控制申请、切换和停止。预编译 APK 暂未发布。 |
| Linux | 实验性源码支持。 |

## 快速开始

1. 目前提供源码。按 [Windows 源码运行指南](docs/guides/run-from-source.md) 准备环境并启动 ButtonPoint。
2. 根据 [首次使用指南](docs/guides/first-use.md) 配对兼容遥控器，在「设备」选择它，再到「按键」配置动作。
3. 使用 Android 手机时，先按 [构建说明](docs/development/public-build.md) 构建调试 APK，再参考 [蓝牙控制指南](docs/guides/android-bluetooth-control.md)。部署、校验和恢复见 [安装与常见问题](docs/guides/install-and-faq.md)。

![ButtonPoint 按键映射页面](docs/screenshots/buttonpoint-buttons.png)

![ButtonPoint 语音设置页面](docs/screenshots/buttonpoint-voice.png)

截图来自隔离的 Qt 测试环境，界面使用测试数据。

## 已知限制

微信输入法可能在停止音频后提交已接收的文字。ButtonPoint 能保护自身音频和输入的交接，微信输入法的逐次落字仍需真实目标验收。参见 [现场验收](docs/development/field-acceptance.md)。

ButtonPoint 源自 MoteDeck，由 ButtonPoint 项目独立维护。两个项目有各自的软件、配置和支持入口。MoteDeck 的安装包可从 [上游 Release](https://github.com/HZDavy/MoteDeck/releases) 获取。ButtonPoint 采用 [GPL-3.0-only](LICENSE.md)，保留 [上游与第三方致谢](apps/windows/rc003/ATTRIBUTION.md)，与小米无官方关联。

[版本记录](apps/windows/rc003/CHANGELOG.md) · [文档](docs/README.md) · [反馈问题](https://github.com/cherwinyu/ButtonPoint/issues) · [安全报告](SECURITY.md)
