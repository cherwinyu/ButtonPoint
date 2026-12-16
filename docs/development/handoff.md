# ButtonPoint 接手说明

## 从哪里接

- 产品仓是 [cherwinyu/ButtonPoint](https://github.com/cherwinyu/ButtonPoint)。先读取仓根 `AGENTS.md`，确认 `git status --short --branch`、`git worktree list`、当前 HEAD 和远端 main。将本地现有修改留在原工作树。
- 现场工具与安装器准备从 [`190df3a`](https://github.com/cherwinyu/ButtonPoint/commit/190df3adbdd1ba80018cfc439ae0241083fe3ea9) 接续，tree `78421c3165eb088f84b59e7417c6bacae7429b25`。从 [Issue #1](https://github.com/cherwinyu/ButtonPoint/issues/1) 核对最新现场分支、QA 与构件记录。原始 0.8.95 候选和后续 0.8.96 软件修复均包含在此基线。按实际构件回执 SHA 与 tree 选择安装包。
- [现场采样与安装准备](field-acceptance.md) 列出本轮工具和现场条件。[QA 工作报告](qa-work-report.md) 保留历史失败与各次候选的证据归属。主干更新时先核包含关系，再决定是否切换现场输入。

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
