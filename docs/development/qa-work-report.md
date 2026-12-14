# ClickPilot 全量 QA 工作报告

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
