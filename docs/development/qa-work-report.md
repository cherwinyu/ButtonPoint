# ClickPilot 全量 QA 工作报告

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
