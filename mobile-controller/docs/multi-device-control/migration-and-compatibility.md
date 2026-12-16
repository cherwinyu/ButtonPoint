# 迁移、版本组合与安装身份

## Android 旧数据

当前数据在 SharedPreferences `targets`：

| 键 | 含义 |
|---|---|
| `name0` `name1` `name2` | 槽位显示名，可空 |
| `address0` `address1` `address2` | 槽位蓝牙地址，可空 |
| `selected` | 0–2，只是上次查看或选中的槽 |
| `sendWithCtrl` | 发送键是否带 Ctrl |
| `keySounds` `keyHaptics` `feedbackStrength` `keySoundLevel` | 本机反馈偏好 |
| `askedForNotifications` | 是否已经询问通知权限 |

槽位 A/B/C 就是下标 0/1/2。空地址不生成设备。`selected` 不授予活动控制。

## 新存储

成功迁移后写入 schema 2 的 JSON 列表 `computers`。每台电脑一条：

| 字段 | 规则 |
|---|---|
| `address` | 身份。非法或空地址丢弃该槽 |
| `alias` | 显示名。同一地址重复时，优先保留原 `selected` 槽里的非空别名 |
| `order` | 原槽位顺序。重复地址合并为一条，保留较小的原下标作为顺序 |
| `sendWithCtrl` | 现有全局值复制到每台已迁移电脑。以后按电脑修改 |
| 反馈偏好 | 仍是本机全局值，不因为迁移变成某台电脑的活动控制 |

迁移开始前，把当时全部 `targets` 键值写入 `targets_schema1_backup`。迁移完成后保留这份备份，直到用户按恢复说明删除。写入用临时内容替换，重复启动发现 schema 已是 2 则不再改写。中断后下次启动从备份重新迁移。损坏的单条跳过并记入诊断，不清空其他设备。

授权状态不在这份 Android 偏好里。Windows 现有 `devices` schema 1 继续保存授权、名称、revision、bindings 和 `authorization_epoch`。准入策略另存 `control_policy.json`：`admission`、`admissionVersion`、`lastControlEpoch`。不把活动 token 写入该文件。

## 版本组合

| 手机 | 电脑 | 行为 |
|---|---|---|
| v2 | v2 | 多在线与交接 |
| v1 | v2 | 手机连旧 UUID。没有其他 v2 活动关系时，可以保持今天的单连接控制。存在 v2 活动关系时，这部手机在线但输入被拒绝，界面显示需升级 |
| v2 | 只有 v1 | 手机不把未知字段塞进旧 hello。连接失败或被拒绝时显示需升级，不自动改走“断开再让用户重连”冒充切换 |
| 旧通知、旧包 | 新事务 | 旧 `requestId` 不能批准新请求 |

两套监听共用一个活动槽。不能各有一个所有者。

## 升级与回退

Android 正式包 `applicationId` 保持 `com.clickpilot.mobile`。debug 继续使用后缀，不和正式包互相覆盖。本轮应用代码改动时 `versionCode` 必须大于 23。回退用更高 `versionCode` 的修复包，不靠卸载清数据。

Windows 正式候选使用独立的 ButtonPoint 安装身份：独立 AppId、安装目录、卸载项和单实例名。不覆盖 MoteDeck 的目录、配置、服务和快捷方式。现有 `build-candidate.ps1` 在私有树开头拒绝执行，本轮不删掉这个拒绝。候选安装器另走隔离入口，并在实现时把命令写回 [打包规则](../../../docs/development/packaging-and-release.md)。

Windows 未签名按现有政策可以交付，安装说明必须写明未签名。Android 生产签名材料不在仓库里。没有材料时不做一份新密钥代替，正式签名和同签覆盖升级记为待验。

公开仓 URL 未提供。下载、反馈和关于页在 URL 出现前保持内部说明，不写一个猜出来的地址。上游仓库链接只作为鸣谢保留。

## 恢复

- Android：用 `targets_schema1_backup` 可以看回迁移前三槽。修复包不得删除这份备份来让测试通过。
- Windows：升级前复制现有设备注册文件。新策略文件损坏时，准入回到 `accepting` 以外的安全默认：拒绝新控制并要求用户在界面恢复，不自动接收。
- 活动控制在进程重启后为空。用户需要重新选择。暂停接收在重启后仍然有效。
