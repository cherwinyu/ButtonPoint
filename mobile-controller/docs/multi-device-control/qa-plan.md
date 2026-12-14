# 多设备控制 QA 映射

本文登记需求、代码和将要运行的测试。在对应测试实际通过之前，结果都是 `NOT_RUN`。真机缺少第二台电脑、第二部手机、RC003 或签名材料时写 `BLOCKED`，不改成通过。

用例编号沿用实施契约 T01–T72。自动化用可控时钟和可控传输，不靠真实 sleep 碰运气。每条交接测试都要断言错误目标上的有效输入次数为 0。

## 需求映射

| 需求 | 模块 | 计划中的代码 | 计划中的自动测试 | 真机 |
|---|---|---|---|---|
| R01 | M01 M03 M04 | `control/model.py`，`server_v2.py`，`BluetoothClient.kt` | T01 T30 | 两机两手机都在线 |
| R02 | M05 | `handoff.py`，`ControlCoordinator.kt` | T11 T12 | 独占关系 |
| R03 | M05 M07 M08 | 两端发起入口 | T02 T03 | 手机发起和电脑发起 |
| R04 | M05 | 空闲自动路径 | T02 T03 | 空闲目标无需再点连接 |
| R05 | M05 M07 M08 M13 | 目标确认 | T04 T06 T49 | 手机弹窗与遥控器发起 |
| R06 | M05 | 等待保留旧关系 | T07 T08 T20 | 等待时原输入仍有效 |
| R07 | M03 M14 | 原通道保持 | T02 T62 | 待机不是断开 |
| R08 | M05 | 双忙只建立申请的一对 | T05 T62 | 四端同时看 |
| R09 | M06 | 执行前代次检查 | T17 T18 T72 | 唯一标记动作只落在新目标 |
| R10 | M02 M05 | 去重、超时、乱序 | T08 T13 T16 T47 | 故障注入为主 |
| R11 | M07 M14 | 弹窗与通知同一请求 | T25 T26 | 后台通知 |
| R12 | M06 | 语音屏障 | T20 T21 T22 T44 T48 | 现有 WeType 路径 |
| R13 | M01 M09 | 每台电脑的档案 | T23 | 切换后按键方案正确 |
| R14 | M09 | `ComputerStore.kt` | T32 T70 | 升级包保留数据 |
| R15 | M02 | v1/v2 组合 | T33 T46 | 有旧包时补测 |
| R16 | M07 M08 | 页签、键盘、缩放 | T34 T35 | 截图 |
| R17 | M10 | 上限、心跳、重启 | T15 T27 T28 T29 T36 | 休眠与重建 |
| R18 | M11 M12 | 双端产物 | T39–T43 | 安装升级 |
| R19 | M13 | `remote_confirm.py` | T50–T60 | 真实 RC003，无鼠标模态框 |
| R20 | M14 | 结果事件 | T61–T64 T68 | 新两端和被替换端 |
| R21 | M01 M08 | 准入策略 | T24 T69 | 重启后暂停仍在 |
| R22 | M13 M14 | 统一请求身份 | T54 T65 | 旧通知和旧双击无效 |

## 分阶段命令

实现过程中，工作目录 `apps/windows/rc003`，解释器为该目录 `.venv` 里的 Python 3.12。先跑新增测试和现有手机协议测试：

```powershell
$env:PYTHONPATH = Join-Path (Get-Location) 'src'
$env:PYTHONUTF8 = '1'
$env:PYTHONIOENCODING = 'utf-8'
.\.venv\Scripts\python.exe -m unittest tests.test_control_handoff tests.test_control_protocol_v2 tests.test_remote_confirm tests.test_mobile_protocol_frames tests.test_mobile_service -v
```

Android 工作目录 `mobile-controller/android`：

```powershell
.\gradlew.bat :app:testDebugUnitTest :app:lintDebug
```

最终冻结后再选一个全量入口。Windows 源码全量是 `unittest discover -s tests -t . -p test_*.py`。编译全量、HID helper 和安装器只在候选构建阶段运行。不要把文档提交的检查说成产品全量已通过。

## 真机条件

具备已授权的 Windows 主机、ADB 手机和 RC003 时，按实施契约第 8 节做普通安装、连接、输入和恢复。第二台电脑或第二部手机不存在时，T01 的真机列保持 `BLOCKED`，模拟四端的自动测试仍要做。RC003 不在场时，T50–T60 的硬件列保持 `BLOCKED`。Chromecast 硬件不在场时，U05 的硬件列保持 `BLOCKED`。

录音中的交接在 WeType 迟到上屏被证明消除之前，不能把自动屏障测试写成实机结果安全已通过。

## 发布门禁

G01 文档先行由本目录的文档提交关闭。G02–G04 随实现和自动测试关闭。G05、G06、G08、G12、G13 依赖真机证据。G09、G10 依赖双端产物和签名状态。公开 URL 未提供时，G10 里的公开下载入口保持未开始。正式 tag 不在本计划自动创建。
