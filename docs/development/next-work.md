# ClickPilot 下一阶段工作与交接

## 0.8.93 候选验收

先核对 [工作报告](qa-work-report.md)与 [Issue #1](https://github.com/cherwinyu/ButtonPoint/issues/1)中的候选提交、三端 CI 和构件哈希。使用同源 Windows 开发运行时与 Android Debug APK 进行设备验证。

1. 准备两台 Windows、两台 Android、RC003 和适用的 Chromecast 9451。验证双向审批、拒绝、取消、20 秒到期、3 秒失败、后台通知、断线重连和旧 EOF。核对原控制端在交接后拒绝旧代次输入，以及新控制端的唯一归属。
2. 在隔离桌面准备真实 WeType，记录可归因至原编辑器和本次录音的逐次外部完成事实。覆盖焦点切换、连续两次按下、取消、实时落字、Stop 与强杀恢复。记录冷启动、睡眠唤醒，以及 Chromecast 9451 的识别与实际语音。滚轮 #73 和未知注入源 #5 分别记录证据。
3. 在同一构建上验收反馈 ≤100 ms、Stop ≤500 ms、交接 P95 ≤500 ms。交接去除人工等待，采集至少 100 个样本。记录 P50、P95、最大值、丢事件、错目标和长时间稳定性。
4. 用生产签名环境和可回滚测试设备验收 Windows 安装器签名、AppId、单实例、旧版保数据升级、失败回滚及卸载策略。Android 核对 `com.clickpilot.mobile`、同签名覆盖升级、单调 versionCode 与档案保留。生产 Tag 和 Release 需单独授权。

## 历史交接

从 ButtonPoint 的 [main](https://github.com/cherwinyu/ButtonPoint/tree/main) 建立任务分支。注明起点 SHA、执行端和测试条件。确认归属后只重验失效的证据。用 [工作报告](qa-work-report.md) 接续本轮修复与验收。

## 工作顺序

| 优先级 | 工作 | 具体操作 | 完成条件 |
| --- | --- | --- | --- |
| P0 | 验证移除电脑时的待审批事务 | 在 [Android 控制模块](modules/mobile-controller.md)的 ControlCoordinatorTest 扩充用例，分别在 AWAITING、PROCEEDING、COMMITTING 移除目标，然后提交迟到的批准、commit 和旧代次输入。先记录行为，再决定是否修改状态迁移。 | 已移除目标应拒绝 commit 和输入，旧事务不应改变当前连接。如果发现失败，保留可重复的 Kotlin 用例并补背靠背重连验证。 |
| P0 | P04 外部 WeType 完成信号 | 从 [Windows 语音模块](modules/voice-hosts.md) 和 [WeType 续写插件](../../plugins/WeTypeAutoContinuation/README.md) 查验宿主边界。先为接受端、序号和代次记录最小事件，不采集实际语音文本。用受控宿主覆盖迟到、重复、错编辑器、已撤销和断线。再在获准的真实 WeType 环境进行短按、长按、切换目标和失焦验证。 | 每次只将可归因的本地确认匹配到目标会话，错目标插入为零。无法取得可靠外部完成信号时，保留等待或明确失败路径，实机结论独立记录。 |
| P1 | Android / Windows 跨机真机验收 | 按 [多设备 QA 映射](../../mobile-controller/docs/multi-device-control/qa-plan.md) 准备两台 Windows 主机、两台 Android 手机与一把 RC003。覆盖双方发起、审批、拒绝、过期、撤销、后台通知、睡眠唤醒重连、旧代次输入拒绝和移动焦点。另选 Chromecast 遥控器复查实际符号解析和语音退出。 | 每条记录构件 SHA、设备/系统版本、请求编号与事件序列。切换后只有新目标接受输入，旧目标输入次数为零。设备缺失的格子保持待验证。 |
| P1 | 实机性能和稳定性基线 | 在固定机型和同一构建下分别测按键、方向盘、语音启动与停止、多设备交接。记录样本数、P50/P95、最大值、丢事件和错误目标次数。对 Windows 记录空闲 CPU/工作集，对手机记录后台连接和重连的耗电观察。 | 同时保留原始匿名测量和重算命令。先拿到基线，再确定性能阈值。回归判断明确对比 SHA 和测试条件。 |
| P2 | 生产签名与安装、升级、回滚 | 按 [构建与发布](packaging-and-release.md) 选定同源候选，单独申请生产签名及测试环境。Windows 验证 AppId、首次安装、旧版升级、失败回滚和配置保留。Android 验证 production applicationId、versionCode、签名连续性和升级前后的档案。 | 保存签名校验、安装/卸载日志、升级及回滚实测、构件哈希。Tag 和 Release 进入独立批准流程。 |
| P2 | 维护分发回执 | 从 [开发构建说明](public-build.md) 走一次授权维护演练。用审核清单比对 Git 路径、当前 SHA 和文档/依赖差异。资产或二进制变化另核许可、来源和哈希。在匿名克隆执行分发和文档验证。 | 能从明确基线追溯每个修改项，故意留旧哈希或额外文件时构建应被门禁拒绝。 |

## 交接记录

后续每项工作在 GitHub 报告写明目标、代码入口、当前 SHA、验证范围、缺失设备或授权，以及下一条可执行命令。真实日志、签名文件、个资和设备标识留在受控环境，只发布经核对的测试摘要。

## 首批可执行验证

1. Android 事务。进入 `mobile-controller/android`，执行 `gradlew.bat :app:testDebugUnitTest --tests com.clickpilot.mobile.control.ControlCoordinatorTest`。先用可控连接和代次复现目标移除。容量上限和能力字段只在观察到兼容性或诊断问题时继续修改。
2. P04 受控回执。使用 [WeType 续写插件](../../plugins/WeTypeAutoContinuation/README.md)的节点回执测试和 [Windows WeType 回归目录](../../apps/windows/rc003/tests/wetype_continuation/)。先验证编辑目标、代次和按键释放的关联，再申请真实宿主和测试帐号验证。Android 真机排期可以并行。
3. 复现 Windows 退出错误时，保存测试名、阶段和后台线程的退出确认。从 [本轮报告](qa-work-report.md)定位修复后的测试夹具，先复跑有关测试类。CI 结论归到实际提交和运行次数。
