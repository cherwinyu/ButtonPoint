# ButtonPoint Phase 3 真机自查与用户排障对照清单 / Device Verification & Troubleshooting Guide

> 适用阶段：Phase 3 最小真机物理抽检与用户排障；前置云端规格与验收清单见 [apple-clients-ux-spec.md](../development/apple-clients-ux-spec.md)、[ios-swiftui-implementation-spec.md](../development/ios-swiftui-implementation-spec.md) 与 [ios-phase2-simulator-checklist.md](../development/ios-phase2-simulator-checklist.md)。

## 1. macOS 真机自查与排障

| 检查项 | 现象 / 故障表现 | 根因与自查步骤 | 恢复动作 |
| --- | --- | --- | --- |
| **1.1 输入监控 & 27.3 系统与 App 保护覆盖** | 菜单栏状态灯为黄/红，或遥控器/手机发指令光标不动 | macOS 27.3 将控制权限拆为「输入监控」与「系统与 App 保护覆盖（`Privacy_Accessibility`）」；或升级/重新签名后 TCC 绑定旧签名身份 | 在「隐私与安全性 → 系统与 App 保护覆盖」移除旧条目后重新点 `+` 添加 `ButtonPoint.app` 并重启；如仅监听不注入，确认两项均已开启 |
| **1.2 物理 RC003 / RC001 蓝牙连接** | 休眠唤醒后失联或按键无响应 | 系统蓝牙未授 App 权限、遥控器电量过低或被其他主机抢连 | 检查「隐私与安全性 → 蓝牙」已勾选 ButtonPoint；在 Device 页核对绑定的哈希设备 ID，必要时重新触发显式绑定（不静默替换） |
| **1.3 BlackHole 2ch 虚拟音频与外部输入法** | 语音按住说话无文字、报 `voice_route_unavailable` 或 `voice_focus_changed` | 未安装 BlackHole 2ch、输入法未选中虚拟麦，或录到一半切窗导致 `AXUIElement` 焦点变化 | 安装 BlackHole 2ch 并在 Voice 页确认探测就绪；确认微信输入法/系统听写指向 BlackHole；切窗触发自动取消属安全预期，重新点击目标输入框即可 |
| **1.4 脏退出与急停恢复** | 重启后手机连不上，顶部出现高对比横幅 | 上次异常退出留下 `dirty_shutdown` 标记，或触发过 `⌘⇧.` 急停导致 `resume_token` 失效 | 确认本机安全后手动重新开启手机接收端，在手机端点击「连接」重新握手 |

## 2. iOS 真机自查与排障

| 检查项 | 现象 / 故障表现 | 根因与自查步骤 | 恢复动作 |
| --- | --- | --- | --- |
| **2.1 本地网络权限（Local Network）** | Devices 页提示拒权或扫描 5 秒无结果 | 首次弹窗点了「不允许」，或所在 Wi-Fi 禁用 Bonjour/mDNS 广播 | ① 点「打开设置」开启 ButtonPoint「本地网络」；② 跨网段/禁 mDNS 时直接走 **扫码直连** 或 **手动输入 `IP:端口` + 6 位码 + 核对 `tls-sha256:` 指纹** |
| **2.2 60 秒邀请配对失败** | 提示 `denied` 或证书指纹不匹配 | 60 秒邀请窗已超时、6 位配对码输错、或扫描了旧二维码 | 在电脑端重新点击「邀请新手机（60 秒）」生成新码与二维码，两端核对 8 组短指纹一致后点「允许」 |
| **2.3 锁屏 / 切后台恢复** | 切回微信再切回 ButtonPoint 后自动断开 | 按 v1 安全契约，切后台/锁屏会立即中止重连与麦克风采集，绝不静默重放历史动作 | 属正常安全保护；回到前台查看顶栏状态条提示，点「连接」即可恢复 |
| **2.4 急停与触控板防误触** | 急停后无法自动重连；或滑触控板边缘触发系统返回 | 急停会主动清空 `resume_token`；边缘手势由系统二次滑动保护 | 急停后需手动重新连接；在 Touchpad 页避开左右 `20pt` 边缘保护区操作 |
