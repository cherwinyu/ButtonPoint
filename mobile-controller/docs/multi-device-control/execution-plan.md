# 多设备与本轮修复的实施顺序

文档提交之后按此顺序改代码。共享文件串行修改：Windows `server.py`、`host.py`、`SettingsController`，Android `BluetoothClient.kt`、`MainActivity.kt`，以及配置契约。

## 已冻结、实现时不得再待定

- v2 UUID、字段、错误码和交接顺序： [协议](../protocol.md#control-plane-v2-multi-device) 与 [架构](architecture.md)。
- 界面文案、RC003 usage、OK 双击间隔的现有解析路径和 0.550 秒长按： [界面](ui-spec.md)。
- A/B/C 迁移和 v1 共存： [迁移](migration-and-compatibility.md)。
- 上游分组： 采纳决定。

## 顺序

| 步 | 内容 | 先看到的结果 |
|---|---|---|
| 1 | U01 空快捷键 | 空 token 不启动 WinUHid |
| 2 | U03 API 缓存与按需诊断 | 重复调用复用绑定，诊断可关 |
| 3 | W02 手势时钟夹具 | 180 ms 阈值两侧由可控时钟驱动；生产路径只有在正常入口仍重复按键时才改 |
| 4 | W03 录音权限 | `AudioRecord` 创建前处理拒绝和撤回，候选 Lint error 为 0 |
| 5 | W04 W05 的代次、重连和请求边界 | 旧输入在最后写入前失效；请求 ID 边界有测试 |
| 6 | U02 与 U04 | 持按线程有界；物理键盘与注入来源分开 |
| 7 | U05 U06 | 恢复、多记录、代理和 404。Chromecast 真机另计 |
| 8 | U07 与 W06 | 先按已写语义改档案和首次迁移竞争 |
| 9 | M01 M02 | 纯状态机和协议测试覆盖决策表 |
| 10 | M03 M04 M05 M06 | 多连接、交接、清理和语音屏障 |
| 11 | M07 M08 M13 M14 | 两端界面、遥控器确认和结果反馈 |
| 12 | M09 M10 | 迁移、容量、重启 |
| 13 | U08 W09 W10 | 公开清单和独立安装身份。没有公开 URL 时不做迁移 |
| 14 | W08 | 在屏障代码存在后复验停止、切焦和迟到落字 |
| 15 | W12 W13 | 同一提交的双端构建、哈希、说明和剩余条件 |

W07 的产品规则就是 M01–M14 与 R01–R22。不另做一套简化切换。

## 文件所有权

同一时间只有一个实现者改下列路径。文档和纯逻辑可以先落地，界面随后接到同一状态对象。

- `mobile_controller/control/*` 与 `protocol.md`：协议所有者。
- `server.py`、`server_v2.py`、`host.py`：Windows 传输。
- `host_qt.py`、`remote_confirm.py`：Windows 界面与遥控器。
- Android `control/*`、`BluetoothClient.kt`、`MainActivity.kt`：手机端。
- `app_profiles.py` 与设置控制器：档案，排在 U07，不和多设备协议同时改同一函数。

## 版本

每个提交批次按仓库规则递增 Windows `VERSION`。Android `versionCode` 只在手机应用代码改变的批次增加。文档批次不增加 `versionCode`。首次公开 `1.0.0` 仍等用户决定。

## 阻塞时继续做的事

缺少公开 URL：继续私库修复、测试和本地导出检查。缺少签名：继续未签名 Windows 构建说明和 Android debug 测试。缺少第二台设备或 RC003：继续自动测试，并把对应真机行留成 `BLOCKED`。
