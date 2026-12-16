# ClickPilot 全量 QA 工作报告

## 2026-12-16 公开主干合入与 Windows 卸载恢复

PR #3 以合并提交 `91e1dd16cad0bcdf1527d23f70659c7b55dc0c96` 进入 `main`，随后 PR #4 转向 `main`，以合并提交 `68d5504823c07414e770740fe7c126ed7c3ec560` 合入。最终主干版本为 `0.8.99-rc1`，tree 为 `8d0542e42d99d860bc79a33602ebdcf7e2a3c136`，与 #4 最终头 `2431556bb5be54d84b70a5266fdc1b4823f59c89` 一致。两次合并均保留原提交关系。 [PR #3](https://github.com/cherwinyu/ButtonPoint/pull/3) · [PR #4](https://github.com/cherwinyu/ButtonPoint/pull/4)

### CI 回执

下表中的 head SHA 来自 GitHub Actions 按提交查询，checkout 来自各作业的 `git log -1 --format=%H`。PR #4 的旧目标和改指 `main` 后的合并预览分别为 `82c95a414bac320f6f37277c3b65617f447c34e4` 和 `eb00b8ae3b1718a5f1c5a8538e8fa1d21843b73b`，与最终主干文件树一致。

| 范围 | Event / Attempt | API head SHA | 实际 checkout | 三端结果 |
| --- | --- | --- | --- | --- |
| #3 冻结头 | `push` / 1 | `190df3adbdd1ba80018cfc439ae0241083fe3ea9` | 同 head | [Windows 5,267 项、59 跳过](https://github.com/cherwinyu/ButtonPoint/actions/runs/49466195649/attempts/1) · [Linux](https://github.com/cherwinyu/ButtonPoint/actions/runs/49466195661/attempts/1) · [Android](https://github.com/cherwinyu/ButtonPoint/actions/runs/49466195663/attempts/1) 均通过 |
| #3 合入前验证 | `pull_request` / 1 | `190df3adbdd1ba80018cfc439ae0241083fe3ea9` | `f78e3acef8a29768ccfd89451cdda432d6ad86e8` | [Windows](https://github.com/cherwinyu/ButtonPoint/actions/runs/49466202400/attempts/1) · [Linux](https://github.com/cherwinyu/ButtonPoint/actions/runs/49466202350/attempts/1) · [Android](https://github.com/cherwinyu/ButtonPoint/actions/runs/49466202343/attempts/1) 均通过 |
| #4 最终头 | `push` / 1 | `2431556bb5be54d84b70a5266fdc1b4823f59c89` | 同 head | [Windows 5,289 项、59 跳过](https://github.com/cherwinyu/ButtonPoint/actions/runs/49528396424/attempts/1) · [Linux](https://github.com/cherwinyu/ButtonPoint/actions/runs/49528396386/attempts/1) · [Android](https://github.com/cherwinyu/ButtonPoint/actions/runs/49528396418/attempts/1) 均通过 |
| #4 串联验证 | `pull_request` / 1 | `2431556bb5be54d84b70a5266fdc1b4823f59c89` | `82c95a414bac320f6f37277c3b65617f447c34e4` | [Windows 5,289 项、59 跳过](https://github.com/cherwinyu/ButtonPoint/actions/runs/49528404212/attempts/1) · [Linux](https://github.com/cherwinyu/ButtonPoint/actions/runs/49528404119/attempts/1) · [Android](https://github.com/cherwinyu/ButtonPoint/actions/runs/49528404117/attempts/1) 均通过 |

