# Install, upgrade and troubleshoot / 安装、升级和常见问题

## Current availability / 当前获取方式

ButtonPoint currently ships source and build instructions. Follow [run from source](run-from-source.md) on Windows or [development builds](../development/public-build.md) for a local Android debug APK. Public downloads, when published, will appear under [ButtonPoint Releases](https://github.com/cherwinyu/ButtonPoint/releases).

当前可以按 [Windows 源码运行指南](run-from-source.md) 启动，或按 [开发构建说明](../development/public-build.md) 自行构建 Android 调试 APK。公开构件发布后从 ButtonPoint Releases 获取。

## Windows installer checklist / Windows 安装器检查

1. Match the installer version and signing status to the accompanying notes. If a checksum list is supplied, compare the file's SHA-256 before running it.
2. For an upgrade, verify that the notes list your installed version and upgrade path. Exit ButtonPoint and back up settings first. Keep the prior installer until the new version opens and shows the expected settings.
3. If installation stops midway and the package supports recovery, run the same installer with `/RECOVER` and rerun it normally after recovery succeeds. See [field acceptance](../development/field-acceptance.md). Use Windows Installed Apps to uninstall a registered ButtonPoint installation. The private runtime directory contains settings and has a separate lifecycle.

旧版用户先核对发行说明中的支持版本，退出程序并备份设置，保留原安装器直到新版核验完成。若对应安装包支持恢复，安装中断后用同一安装包加 `/RECOVER` 恢复，成功后正常重跑安装。卸载通过 Windows「已安装的应用」进行，运行配置另行管理。Windows PowerShell 可用以下命令核对文件哈希。

```powershell
Get-FileHash -LiteralPath '<downloaded-installer.exe>' -Algorithm SHA256
```

## FAQ / 常见问题

| Symptom / 现象 | Next step / 操作 |
| --- | --- |
| Remote is missing / 遥控器未显示 | Check Windows pairing and the model in [first use](first-use.md). 先检查系统配对和型号。 |
| Voice route unavailable (`voice_route_unavailable`) or text is delayed / 语音路由不可用或文字延迟 | Check the [audio endpoint and WeType active-IME prerequisite](first-use.md#wetype-capture-route-unavailable-voice_route_unavailable--wetype_ime_inactive). Focus the intended field and switch the active Windows IME to WeType (so `wetype_update.exe` is running) before speaking. After Stop or cancellation, check the original field for late text before retrying or switching control. 核对音频端点，先点入目标输入框并将当前 Windows 输入法切换为微信输入法（使 `wetype_update.exe` 启动）后再开始语音。停止或取消后仍可能落字，先检查原输入框，再决定是否重试或交接控制权。 |
| Android pairing works but control stops / 手机已配对但无法控制 | Check the authorization and current owner in the [Android guide](android-bluetooth-control.md). 核对控制授权和当前控制端。 |
| Official MoteDeck is installed / 已装官方 MoteDeck | See [runtime isolation](private-mouse-control.md) for configuration and service boundaries. 按运行隔离说明核对配置与服务。 |
| Why do paths/IDs still show `ClickPilot`? / 为何仍看到 `ClickPilot` 标识？ | Retained for upgrade compatibility: Windows settings live under `%LOCALAPPDATA%\ClickPilot`, Android uses package ID `com.clickpilot.mobile`, and legacy skins use `.clickpilotskin`. 为保留旧版升级兼容而延续：Windows 配置在 `%LOCALAPPDATA%\ClickPilot`，Android 包名为 `com.clickpilot.mobile`，旧皮肤扩展名为 `.clickpilotskin`。 |

For ordinary problems, include the product version, OS, device model and a short description in [Issues](https://github.com/cherwinyu/ButtonPoint/issues). Redact identifiers and account details. 安全问题走 [安全报告入口](../../SECURITY.md)。
