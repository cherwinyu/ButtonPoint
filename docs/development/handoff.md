# ClickPilot 接手说明

## 从哪里接

- 产品仓是 [cherwinyu/ButtonPoint](https://github.com/cherwinyu/ButtonPoint)。先读取仓根 `AGENTS.md`，确认 `git status --short --branch`、`git worktree list`、当前 HEAD 和远端 main。将本地现有修改留在原工作树。
- 0.8.93 软件候选基线为 [`1711ade`](https://github.com/cherwinyu/ButtonPoint/commit/1711aded2564541387fdb8db5411ba68db59b64b)，tree `22b73f41298a6b2161443bafb53aa4052778b9a7`。本轮审计、修复、提交与 CI 的后续记录以 [QA 工作报告](qa-work-report.md)、[PR #2](https://github.com/cherwinyu/ButtonPoint/pull/2) 和 [Issue #1](https://github.com/cherwinyu/ButtonPoint/issues/1) 为准。构件和测试各按记录中的实际输入 SHA 回用。
- 该基线已恢复原语音 WIP、验证 Android 删除与迟到撤销 ACK、配置隔离和中文编码、右 Ctrl 与焦点、9451 设备发现与 GATT 安全拒绝，以及 WeType 的受控确认边界。已发布源码历史和基线构件均可沿 GitHub 报告追溯。现场状态以当前源码及运行记录为准。
- 0.8.94 的审计修复覆盖录音准备中 EOF 后的控制归属清理。先用 [控制服务回归](../../apps/windows/rc003/tests/test_control_service.py)确认未启动录音释放旧归属、替换连接可提交、已启动录音继续等待真实外部确认。0.8.93 的构件回执继续归其原提交，进行现场验收前按 [构建指南](public-build.md)选定实际主干 SHA 的开发构件。

## 接手第一天

1. 按 [下一阶段计划](next-work.md)给每项指定实际测试端、输入候选、开始条件和采集方式。优先开两个并行工作项，分别验证真实 WeType 的可用观察来源和组织双 Windows／双 Android 的现场矩阵。缺少设备的一项保留具体阻塞，继续有条件的工作。
2. 在独立 Windows 开发目录验证 Python 3.12、`PYTHONPATH=src`、隔离的 `LOCALAPPDATA`、`RC003_DISABLE_LIVE_INPUT=1` 和 Qt offscreen。按变更面选择测试，外部确认从 `tests.test_control_service` 与 `tests.wetype_continuation` 开始，Android 从 `HandoffPairTest` 和 `ControlCoordinatorTest` 开始。运行方法、完整构建和签名边界见 [构建与测试](public-build.md)。
3. 每项记录候选 SHA、tree、构件哈希、签名类型、日期、设备与系统版本、受控场景、命令/步骤、退出码和日志路径。设备记录另填预期目标、实际目标、请求/代次、断线或取消序列及采样结果。公开证据仅写脱敏摘要。
4. 修复时在独立任务分支保留失败复现与回归。按实际合入基线执行 [版本规则](../../CONTRIBUTING.md#versioning)、增量分发回执、相对链接和相关 CI。产品输入或测试范围失效后重验相应项，旧候选的测试或构件继续归它原来的 SHA。

## 需要保留的边界

| 能力 | 已有依据 | 接手待验证 |
| --- | --- | --- |
| 语音连续交付和退出 | 已有受控双调度、右 Ctrl 原归属、焦点与资源清理回归 | 实体按键、真实录音、休眠与强杀恢复 |
| 手机控制交接 | 真实编解码与受控连接验证已删除 B、精确晚 ACK 和后继代次 | 双手机双主机、真实通知与现场错误目标计数 |
| WeType 外部完成 | 控制服务有可信编辑器确认接口，单测覆盖本地先/外部先和错目标 | 真实编辑器观察器及可归因的逐次提交信号 |
| Chromecast 9451 | 软件发现通过，未知 GATT 布局拒绝 | 实体固件、实际语音和主备运行行为 |
| 正式安装 | 同源开发构件可做设备预验 | 生产签名、真实安装器、保数据升级、回滚和卸载 |

真实设备配置、 production signing、安装升级操作与正式发布分别按当前用户授权执行。开发签名和自动化结果只覆盖其所在阶段。
