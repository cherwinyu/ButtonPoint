# ButtonPoint 下一阶段工作计划

从[接手说明](handoff.md)记录的公开候选或已核实包含它的后继建立隔离工作树。先核对源码、CI 和构件回执，再用[现场采样与安装准备](field-acceptance.md)组织真实目标。Windows 和 Android 真机可同时准备，生产签名与升级验收依赖相应测试机和签名条件。

## 0.8.114 开发候选

1. [手机控制 #8](https://github.com/cherwinyu/ButtonPoint/issues/8) 优先验收邀请、批准后重连、取消、撤销和重复断开。使用[单手机蓝牙控制表](field-acceptance.md#单手机蓝牙控制)，记录接收端结果和手机提示。旧版手机计时只作历史对照。
2. [安装与恢复 #9](https://github.com/cherwinyu/ButtonPoint/issues/9) 仍缺 0.8.105 原始构建回执的独立佐证。保留首装限制，取得佐证后按[旧版准入流程](nb4-release-runbook.md#review-each-predecessor-before-an-upgrade-build)单独复核。
3. 第二台电脑、第二部手机及各型号遥控器到位后，按下文补真实换控和设备验收。两种交接方向各取至少 100 个有效样本，分别计算 P95。

## 2026-12-25 PC 开发进度

本轮以 [PR #19 的 6b6c64f](https://github.com/cherwinyu/ButtonPoint/commit/6b6c64f8e951b6317914102b074e63c18c3ce612) 为基线。下列结果来自 Windows 源码、临时目录和模拟设备。签名验收、真实设备与发布仍待安排。

| 优先级 | 本次进展 | 下一项验收 |
| --- | --- | --- |
| P0 · [#9](https://github.com/cherwinyu/ButtonPoint/issues/9) 升级 | 旧 ButtonPoint 准入、登记、版本化入口、自启和中断恢复已接通。合成升级与拒绝测试通过。 | 找回可信的 0.8.105 事务输入和卸载器摘要。按[构建手册](nb4-release-runbook.md)核对后再验普通用户实装，证据不足时保持仅首装。 |
| P0 · 异常退出 | 终态标记保留到下次启动，区分源码和冻结进程，补充父进程与写盘失败、恢复记录。 | 受控强杀只验证诊断。按[退出排查](../guides/private-mouse-control.md#unexpected-desktop-exits)对照空闲、正常语音、未确认保存、重按、隐藏、睡眠恢复。缺少终态不能归因。 |
| 历史 · [#7](https://github.com/cherwinyu/ButtonPoint/issues/7) 语音 | 异步批量准备成功后才发 ready，未开始采集即可安全清理的失败允许重试。 | 保留逐录音确认要求。微信输入法输入框跳动、语音延迟和迟到落字不再跟进。 |
| P0 · [#8](https://github.com/cherwinyu/ButtonPoint/issues/8) 控制 | 模拟主机发起、手机切换、撤销、迟到和断线。Android 编译、单测和 Lint 已执行。 | 接入设备后先验 RC003 及手机，再验双机交接和双向性能。计时只认真实现场样本。 |

### 上游适配与撤回范围

- [42fa002](https://github.com/HZDavy/MoteDeck/commit/42fa002) 和 [deb518f](https://github.com/HZDavy/MoteDeck/commit/deb518f) 分别对应 RC001 已选设备唤醒重连和迟到抬键清理。保留 RC003 原通道，重复唤醒合并，旧按键释放前不可开始新会话。回归入口为 `test_app_wiring`、`test_connection_supervisor`。若唤醒误触发，单独撤回输入唤醒路径。若清理异常，成组回退释放回调与监督器重试逻辑。
- [0e78b0f](https://github.com/HZDavy/MoteDeck/commit/0e78b0f) 对应 `window_chrome_windows` 按 HWND 查询 DPI，失败沿用 Qt。回归入口为 `test_window_chrome_windows`。保留标题栏和皮肤，实屏回归时可单独撤回尺寸计算改动。
- Chromecast 只补充物理流号、软件启动和旧会话隔离回归。9451 未知报告布局继续拒绝。保留 ButtonPoint 的插件身份、驱动策略和独立数据目录。任何回退均需复测对应模块，候选重新核对版本与清单。

## P0 跨设备控制与音频回归

- 准备 Windows A/B、Android 1/2、RC003、适用的 Chromecast 9451、两套可观察的编辑目标。登记系统、设备型号与固件、候选提交、Windows 目录指纹、APK 哈希及签名类型。
- 从 [跨设备 QA 矩阵](../../mobile-controller/docs/multi-device-control/qa-plan.md)执行手机发起与主机发起的审批、拒绝、取消、20 秒到期和 3 秒事务失败。覆盖后台通知、通知撤回、系统权限、断线重连、睡眠唤醒、旧 EOF、旧输入的在途和已出队情况。
- 用三个连续控制目标复核删除目标场景。可用 A 保留旧控制，B 在等待、处理中或提交中被移除，旧 A 有效撤销后只退役其原连接与代次，已删除 B 无 ready 或输入，C 和替换连接只能由自己的已生效归属控制。软件复现入口为 `HandoffPairTest`、`ControlCoordinatorTest`。
- RC003 覆盖右 Ctrl 物理干预、短失焦、50 ms 准备、300 ms 尾音、连续录音、取消和 Stop。Chromecast 9451 覆盖冷启动、配对、按键识别、休眠后的恢复与未知 GATT 布局的安全退出。9451 的语音报告布局只接受有固件、设备和受控捕获证据的映射。
- 每个场景写明起始和结束归属、请求与代次、焦点、旧端拒绝和新端接受结果。失败保留最小受控复现与参与构件。禁止发布设备地址、文本或真实录音。

## P1 性能、长稳和两个现场问题

| 工作 | 采样和定位 | 验收条件 |
| --- | --- | --- |
| 输入反馈与 Stop | 固定设备、构件和电源模式。反馈从输入边沿到可见反馈或回执。Stop 从发起停止到停止回执，并记录最后一次发出的 PCM/输入。分开登记人工前等待、宿主结束和发送端停止。 | 反馈 ≤100 ms，Stop ≤500 ms。记录样本数、P50、P95、最大值、丢事件和错目标。 |
| 交接与长稳 | 交接计时从进入自动事务到新端能输入，去掉审批人工等待。两种发起方向各自记录。长稳先公开设定时长、设备、负载和告警条件，周期性记录控制归属、CPU、工作集、重连及手机后台耗电。 | 交接 P95 ≤500 ms，至少 100 个有效样本。失败、超时和坏样本单独计数，保留原始匿名数据与重算方式。 |
| 滚轮问题 #73 | 固定实体动作和目标焦点，逐次对账设备报告、应用映射、实际输出和目标 UI 位移。检查方向、重复、被抑制和合并次数。 | 能定位丢失或重复所在环节。修复需保留一次动作到期望位移的回归，避免盲目倍增补发。 |
| 未知注入源 #5 | 在隔离桌面复现，记录应用自有输入标记、来源、动作及进程生命周期。先单独验证 ButtonPoint、浏览器、输入法和其他已知辅助进程，再交叉组合。 | 只有同一输入链的来源标记和受控复现才能归因。无法归因的样本记录为未知并保留可复验条件。 |

## P1 开发候选的持续验证

- 每次推送和 PR 运行源码检查。需要额外验证安装、插件和 Android 构建时使用[候选验证分支](nb4-release-runbook.md#ci-verification-scope)。按提交分别记录运行链接、签名类型和结果。
- Windows 候选变动涉及原生业务模块、编译清单或共享测试夹具时，用当前提交验证 Cython 导入路径、原生套件和冻结冒烟。保留失败轮次和复验命令，注明哪些旧结果与当前输入逐项一致。工作流和发布门禁的变更另行审查后提交。

## P2 生产签名与安装验收

- 在获准的构建环境准备 Inno Setup、Windows 生产签名、Android 原签名以及可复原的测试机。按 [构建与发布](packaging-and-release.md)冻结同源候选并记录源码、tree、版本、构件哈希和签名校验。证书、密码和真实配置留在受控环境。
- Windows 按实际签名安装器验证 AppId、普通权限首装、单实例、设置迁移、旧版保数据升级、模拟失败的回滚和卸载策略。准备可恢复的旧版及初始化测试数据，每个场景记录前后版本和配置保留结果。
- Android 用生产包 `com.clickpilot.mobile` 验证签名连续性、versionCode 单调、同签名覆盖升级、原配对档案和设置保留。测试签名不一致的安装失败及恢复方式时使用隔离设备和可恢复档案。
- 支持性检查通过后，把脱敏摘要和未决项写入当前候选的验收问题，并从 [现场验收入口](field-acceptance.md) 接续。正式 Tag、Release、分发及对真实设备的安装按用户授权执行。

前一版计划及源码验收历史见 [0.8.93 候选](https://github.com/cherwinyu/ButtonPoint/blob/1711aded2564541387fdb8db5411ba68db59b64b/docs/development/next-work.md)。
