# ButtonPoint macOS 安装与权限引导 / macOS Setup & Permissions Guide

> 适用阶段：Phase 1–2（云端 ad-hoc 验证包）与 Phase 3（Developer ID 公证正式 `.dmg`）。  
> 完整设计规格见 [apple-clients-ux-spec.md](../development/apple-clients-ux-spec.md)。

## 1. 安装 / Installation

- **Phase 3 公证正式包**：打开 `ButtonPoint-<version>-macos.dmg`，将 `ButtonPoint.app` 拖入「应用程序（Applications）」文件夹后启动。
- **Phase 1–2 验证包（无 Developer ID 公证）**：首次打开如遇 Gatekeeper 提示，请在「系统设置 → 隐私与安全性」底部点击「仍要打开（Open Anyway）」。

## 2. 渐进式权限授权 / Progressive Permissions

ButtonPoint 启动后会常驻右上角菜单栏，并在主窗口顶部展示「权限状态检查卡」，不会在冷启动连续弹出多个系统框：

1. **输入控制权限（必选，用于键鼠移动与按键注入）**
   - **macOS 27.3 及以上**：苹果已将原辅助功能拆分为「输入监控（只读监听）」与「系统与 App 保护覆盖（System & App Protection Override）」。点击应用内「去授权」后，先阅读 1 页用途说明，再点「打开系统设置」直达 `隐私与安全性 → 系统与 App 保护覆盖`，按系统提示确认添加 `ButtonPoint.app` 后返回，应用会自动轮询翻绿。
   - **macOS 27.2 及以下**：在 `隐私与安全性 → 辅助功能` 中勾选 `ButtonPoint`。
2. **蓝牙权限（按需，仅连接物理 RC003 / RC001 遥控器时需要）**
   - 点击「绑定遥控器」时再触发授权；若仅使用 iPhone/Android 局域网操控，可不开启。
3. **虚拟音频路由 BlackHole 2ch（按需，仅语音听写时需要）**
   - 未安装 BlackHole 不影响键鼠与快捷键映射；需要 16kHz 语音推流时，安装 BlackHole 2ch 并在 Voice 页选择对应虚拟输入设备，配合微信输入法或系统听写使用。

## 3. 安全与急停 / Safety & Emergency Stop

- 手机接收端默认关闭；如遇上次异常退出（`dirty_shutdown`），重启后顶部会提示并保持接收关闭，需人工确认后重新开启。
- 随时可按菜单栏 **立即急停（`⌘⇧.`）** 中止全部按键、拖拽与语音会话，并立即作废已有 `resume_token`。
