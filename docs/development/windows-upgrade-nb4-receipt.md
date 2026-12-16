# NB4 Windows 安装覆盖与恢复回执

日期 2026-12-15。分支 `task/buttonpoint-windows-upgrade-nb4` 从 [PR #4](https://github.com/cherwinyu/ButtonPoint/pull/4) 的冻结提交继续。
PR #4 依赖 [PR #3](https://github.com/cherwinyu/ButtonPoint/pull/3)。程序候选的冻结 SHA 为
`168b6116ebd736216cdd38bd8bd93e5db35747e6`，tree 为 `c1f97f81dd6374c19ee6fd9e04c2a138537588c0`，版本为 `0.8.99`。

## 构件来源和字节校验

| 安装器 | 冻结提交 | Tree | NB4 重算 SHA-256 | Authenticode |
| --- | --- | --- | --- | --- |
| 0.8.97 重建 | `8c82acdbd1bfc6dcec2a7c4fa6b5d802cec1a2ff` | `80e94effd6720e96e6f561cfde1e7641b0b56042` | `678ED2D472F5A990CDDB6D5CC1BA163CA8A8985B9B48AFD695E5F20C677054C4` | `NotSigned` |
| 0.8.98 重建 | `fb20a31ddfd74d192eb4dc57e2eb3193239a2c54` | `178094a2af9f81dcb5c72f2641008d66453d7d21` | `77C63DED080CC61AFDDE6A84FA3E6120788FCCAA1EE514E8B1277A2EA98BB8A4` | `NotSigned` |
| 0.8.99 候选 | `168b6116ebd736216cdd38bd8bd93e5db35747e6` | `c1f97f81dd6374c19ee6fd9e04c2a138537588c0` | `E60C365A9937D16686F780B5EF6A6A55593FF5545F6EDD3B8FB31706801BE11A` | `NotSigned` |

0.8.97 从冻结源码完整重建，源码套件 5,276 项，59 跳过，原生套件 5,276 项，60 跳过。0.8.98 和 0.8.99 从各自冻结源码
重新冻结运行包，复用并独立重新验证 202 个内容相同的 Cython 模块输入。两代运行包均通过产物清单、版本、HID helper 自检、
`--dry-run` 和 `--qt-runtime-check`。三个安装器均由各代对应的 Inno 安装入口生成，0.8.99 的目录内嵌清单只准入本表的两个重建旧包。

NB4 未取得两份原安装器。原 0.8.98 的 [PR 回执](https://github.com/cherwinyu/ButtonPoint/pull/4) 记载 SHA-256
`4D1EFA69ECD271CC34A261FA880235893253A0B89B1CA992DBDB9BF18A242D28` 和 `NotSigned`。其字节与原 0.8.97 的字节均未在 NB4 复验。

## 自动化和变更边界

0.8.99 定向验证 212 项通过，覆盖安装事务、程序目录升级、源码边界、隐私和构建规则。使用现有维护锁，安装助手在运行中保留锁句柄。
程序替换和原生卸载日志写入后才提交 HKCU 登记、版本化链接和已启用的本应用自启动。排查位置为
`%LOCALAPPDATA%\Programs\ClickPilot.installing`。程序目录之外的 ClickPilot 与官方 MoteDeck 配置分别使用合成标记验证。
RC003、WeType、手机控制、生产签名入口和工作流没有安装任务附带的变更。Windows 运行源码目录仅变更 `VERSION`。

## 断网 Windows Sandbox 标准用户结果

来宾 Windows `10.0.26100.0`，标准用户无 Administrators 组成员身份，IPv4 默认路由数为 0。映射目录仅包含固定开发包、测试脚本
和输出。0.8.97、0.8.98 的各自首装、`--version`、`--dry-run`、`--qt-runtime-check` 和卸载均退出 0。0.8.98 覆盖 0.8.97
仍在准备阶段退出 7，旧版随后报告 0.8.97。此项归保护测试。

| 实际 0.8.99 验收 | 安装退出 | 运行版本 | 卸载退出 | 程序字节 |
| --- | ---: | --- | ---: | --- |
| 新用户首装 | 0 | 0.8.99 | 0 | 1,846 项匹配 |
| 覆盖重建的 0.8.97 | 0 | 0.8.99 | 0 | 1,846 项匹配 |
| 覆盖重建的 0.8.98 | 0 | 0.8.99 | 0 | 1,846 项匹配 |

三个场景的版本、导入和 Qt 冒烟都退出 0。安装后核对 HKCU AppId 登记、固定程序根、原生 `unins000.exe` 和 `unins000.dat`，以及
开始菜单和桌面版本化链接的目标与 `--settings`。0.8.97 已启用的自启动重绑到 0.8.99，0.8.98 原先关闭的保持关闭。
0.8.99 卸载移除登记、活跃程序目录、链接及本应用自启动。合成 ClickPilot 与官方 MoteDeck 数据标记的 SHA-256 保持一致。

故障试验的普通安装命令为 `ClickPilotSetup-0.8.99-unsigned.exe /VERYSILENT /SUPPRESSMSGBOXES /NORESTART /TASKS=desktopicon /LOG=<case.log>`。
恢复用同一命令加 `/RECOVER`，总退出 7 表示在准备页结束，恢复成败须同时核对 `ClickPilot transaction recover result`。
原始日志、合成配置校验和逐文件摘要留在 NB4 测试输出目录。公开回执只采用脱敏的结果、命令和哈希。

| 故障和原始日志前缀 | Sandbox 注入 | 安装 / 恢复 / 旧版 `--version` 退出码 | 可观察结果 |
| --- | --- | --- | --- |
| `fault-stage-digest` | 对 `ClickPilot.installing\staged\MoteDeck 0.8.99.exe` 追加合成标记后完成暂存校验 | `7 / 7 / 0` | `prepare` 报摘要不符，旧版目录保持可用 |
| `fault-running-app` | 启动旧版 `MoteDeck 0.8.97.exe --settings` 并确认设置实例锁已存在 | `7 / 7 / 0` | 正常安装入口拒绝并发维护，关闭测试进程后恢复检查通过 |
| `fault-occupied-file` | 以 `FileAccess.Read` 和 `FileShare.ReadWrite` 持有旧版主程序句柄 | `3 / 7 / 0` | `activate` 报文件占用，旧版未切换 |
| `fault-unknown-file` | 在程序根创建 `unowned-qa-control.txt` 并核对原字节 | `7 / 7 / 0` | 未登记文件留在原位置，移走测试标记后恢复入口无待处理事务 |
| `fault-reparse-path` | 在程序根用 `New-Item -ItemType Junction` 建到隔离对照目录的联接 | `7 / 7 / 0` | 联接及目标标记保留，解除测试联接后恢复入口无待处理事务 |
| `fault-replacement-rename` | 用目录句柄持有 `staged` 并禁止共享删除，随后释放句柄 | `3 / 7 / 0` | 两次改名之间活跃目录缺席，0.8.97 位于 `previous`。首次自动恢复在归档时仍受锁影响，释放后恢复成功 |
| `fault-registration-write` | 对合成 AppId 项临时增加当前账户的 `RegistryRights.SetValue` 拒绝，随后还原 DACL | `21 / 7 / 0` | `finish` 写入登记受拒，旧程序及登记恢复 |
| `fault-shortcut-write` | 在版本化开始菜单链接旁创建 `ClickPilot 0.8.99.lnk.clickpilot-writing` 对照文件 | `21 / 7 / 0` | 更新失败且对照文件保留原字节，移除对照后复跑恢复通过 |
| `fault-backup-digest` | `previous` 出现后向其 0.8.97 主程序追加合成标记，保留同一场景的原字节副本 | `21 / 7 / 0` | 损坏状态恢复命令退出 7、助手退出 21。保留的活跃 0.8.99 在修复前可报告版本。补回已核验旧字节后，恢复助手退出 0 |
| `fault-before-commit-termination` | 活跃 0.8.99 出现且观测到 `ClickPilotMaintenance.exe finish` 后，对该测试安装器执行 `taskkill.exe /PID <PID> /T /F` | `1 / 7 / 0` | 中断日志止于原生卸载日志生成，恢复前可启动 0.8.99，恢复后可启动 0.8.97 |

每次恢复都复验了 0.8.97 的主程序和原生卸载文件哈希、HKCU 版本登记、开始菜单和桌面链接、已有自启动及合成数据。最后一次恢复后
复验旧版运行冒烟，再按旧卸载器要求关闭旧版自启动，原生卸载退出 0。早期合成载荷演练和注入脚本自身调试独立留档。

正式签名及发布仍需维护者授权。准入原安装器对应的已装字节，还需取得原构件并另行核对；本次目录绑定到上表两个重建件。

## 既有 0.8.98 CI

下列已成功的运行以 GitHub API 的 `head_sha` 为准记录触发提交，实际 checkout 从作业日志读取。PR merge commit 的 tree 与冻结的
0.8.98 相同。Android push 的成功记录为 attempt 2。

| 工作流运行 | Event | Attempt | API head SHA | 实际 checkout |
| --- | --- | ---: | --- | --- |
| [Windows](https://github.com/cherwinyu/ButtonPoint/actions/runs/49490845388/attempts/1) | `push` | 1 | `fb20a31ddfd74d192eb4dc57e2eb3193239a2c54` | `fb20a31ddfd74d192eb4dc57e2eb3193239a2c54` |
| [Linux](https://github.com/cherwinyu/ButtonPoint/actions/runs/49490845738/attempts/1) | `push` | 1 | `fb20a31ddfd74d192eb4dc57e2eb3193239a2c54` | `fb20a31ddfd74d192eb4dc57e2eb3193239a2c54` |
| [Android](https://github.com/cherwinyu/ButtonPoint/actions/runs/49490845314/attempts/2) | `push` | 2 | `fb20a31ddfd74d192eb4dc57e2eb3193239a2c54` | `fb20a31ddfd74d192eb4dc57e2eb3193239a2c54` |
| [Windows](https://github.com/cherwinyu/ButtonPoint/actions/runs/49490852003/attempts/1) | `pull_request` | 1 | `fb20a31ddfd74d192eb4dc57e2eb3193239a2c54` | `f041c335de48e594a75c12b7e6899771d9cadc9f` |
| [Linux](https://github.com/cherwinyu/ButtonPoint/actions/runs/49490852117/attempts/1) | `pull_request` | 1 | `fb20a31ddfd74d192eb4dc57e2eb3193239a2c54` | `f041c335de48e594a75c12b7e6899771d9cadc9f` |
| [Android](https://github.com/cherwinyu/ButtonPoint/actions/runs/49490851997/attempts/1) | `pull_request` | 1 | `fb20a31ddfd74d192eb4dc57e2eb3193239a2c54` | `f041c335de48e594a75c12b7e6899771d9cadc9f` |
