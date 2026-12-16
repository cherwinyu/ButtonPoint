# ClickPilot 0.8.100 审计修复与 QA 回执

受测源码提交 `ce5368da371cfede0083e5c4044fc05176ae0065`，tree
`9744986cfecf23e7605b61bd12793ab087b77457`。独立 QA 在提交前复核了相同的三个文件，基线为
`1f4aaf56e7895d6b76a71f8a42ea2ed5d7822bad`，`git diff --no-ext-diff --binary HEAD` 的 SHA-256 为
`c65e64ca921025f77c4818c690cae15eaafe806cf0512ce2bb5926e3eed8e491`，开始和结束一致。

[Android 交接测试](../../mobile-controller/android/app/src/test/java/com/clickpilot/mobile/control/HandoffPairTest.kt)
按请求 ID 等待对应状态，按命令等待新响应，并在推进虚拟时钟前等待两条连接的真实 `pong`。
本机加速推进时曾观察到服务端请求已过期，手机因连接租约先关闭而未收到回执。历史
[Android CI 首轮](https://github.com/cherwinyu/ButtonPoint/actions/runs/49490845314/attempts/1) 仅记录通用超时，原因未确认。

## 独立软件 QA

T3 记录的执行器为 CodeBuddy Code，请求模型 `hy4std`，思考强度 `high`。执行器独立复跑了以下检查。

| 检查 | 实际命令与结果 |
| --- | --- |
| Windows 源码 | 在 `apps/windows/rc003` 执行 `python -u -W error::ResourceWarning -m unittest discover -s tests -t . -p 'test_*.py' -v`。首轮 5,301 项、59 跳过、1 错误，退出 `1`，错误为缺少 Frida Gadget 测试工件。按仓内固定 SHA-256 验证工件后复跑，5,301 项、59 跳过、零失败，退出 `0`，无资源泄漏标记。 |
| Android 软件 | 在 `mobile-controller/android` 执行 `gradlew.bat --offline --no-daemon :app:testDebugUnitTest :app:lintDebug :app:compileDebugKotlin`。226 项、5 跳过、零失败，交接类 10 项全过，退出 `0`。Lint 有 5 条警告和 1 条信息。 |
| 分发与文档 | 分发清单 1,085 文件、相对链接 71 份 Markdown、第三方声明和公开边界均通过。 |
| 发布就绪 | `check-release-readiness.py --enforce` 退出 `1`，素材许可仍待批准。源码候选模式通过。 |

原始日志留在 NB4 的独立验收输出目录。该轮独立 QA 未运行 Linux。

## 公开仓 CI

以下结果来自公开任务分支。触发信息按 GitHub Actions API 记录，实际 checkout 取自各作业的
`git log -1 --format=%H` 输出。

| 工作流运行 | Event | Attempt | API head SHA | 实际 checkout | 结果 |
| --- | --- | --- | --- | --- | --- |
| [Windows](https://github.com/cherwinyu/ButtonPoint/actions/runs/49518060290/attempts/1) | `push` | 1 | `426834fe40b38437281fd6c8ce4166655aee898a` | `426834fe40b38437281fd6c8ce4166655aee898a` | 通过，5,301 项、59 跳过 |
| [Linux](https://github.com/cherwinyu/ButtonPoint/actions/runs/49518060267/attempts/1) | `push` | 1 | `426834fe40b38437281fd6c8ce4166655aee898a` | `426834fe40b38437281fd6c8ce4166655aee898a` | 通过，helper 检查和 Linux 源码检查通过 |
| [Android](https://github.com/cherwinyu/ButtonPoint/actions/runs/49518060307/attempts/1) | `push` | 1 | `426834fe40b38437281fd6c8ce4166655aee898a` | `426834fe40b38437281fd6c8ce4166655aee898a` | 通过，单元测试、lint、Kotlin 编译通过 |

0.8.100 的 Windows 安装实机、签名、构件、Linux 实机和硬件未验。
此前的 Windows Sandbox 覆盖和回滚证据归属 [0.8.99](windows-upgrade-nb4-receipt.md)。
