# ButtonPoint iOS 局域网操控指南 / iOS LAN Controller Guide

> 通信契约：基于 `mobile-controller/docs/protocol.md`（v1 4 字节定长 JSON + `streaming_v2`），采用 **LAN TLS/TCP + Bonjour（`Network.framework`）**，兼容 Windows 与 macOS 桌面端。  
> 完整交互规格见 [apple-clients-ux-spec.md](../development/apple-clients-ux-spec.md)。

## 1. 首次发现与 60 秒邀请配对 / Discovery & 60s Pairing

1. 在电脑端 ButtonPoint 开启手机接收，点击「邀请新手机（60 秒）」，界面将显示 **6 位一次性配对码**、**TLS 证书短指纹** 与 **配对二维码**。
2. 在 iPhone 打开 ButtonPoint → **Devices** 页，点击「开始扫描」并允许系统的 **本地网络（Local Network）** 权限。
3. 在自动发现列表点击目标电脑，输入 6 位配对码（或直接扫码），核对两端显示的证书短指纹一致后，在电脑端点击「允许」完成双向 Pinning 绑定。

## 2. 局域网权限被拒或跨网段降级 / Local Network Denied Fallback

若系统拒绝本地网络权限或所在 Wi-Fi 禁用 Bonjour/mDNS 广播，Devices 页会直接提供三条路径：

1. **前往系统设置恢复权限**：点击「打开设置」→ 开启 ButtonPoint 的「本地网络」开关后返回。
2. **扫码直连**：扫描电脑端 60 秒邀请卡片上的二维码，自动填入地址、端口、一次性配对码与证书指纹。
3. **手动输入地址**：填写电脑的 `IP / 主机名`、`端口` 与 `6 位配对码`，并核对证书短指纹完成连接。

## 3. 4 页操控、皮肤与安全规则 / Pages, Skins & Safety

- **4 页结构**：`D-pad`（方向环/摇杆/按住说话）、`Touchpad`（单指移动/双指滚轮，已预留底部 Home Indicator 与左右边缘手势防误触区）、`Keys`（31 个允许动作）、`Devices`（多机切换、映射同步与外观皮肤）。
- **皮肤兼容**：支持导入既有 `.clickpilotskin` 皮肤包（内置默认与 EVA 08 双主题），导入前可切换浅色/深色预览并查看 fallback 计数。
- **安全边界**：顶栏右侧 **Stop 急停** 随时可一键中断操控；App 切出后台或锁屏时会自动停止重连与语音采集，绝不静默重放历史动作；语音需等待电脑返回 `voice_ready` 后才开启麦克风，单段上限 60 秒。
