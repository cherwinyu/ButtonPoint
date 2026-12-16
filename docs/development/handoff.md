# ClickPilot 接手说明

## 从哪里接

- 产品仓是 [cherwinyu/ButtonPoint](https://github.com/cherwinyu/ButtonPoint)。先读取仓根 `AGENTS.md`，确认 `git status --short --branch`、`git worktree list`、当前 HEAD 和远端 main。将本地现有修改留在原工作树。
- 本次交接的公开主干基线为 `68d5504823c07414e770740fe7c126ed7c3ec560`，tree `8d0542e42d99d860bc79a33602ebdcf7e2a3c136`，版本 `0.8.99-rc1`。它包含 PR #3 的软件回归和 PR #4 的安装器校验与卸载恢复。后续维护从公开仓 `main` 建立任务分支。 [主干提交](https://github.com/cherwinyu/ButtonPoint/commit/68d5504823c07414e770740fe7c126ed7c3ec560) · [QA 工作报告](qa-work-report.md)
- 断网 Sandbox 验收的安装器来自 `f6cde00` 的冻结构件。用构件回执里的完整 SHA、tree 和安装器摘要选择测试包。历史现场资料和过程记录继续供查阅。 [现场采样与安装准备](field-acceptance.md) · [Issue #1](https://github.com/cherwinyu/ButtonPoint/issues/1)

## 接手第一天

1. 核对 `0.8.100` 任务分支与当前 `main` 的差异。试合并已定位到安装脚本、`VERSION` 和分发清单。先整合程序目录、卸载保护和持久事务，再按真实基线定版并冻结统一候选。此前对重建旧包的正向覆盖证据归 `0.8.99`。 [后续任务分支](https://github.com/cherwinyu/ButtonPoint/tree/task/buttonpoint-audit-followup-nb4)
2. 按变更范围选择自动化测试。Windows 源码验证使用 Python 3.12、`PYTHONPATH=src`、独立的 `LOCALAPPDATA`、`RC003_DISABLE_LIVE_INPUT=1` 和 Qt offscreen。Android 交接从 `HandoffPairTest` 与 `ControlCoordinatorTest` 开始。现场优先安排安装矩阵和双 Windows／双 Android，WeType 专项暂缓。 [构建与测试](public-build.md) · [下一阶段计划](next-work.md)
3. 每项记录候选 SHA、tree、构件哈希、签名类型、日期、设备与系统版本、受控场景、命令/步骤、退出码和日志路径。设备记录另填预期目标、实际目标、请求/代次、断线或取消序列及采样结果。公开证据仅写脱敏摘要。
4. 修复时在独立任务分支保留失败复现与回归。按实际合入基线执行 [版本规则](../../CONTRIBUTING.md#versioning)、增量分发回执、相对链接和相关 CI。产品输入或测试范围失效后重验相应项，旧候选的测试或构件继续归它原来的 SHA。

## 需要保留的边界

| 能力 | 已有依据 | 接手待验证 |
| --- | --- | --- |
| 语音连续交付和退出 | 已有受控双调度、右 Ctrl 原归属、焦点与资源清理回归 | 实体按键、真实录音、休眠与强杀恢复 |
| 手机控制交接 | 真实编解码与受控连接验证已删除 B、精确晚 ACK 和后继代次 | 双手机双主机、真实通知与现场错误目标计数 |
| Chromecast 9451 | 软件发现通过，未知 GATT 布局拒绝 | 实体固件、实际语音和主备运行行为 |
| Windows 安装 | `0.8.99-rc1` 已验证首装、覆盖保护与缺文件后的卸载恢复 | 统一候选的真实覆盖、失败回滚与卸载。原旧安装器到手后分别核验来源和字节 |
| 正式发布 | 公开源码、构建入口和三端 CI 已具备 | 素材许可审批、生产签名授权，以及签名构件对应的安装和设备验收 |

真实设备配置、 production signing、安装升级操作与正式发布分别按当前用户授权执行。开发签名和自动化结果只覆盖其所在阶段。