合入后的主干 push 以 `68d5504823c07414e770740fe7c126ed7c3ec560` 触发，三端运行均为 attempt 1。其完成状态以各自主干运行为准。 [Windows](https://github.com/cherwinyu/ButtonPoint/actions/runs/49709113065/attempts/1) · [Linux](https://github.com/cherwinyu/ButtonPoint/actions/runs/49709113320/attempts/1) · [Android](https://github.com/cherwinyu/ButtonPoint/actions/runs/49709113051/attempts/1)

- `c009282` 的开发版后缀未通过 Python 打包。切换为 `0.8.99-rc1` 后，Python 可编辑安装元数据为 `0.8.99rc1`，CI 通过原失败步骤。 [Linux 首轮失败](https://github.com/cherwinyu/ButtonPoint/actions/runs/49525175818/job/152474747452)
- `f6cde00` 的 Windows push 在 Qt 恢复窗口用例退出时报告 `Cleanup pending: Mousemaster`。NB4 用 0.6 秒合成状态写盘延迟复现，退出 `1`。测试夹具复用现有写盘隔离后，同一复现退出 `0`，24 项定向通过。真实恢复事件、worker 退出和生产状态文件仍由原有路径处理。 [Windows 首轮失败](https://github.com/cherwinyu/ButtonPoint/actions/runs/49525634028/job/152476308991)

### 断网 Windows Sandbox 和构件

未签名开发安装器 `ClickPilotSetup-0.8.99-rc1-unsigned.exe` 构建自 `f6cde00e1da498a7f7a080b2bf7f9c755d4cce24`，tree 为 `9bde18716308268b088def9b9a192f5e9ee3c984`。NB4 重算 SHA-256 为 `E520786197F5D074B8E79DF4C7C02AC2C0300DE1924B14B48A308F03220B5A70`，Authenticode 为 `NotSigned`。后续 `2431556` 只修改 Qt 测试夹具和分发清单，构件的冻结来源仍归 `f6cde00`。

在 Windows `10.0.26100.0` 的标准用户 Sandbox 中，确认网络关闭且无 IPv4 默认路由。安装与卸载命令均用 `/VERYSILENT /SUPPRESSMSGBOXES /NORESTART /LOG=<场景日志>`，安装另加 `/TASKS=desktopicon`。

| 场景 | 退出码 | 验证结果 |
| --- | --- | --- |
| 首装与版本读取 | 0 | 启动版本、登记、原生卸载器和快捷方式相符 |
| 覆盖现有安装 | 7 | 按预期拒绝，现有安装可卸载 |
| 重解析目录、缺安装回执、DLL 改变 | 均为 1 | 拒绝卸载，原登记及受影响字节保留。DLL 异常日志记录具体路径 |
| 移出改变的 DLL 后重试卸载 | 0 | 登记、原生卸载器和快捷方式移除。DLL 备份、无归属文件、ClickPilot 和官方 MoteDeck 的合成配置均保持原字节 |

旧版对照采用从 `fb20a31` 重建的 `0.8.98`，SHA-256 为 `77C63DED080CC61AFDDE6A84FA3E6120788FCCAA1EE514E8B1277A2EA98BB8A4`。缺 DLL 时，旧卸载器拒绝且出现阻塞弹窗，测试运行器退出 `124`。旧安装器重试退出 `7`，补回同一 DLL 后卸载退出 `0`。两轮原始日志和构件回执留在 NB4 的合成测试输出目录。

### 独立 QA

- Windows 席从与主干同树的检出独立运行 `python -W error::ResourceWarning -m unittest -v tests.test_installer_runtime_upgrade tests.test_single_instance_restore_event tests.test_hid_runtime_upgrade_qml tests.test_qt_settings_app.RunSettingsWindowShutdownCoverageTests`。合成配置、Qt offscreen、禁用实机输入，38 项通过，退出 `0`。独立重算候选缓存和 Sandbox 输入的安装器摘要，核对两份签名状态、原始日志和退出记录。裁定为定向通过，Sandbox 证据为原现场运行复核。
- 仓库席独立核对两条 PR 的 12 个成功作业、实际 checkout、历史失败、候选与主干文件树。公开分发清单核对 1,081 个文件，70 份 Markdown 的相对链接、第三方声明、Python 可编辑构建元数据和源码候选发布门禁均退出 `0`。裁定为源码和公开维护准备通过。正式发布门禁退出 `1`，阻塞项为素材许可。

### 公开仓剩余工作

- 先整合后续安装事务和 Android 测试修复。对冻结头 `7fd9988` 的试合并在安装脚本、`VERSION` 和分发清单三处有冲突。整合时需保留已合入的卸载恢复逻辑和后续事务的归属检查，再从统一候选验证首装、真实覆盖、失败恢复和卸载。 [后续任务分支](https://github.com/cherwinyu/ButtonPoint/tree/task/buttonpoint-audit-followup-nb4)
- 补双 Windows／双 Android、RC003 和适用 Chromecast 的真机与性能证据。 [现场验收计划](next-work.md)
- 正式发布检查仍因素材许可未获批准退出 `1`。生产签名、对应构件的安装验收和正式发布均待授权。 [构建与发布](packaging-and-release.md)

## 0.8.98 Windows 安装升级准备

本轮实现逐文件 SHA-256 的安装与卸载校验，并增加运行目录事务，用于在隔离目录验证暂存、切换、旧版保留和恢复。安装登记、版本化快捷方式、自启动和卸载归属尚待接入同一维护事务。现行安装入口对已有安装继续采取安全拒绝。原 0.8.97 Windows 安装器及 Android Debug APK 各自保留原始构件回执。

## 0.8.97 现场验收准备

本轮从 0.8.96 候选 `190df3a` 接续，加入 [WeType 浏览器事件采集页](../../tools/wetype-field-lab.html)、[现场性能 CSV 校验](../../tools/check_field_performance.py)和[现场交接说明](field-acceptance.md)。在 Windows 的两个空白 Qt 编辑框中，使用合成语音和受跟踪热键观察到预编辑和最终提交。第三次停止送入音频并在释放热键后发出 Escape，随后仍观察到提交。这次采样记录了编辑器事件，IME 宿主归因和逐录音身份仍待验证。生产外部确认屏障保留。

HY4 Flash high 独立审计复现了两类数值误判：总体样本掩盖某方向欠采样，及混合时钟域仍能通过。修后双向门禁均生效，同一候选、构件和场景混用时钟域会被拒绝，原审计反例纳入复验。

使用供应方签名有效的 Inno Setup 6.7.4 复现开发安装器编译：旧包装命令被 `Unknown option: /NI` 拒绝，退出码 1。通过 ISCC 支持的参数直接编译同一安装脚本和 0.8.96 运行时，退出码 0。包装入口已移除不兼容参数并要求生成的开发安装器为未签名。它继续核验实际输入、每个文件及输出回执。现有安装目录或登记仍按脚本策略拒绝覆盖，真实升级和回滚需要另行验收。

## 0.8.96 独立审计跟进

对 `0c2e82a` 的 HY4 max 独立 Windows 源码全量执行 5,267 项，59 项跳过，1 项错误，退出码 1。失败用例在 Windows 上用真实子进程模拟两个 BLE 候选，期待跳过阻塞的旧候选并选中可用候选。控制健康子进程的启动延迟后，本机复现相同的 `NoReachableCandidateError`。

夹具现在等待第一个子进程实际进入阻塞调用，再驱动原有的一秒探测期限。第二个子进程需要返回真实成功结果，整个用例有独立的事件循环上限并核验进程回收与所有权释放。相同受控延迟下修后通过，BLE 子进程模块 16 项通过。BLE 产品探测超时维持原有设置。

`163dc3b` 的三端 CI 与本机 Windows 源码全量通过。随后本机原生套件执行 5,267 项，60 项跳过，1 项失败，退出码 1。旧夹具在零帧用例里让工作线程与松手尾音自然竞争，偶尔在尾音结束前启动按键，会使「尾音结束后不得启动空会话」断言失败。修后的用例在语音锁内完成松手并明确推进尾音边界，交由生产代码判断输入已经结束，保留按键、提示和草稿文件断言。

## 0.8.95 软件收尾候选

本轮从公开主干 `11804ac204a6d2d1659b833981414453d153d7f9` 接续。它已包含原 17 文件 WIP、B01–B07 软件修复及 PR #2 的后续审计。主干三端复跑中 Android 和 Linux 通过；Windows 执行 5,267 项，59 项跳过，2 项错误，退出码 1。两个假窗口用例分别检查恢复通道清理失败后的退出和嵌入式导航的启动顺序，均因 `Cleanup pending: Mousemaster` 中断。[原 Windows 主干运行](https://github.com/cherwinyu/ButtonPoint/actions/runs/49287647086/attempts/1)

本机分别阻塞退出中的 `runtime-status.json` 写入，在两个用例复现相同错误。两个用例所在的夹具现复用已有的状态文件隔离，保留真实鼠标 worker、200 ms 清理确认及原退出顺序断言。状态文件持久化继续由鼠标模块的定向用例验证。Windows 普通补丁版本为 0.8.95，Android 仍为 34 / 0.2.21-prototype。

首个 0.8.95 提交 `76369c0` 的三端 push CI 通过，本机完整源码套件有 5,267 项、59 项跳过、1 项失败，退出码 1。失败的回执夹具允许旧录音在测试发布可见文字前看到新手势，受控延迟发布复现了旧草稿被保留。夹具现让旧回执在新手势采集缓存后明确取得自己的编辑器观察，并维持新录音不发 DOWN 的受控条件，同时核验旧草稿释放和新草稿 PCM 保留。产品的外部确认与过期行为按原实现执行。[首个 0.8.95 Windows CI](https://github.com/cherwinyu/ButtonPoint/actions/runs/49447210107/attempts/1)

候选三端 CI、同源 Windows unsigned runtime 与 Android Debug APK 的最终回执见 [Issue #1](https://github.com/cherwinyu/ButtonPoint/issues/1)。真实 WeType 逐次完成、设备、性能、生产签名和安装升级仍按[下一阶段计划](next-work.md)验收。

## 0.8.93 独立复审

两轮审计以 [冻结候选 `1711ade`](https://github.com/cherwinyu/ButtonPoint/commit/1711aded2564541387fdb8db5411ba68db59b64b) 为输入，tree 为 `22b73f41298a6b2161443bafb53aa4052778b9a7`。两位审计员单独核对源码、归档 CI 和开发构件，再执行隔离定向回归。实际结果按各审计范围记录。

### tclaude HY4 max

供应方报告执行 `hy4`。审计结论为 `FAIL`。独立执行 Windows 834 项、Android 57 项和插件 43 项，合计 934 项。另核对三端 CI、冻结构件和分发闭包。审计复现了录音尚在准备时连接 EOF 的缺陷。删除未启动录音后旧控制代次仍残留，导致替换连接的控制申请收到 `failed/state_changed`。

Windows 0.8.94 修复该缺陷。当采集从未启动且本地任务已经关闭，只退役与该任务匹配且已经断线的原手机、epoch 和连接。替换连接及其后继控制保持有效。回归让新连接在旧任务结束前完成握手，验证旧归属释放后能申请并提交更高 epoch。另覆盖路由关闭首次失败、重试成功后遗留诊断标记的情况。原实现和初版修复的对应受控回归均以退出码 1 保留。最终控制与语音定向套件的结果、主干验证和后续任务见 [Issue #1](https://github.com/cherwinyu/ButtonPoint/issues/1)。已开始的录音仍按本地结算和可信外部完成确认。Android 无产品改动，保持 versionCode 34。

审计还确认了外部完成确认接口在真实宿主中尚无生产调用方。真实录音结束后的 barrier 因此仍可能拒绝后续录音或交接。该路径的完成条件是可信宿主观察到原编辑器与这次录音的实际提交，现有等待和失败语义保留，不能从本地音频结束推断落字。真实编辑器和设备环境按 [P0 工作计划](next-work.md#p0-真实-wetype-完成回执)验收。

Android 候选 CI 曾在取消录音的时序导出用例读文件时抛出 `FileNotFoundException`。测试现在在原 5 秒断言内等待可读的最终 TSV，并继续校验已取消状态与文件内容。该调整仅涉及测试，Android 产品版本保持原值。[原失败运行](https://github.com/cherwinyu/ButtonPoint/actions/runs/49280595014/attempts/1)

同一 `88bd5fb` 的 Windows push CI 通过，PR CI 在运行中桥接退出探针遇到 Mousemaster 清理未确认。受控阻塞鼠标状态文件写入复现了相同错误。应用退出探针随后复用已用于其他离屏 Qt 探针的状态写入隔离，并保留生产鼠标 worker、200 ms 清理确认，以及窗口隐藏、退出成功和耗时断言。[原失败运行](https://github.com/cherwinyu/ButtonPoint/actions/runs/49282104064/attempts/1)

### tclaude HY4 Flash high

供应方报告执行 `hy4-flash`。审计结论为 `PASS_UNVERIFIED`。Windows 定向 547 项（1 跳过），Android 定向 77 项（5 跳过），浏览器回执 42 项及 Vokie worker 通过。三端运行、候选构件、分发回执和 Windows 安装器输入只读校验均与审计基线对账。未复现可归因于产品代码的失败。

审计指出 Windows 跳过原因摘要可能少计私有素材。重新读取同 SHA Windows CI 原始归档，确认私有素材 7 项、合计 59 项。当前留存摘要与归档计数相同。CI 运行结论和构件哈希没有受此核对影响。[Windows 基线 CI](https://github.com/cherwinyu/ButtonPoint/actions/runs/49272202724/attempts/1)

审计时，冻结候选的原生证据由上轮全量与最后 69 项定向复验组成。随后在同一 `1711ade` 冻结 SHA 验证了 202 个 Cython 模块的输入、二进制和导入路径，并补跑 Windows 原生全量，5,266 项中 60 项跳过，零错误、零失败，退出码 0，未触发严格资源门禁。旧轮次的两项夹具错误继续保留。Android CI 负责单测、lint 与 Kotlin 编译，0.8.93 基线的 Debug APK 来自同 SHA 本地构建。Vokie 与浏览器回执单测来自本地记录。真实 WeType、设备、性能和生产发布另有验收条件。[构建流程](public-build.md) · [下一阶段计划](next-work.md)

## 0.8.93 候选收尾

本批在公开 [0.8.92 基线](https://github.com/cherwinyu/ButtonPoint/commit/c6e926247932fa93a99c1c4e2666fa076ea159a8) 上接续 17 个未提交的 Python 文件。候选版本为 Windows 0.8.93、Android `34 / 0.2.21-prototype`。最终运行结果、构件摘要和 CI 指向各自验证的提交，汇总见 [Issue #1](https://github.com/cherwinyu/ButtonPoint/issues/1)。

- **B01** 受控 `ready` 调度证实，原夹具的松键包装器等待 flush，而 flush 等待由测试线程打开的 sink。这导致写入超时后安全抬键。原 Windows CI 保留为 5,207 项、59 跳过、1 失败，缺少该次运行的内部事件轨迹。早期 155 项结果只覆盖 B01 阶段。当前测试显式放行 sink 并有界等待，覆盖预卷仍运行和已完成两种调度、早期失败清理、第二段先采集后投递及两次按键配对。[0.8.92 Windows CI](https://github.com/cherwinyu/ButtonPoint/actions/runs/49241355000)
- **B02** 正常删除交接目标后，迟到的有效撤销 ACK 曾让手机保留旧电脑归属，旧电脑当时已经拒绝失效代次输入。现在只有与被撤销原连接、代次、epoch 和请求匹配的回执能退役原归属。目标 ready 仍由有效的当前交接决定。
- **B03–B05** 右 Ctrl 释放由原所有者负责，焦点短暂丢失只允许同一可信编辑器恢复。配置隔离在应用构造前生效。测试明确规定子进程 UTF-8 和 Git 路径分隔。采集路由仍有待恢复的快照时，拒绝当前手势；完成恢复后需一次新手势。
- **B07** 外部确认接口要求受信任宿主先绑定原编辑器，随后提供实际观察的编辑器及精确录音、手机、epoch 和连接。受控宿主验证本地先完成和外部先完成等顺序。真实 WeType 逐次确认来源待接通与验收。

0.8.93 首次 Windows 候选 CI 在 `ac35731` 运行 5,266 项，59 项跳过，7 项失败。B01 连续语音回归通过。7 项失败均涉及离屏 Qt 的鼠标 worker 清理。本地阻塞鼠标状态文件写入后复现两类关闭失败，夹具随后仅隔离该文件写入，保留真实 worker、200 ms 退出确认和退出顺序断言。原失败及退出码保留，复验按后续提交记录。[首次候选 Windows CI](https://github.com/cherwinyu/ButtonPoint/actions/runs/49264001310/attempts/1)

`cd9b908` 三端 CI 通过。本机 Cython 全量中，两项 B04 测试对诊断 trace 的 `autospec` 观察器未正确绑定 Cython 方法的实例。改用显式绑定实例的 Python 包装函数，继续调用真实关闭方法并验证调用对象、事件循环和补丁恢复。此项修改只涉及测试与证据，原生编译输入保持一致。

### 上游采纳

| 上游来源或功能 | 本批决定 |
| --- | --- |
| [MoteDeck 9451 修复](https://github.com/HZDavy/MoteDeck/commit/65ab10654a7f9dce77d2e1d2980f9ce6978f3f7a) | 适配 9450/9451 和合法 revision 的发现层。PowerShell 与 Python 共享词法样本，授权门禁继续校验身份和来源。 |
| GATT 报告布局 | 只保留已验证的 `9450/0110 → 0x29`。9451 未知布局安全拒绝，固件语音及运行时主备互切列入真机验收。 |
| 辅助程序和插件 | helper 输入未变时保留 generation 38。ClickPilot2Vokie 及浏览器回执扩展维持 0.2.1，沿用产品身份和私有发现路径。 |

### 候选入验时的状态

| 工作包 | 实现 | 定向 | 完整 | 真机 | 构件 |
| --- | --- | --- | --- | --- | --- |
| B00 | 17 文件及 5 新增核对 | 哈希与 Git tree 一致 | 不适用 | 不适用 | 不适用 |
| B01 | 双调度及失败清理 | 初始两项、组合回归通过 | 候选 QA | 待 RC003 | Windows 开发运行时 |
| B02 | 精确退役旧归属 | 真实协议、受控连接 | 候选 QA | 待 Android 和 Windows | Android Debug |
| B03 | 右 Ctrl 所有权和焦点恢复 | 168 项初始组合通过 | 候选 QA | 待物理按键和焦点 | Windows 开发运行时 |
| B04 | 配置夹具和 UTF-8 | 两种顺序、两个隔离进程及中文编码通过 | 候选 QA | 不适用 | 不适用 |
| B05 | 恢复欠账阻断旧手势 | 正常入口已纳入语音组合回归 | 候选 QA | 待 RC003 和 WeType | Windows 开发运行时 |
| B06 | 9451 发现及布局门禁 | 73 项通过，helper 校验通过 | 候选 QA | 待 9451 硬件 | Windows 开发运行时 |
| B07 | 可信编辑器证据接口 | 受控确认矩阵 | 候选 QA | 待真实 WeType 观察来源 | Windows 开发运行时 |
| B08 | 版本、报告和分发回执 | 按冻结提交核对 | 候选 QA | 不适用 | 不适用 |
| B09 | 冻结后构建和三端 CI | 分平台日志 | 以 Issue 记录为准 | 受控冒烟 | Windows unsigned、Android Debug |
| B10 | 真机和性能 | 需实机 | 不适用 | 待设备及测量 | 使用同源候选 |
| B11 | 正式安装与生产签名 | 需签名环境 | 不适用 | 待升级与回滚 | 待生产签名 |

## 历史审计

本轮审计从 ButtonPoint 首次公开的 [0.8.89 源码](https://github.com/cherwinyu/ButtonPoint/commit/987070271c427e687be6bcbe9ccefbf4fde1378e) 出发，tree 为 `6ff502062bc5ed40256ee603c124f282043367e4`。后续工作及验收门槛见[下一阶段工作与交接](next-work.md)。

## 公开基线

| 平台 | 当时验收 | 证据 |
| --- | --- | --- |
| Windows | 5,207 项，59 项跳过，第二次运行通过。初次的三项错误在原 SHA 的重试中均通过。 | [首次](https://github.com/cherwinyu/ButtonPoint/actions/runs/49230362032/attempts/1) · [复跑](https://github.com/cherwinyu/ButtonPoint/actions/runs/49230362032/attempts/2) |
| Android | 单测、lint 与 Kotlin 编译通过。0.8.89 基线另做本地 Debug 构建，APK SHA-256 为 `36e61fc26bc3e7923aeb050553148c066c25ad1acf05f01659b1752ee6bbb54f`。 | [GitHub Android 检查](https://github.com/cherwinyu/ButtonPoint/actions/runs/49230368633) |
| Linux | 254/254 个模块，5,207 项，123 项跳过，零失败、零错误。Chromecast 符号定向 7/7、零跳过。 | [GitHub Linux 检查](https://github.com/cherwinyu/ButtonPoint/actions/runs/49230374608) |

0.8.89 的 Windows 本地 unsigned runtime 和 Android debug APK 是该 SHA 的开发验证构件。公开源码、发布证据与后续改动各自按实际 SHA 归档。

## Windows 首轮复现记录

在公开基线的本机隔离副本中，IME 语音和 Qt 关闭测试类共 70 项通过。另用测试探针人为让分类时钟在创建手动计时器前跨过截止时间，两项 IME 测试复现了与 CI 相同的 `IndexError: pop from empty list`。此探针证明空列表错误可由该路径触发。GitHub 首轮未记录分类时间。Qt 首轮的 `WinError 145` 发生在临时目录删除期间，本机的同一测试未复现。

## 双模型独立审计

| 审计员 | 供应方实际返回 | 基线结论 | 可用验证范围 |
| --- | --- | --- | --- |
| tclaude HY4 max | `hy4` | PASS_UNVERIFIED | 459 项纯逻辑、协议、Frida 与构建定向测试，6 项跳过。另核对三端 CI、跨端协议与分发闭包。 |
| tclaude HY4 Flash high | `hy4-flash` | FAIL | 659 项协议、Frida、皮肤与构建定向测试，47 项跳过。另核对插件 42 项、皮肤包验证和三端 CI。 |

两个执行环境都有本地依赖限制，涉及 Qt 或 Android 的判断辅以公开 CI 和维护者定向验证。上述审计结论对应 0.8.89 基线。

## 本轮改动

| 发现 | 0.8.90 的处理 |
| --- | --- |
| IME 测试依赖真实时间。分类截止后生产代码立即处理，测试仍从空列表取计时器。 | [测试夹具](../../apps/windows/rc003/tests/test_ime_voice_delivery.py)给截止时间和 settle 失败场景注入受控分类时钟，保留 KEY_DOWN/KEY_UP、等待时间和音频顺序断言。 |
| Qt 用例的真实鼠标后台线程可能活过窗口测试主体。 | [关闭覆盖夹具](../../apps/windows/rc003/tests/test_qt_settings_app.py)收集真实 mouse controller，在删除测试配置目录前有界确认退出。模拟设置关闭异常继续测试后续诊断清理。 |
| WeType 扩展可从一页关闭整个网站的回执，其他已打开的同站标签仍可能显示 ON。 | [扩展后台](../../plugins/WeTypeAutoContinuation/browser_receipt/background.js)在回收网站权限之前取得同站标签，停用后更新各标签。Node 回归覆盖两页同站和一个不受影响的其他站点。跨站导航导致旧徽标的原推断未获证实。 |
| CI 文档和 workflow 触发规则不符，公开版本和皮肤文档引用陈旧。 | [Windows 验证规则](../../apps/windows/rc003/VALIDATION-AND-DELIVERY.md)按实际触发条件说明三个工作流，单列 Linux 取消规则。模块文档指向当前 VERSION、公开资产与发布门槛。 |

## 0.8.91 跟进

[0.8.90 Linux 全量](https://github.com/cherwinyu/ButtonPoint/actions/runs/49237705736)在取消预卷切换会话用例上再次出现空计时器列表。受控探针将分类前的实际等待推过截止时间，在 0.8.90 复现三项同类错误。0.8.91 为同一模块的两组 IME 语音模拟测试共用受控按键分类时钟，音频预卷继续使用独立计时。修复后完整 IME 模块 115 项通过，五个受控调度用例全部通过。这次修复集中在测试夹具的按键分类时钟。

## 0.8.92 跟进

[0.8.91 Windows 全量](https://github.com/cherwinyu/ButtonPoint/actions/runs/49239176660)的 IME 模块通过，设备/鼠标侧栏和五页布局的三个离屏场景在退出时触发短等待的鼠标关闭断言。将测试子进程的鼠标退出人为延后 350 ms，在修复前得到相同的三个断言失败。修复为离屏探针使用独立的五秒有界等待，并在断言失败时也清理设置与诊断，保留原布局、渲染和鼠标关闭断言。受控延迟下两个测试方法的三个场景均通过。五秒等待限于这两个离屏探针。

## 修复验证与边界

同站多标签用例在修复前可确定复现，在 0.2.1 扩展源码修复后通过。Node 扩展套件 42/42，Vokie worker 验证通过。Windows 的语音、Qt 退出及鼠标恢复等受影响测试 103 项通过，发行与构建契约 166 项通过。修复后的受控探针另验证底层时钟跨越分类窗口以及 Qt 等待后台线程退出，3 项通过。分发回执验证覆盖本次文本改动，既有资产和许可摘要延续。公开主干各 SHA 的结果见 [GitHub Actions](https://github.com/cherwinyu/ButtonPoint/actions?query=branch%3Amain)。

本轮交付为源码。真机、实时性能、外部 WeType/P04、生产签名、安装升级与回滚按[交接计划](next-work.md)分别验收。现有 0.8.89 构件及日志仍归其原 SHA。关于 Android 目标移除与待审批事务、容量诊断和未来协议兼容性的疑点按后续计划复验。
