# 多设备控制架构与状态机

编码必须遵守 [线协议 v2](../protocol.md#control-plane-v2-multi-device)。本文固定进程内模块和交接顺序。v1 服务 UUID `34887e25-a743-4d02-84c3-19f19d8cca32` 的首包契约不改。

## 入口

v2 使用另一个 RFCOMM 服务 UUID：

`f3a1c0de-7b64-4e2a-9d10-6c8b5a4e2107`

帧格式仍是 4 字节大端长度加 UTF-8 JSON，长度 2–8192。`v` 只能是整数 2。手机连接后发送第一条 `hello`。Windows 不向未声明 v2 能力的对端发送 `control_*`。

同一台电脑上的 v1 监听和 v2 监听共用一个活动控制槽、同一套设备身份和同一个输入门禁。v1 没有 `controlEpoch`。仅当没有任何 v2 活动关系、准入允许、并且这台电脑上只有这条 v1 数据连接时，v1 才按今天的单连接方式成为所有者。只要存在 v2 活动关系，v1 输入一律拒绝。v1 套接字可以保持在线，但不能绕过所有者检查。

## 身份

| 标识 | 含义 | 不做什么 |
|---|---|---|
| `deviceId` | 手机侧是已认证蓝牙地址，12 位大写十六进制。电脑侧是本次监听所用本机适配器地址，由 Windows 填入 `ready` | 不接受对端报文里自报的地址覆盖套接字身份 |
| `computerId` | 与上面的电脑适配器地址相同 | 手机不能自选 |
| `connectionId` | 一次应用通道 | 旧通道回调不能改新通道 |
| `session` | Windows 发出的 32 位小写十六进制 | 手机不能挑选 |
| `accessEpoch` | 现有授权代次 | 不表示活动控制，也不表示暂停新控制 |
| `admission` / `admissionVersion` | `accepting` 或 `paused`，以及该策略版本 | 暂停新控制不修改授权代次 |
| `controlEpoch` | 活动控制代次，从 0 开始表示没有所有者。成功提交后加 1 | 不持久化可复用的活动 token。只持久化已经用过的最大代次，重启后活动关系清空 |
| `activeTargetGeneration` | 手机当前活动目标代次 | 防止两台电脑同时让同一部手机进入有效控制 |
| `requestId` | 一次切换事务，小写 UUID | 终态之后不能再批准 |
| `seq` | 每个方向各自从 1 连续递增 | 不能代替控制权检查 |

对端自报的 `hardware=true` 或 `source=hardware` 不能成为批准依据。时间用本机单调时钟。

## 模块

Windows 纯逻辑放在 `apps/windows/rc003/src/motedeck/mobile_controller/control/`：

| 文件 | 职责 |
|---|---|
| `model.py` | 设备、准入、活动槽、请求和结果。无套接字、无 Qt |
| `protocol_v2.py` | 编解码和字段校验 |
| `handoff.py` | 第 5.3 节顺序。输出待发送消息和本地清理，不直接注入输入 |
| `remote_confirm.py` | RC003 选择层和 OK/Back 消费。只接受已核验设备和输入代次 |

Windows 传输和界面：

| 文件 | 职责 |
|---|---|
| `windows/server_v2.py` | 持续 accept，每连接独立解码、序号、心跳和写队列 |
| `windows/control_service.py` | 把 v2 连接接到 `handoff.py`，并调用现有输入清理 |
| `windows/host_qt.py` | 在现有手机窗口增加页签。套接字线程不碰控件 |
| 现有 `arbiter.py`、`host.py` | 执行前再查所有者与 `controlEpoch` |

Android：

| 文件 | 职责 |
|---|---|
| `control/ControlModels.kt` | 与 Windows 相同的状态含义 |
| `control/ControlProtocol.kt` | 与 `protocol_v2.py` 相同的字段 |
| `control/ComputerStore.kt` | 迁移 A/B/C，见迁移文档 |
| `control/ControlCoordinator.kt` | 唯一 `activeTarget` 和请求事务 |
| `BluetoothClient.kt` | 每台电脑一条连接。控制切换不 retire 其他正常通道 |
| `RemoteSessionService.kt` | 后台与界面共用同一状态 |

现有 `MotionQueue` 的合并、限速和取消保留，并按连接与控制代次隔离。

## 请求状态

`proposed` → `awaiting_confirm` 或 `reserved` → `revoking` → `committing` → `committed`。

失败终态：`rejected`、`cancelled`、`expired`、`failed`、`superseded`。终态不可回到进行中。

空闲目标从 `proposed` 直接进入 `reserved`。忙碌目标进入 `awaiting_confirm`，只有目标端的有效同意才能继续。发起端的选择本身就是发起端同意，不能代替目标同意。

## 交接顺序

1. 记录发起端、目标和当时看到的 `receiverState`、`controlEpoch`、`admissionVersion`。
2. 等待期间不持有跨请求的长锁，不清理旧控制。拒绝、取消、到期都保留旧关系。
3. 同意或自动继续后，短时预留手机活动槽和电脑接收槽。再核对授权、准入版本、在线代次和被替换对象。不一致则撤销这次同意，不自动换成新的对象。
4. 停止受影响端的新输入，清空该控制域未执行的队列，释放该代次持有的键鼠。不释放 RC003 或其他来源持有的资源，也不关闭用户或 RC003 自己打开的任务视图。
5. 收到带原所有者、原 `controlEpoch`、原 `connectionId` 的撤销确认后才继续。确认的是指定旧代次已经失效，不是“收到过消息”。旧端若已进入更新的关系，迟到清理只能动旧代次的资源。
6. 分配新 `controlEpoch`。手机确认唯一目标，电脑确认唯一来源。双方都发出就绪后才接受新输入。
7. 向仍在线的受影响端推送结果，关闭全部确认入口，释放预留。重复提交返回同一结果，不再次清理，也不再次提示成功。

预留期限与交接期限共用 3 秒。冲突时全部释放并失败，不两边各占一把锁等待。

## 语音屏障

外部输入法可能在热键释放之后继续上屏。内部 epoch 不能单独证明文字已经结束。

- 没有在途语音时，键鼠代次失效即可进入提交。
- 有在途语音时，必须看到该请求的取消或完成，并且本机语音所有者已经释放。看不到就让本次交接 `failed`，代码 `voice_barrier_unconfirmed`。
- 已经开始撤销时失败，两端进入待机或同步，不宣称恢复了旧控制，也不重放已取消的录音。
- 新的语音会话在屏障完成前不能开始。迟到的识别结果只能记在旧请求上，不能改投新目标。
- 手机报文不能把屏障声明为成功。

这条规则同时服务多设备 R12 和实时输入的停止要求。在真机证明 WeType 不再迟到落字之前，录音中的交接自动化可以用可控屏障，真机结果分开记录。

## 输入门禁

`action`、`move`、`scroll`、`drag`、`voice_start`、`voice_data`、`voice_end`、`voice_cancel` 都带 `controlEpoch`。入队时和执行前各查一次。不匹配则 `stale_control`，不产生输入。

拖拽仍只在 Windows 真实宣告 `drag=true` 时开放。当前 native 手机后端是 `drag_available=False`，本轮不因为测试替身支持就宣告真机支持。

## 错误码

`unauthorized`、`admission_paused`、`transaction_busy`、`request_expired`、`state_changed`、`capability_insufficient`、`peer_unreachable`、`handoff_failed`、`capacity_exceeded`、`voice_barrier_unconfirmed`、`confirm_unavailable`、`stale_control`。

未知消息类型只拒绝该帧并继续服务其他对端，不断开整台电脑的监听。单条慢连接不能让其他对端的租约一起失效。

## 重启

先恢复身份、档案和准入策略，再同步在线状态。不凭上次选中抢占控制。活动 token 只存在于内存。
