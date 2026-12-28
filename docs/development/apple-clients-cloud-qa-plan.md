# ButtonPoint macOS + iOS 客户端全云端 QA 测试与验收计划

- **基线仓库与分支**：`cherwinyu/ButtonPoint` — 基线分支 `feat/apple-clients`（切自 PR #20 最新提交 `37413f3` / `0.8.122`），不触碰 `main` 与 PR #20。
- **核心硬约束**：**全云端开发与测试闭环、零占用本地电脑**。所有代码构建、单元测试、协议回环、皮肤校验、模拟器 UI 自动化与快照、产物与签名校验均在 GitHub Actions Apple Silicon 云端 runner（`xcode-27`）完成；真机仅保留 Phase 3 发布前最小 4 项物理不可替代抽检。
- **当前账号模式**：目前无 Apple Developer 账号（$99/年），Phase 0–2 统一执行**无开发者账号云端模式**（macOS 输出 ad-hoc 签名 `.app`/`.dmg`；iOS 执行 Simulator 测试与 `CODE_SIGNING_ALLOWED=NO` 真机架构编译校验），流水线中预留 Phase 3 正式签名/公证/TestFlight 环境变量开关。
- **证据与验收口径**：沿用 [测试与验收总则](testing.md)，每条结论必须区分「静态检查 / 单元测试 / 云端回环 / 模拟器测试 / 产物校验 / 真机抽检」，并附具体 commit SHA、运行命令、退出码及云端 CI 链接；严禁凭推断宣称通过。

---

## 一、Phase 0–3 云端 CI 硬门禁矩阵

所有子分支合入 `feat/apple-clients` 前，必须保证对应 Phase 的云端 CI 全部绿灯，且既有 `windows-rc003-ci.yml`、`linux-compatibility.yml`、`android-ci.yml` 零回归。

| 阶段 | 云端 Runner 与工作流 | 必须跑绿的硬门禁项 | 合并阻断条件（任一触发即阻断） |
| --- | --- | --- | --- |
| **Phase 0**<br>契约冻结与 CI 骨架 | `macos-ci.yml`<br>`ios-ci.yml`<br>（Apple Silicon `xcode-27`）+ 既有 CI | 1. 文档内相对链接、锚点与协议字段一致性检查<br>2. `Transport` / `InputBackend` / `AudioRouteBackend` 三层接口 Mock 单测可运行<br>3. `macos-ci.yml` 与 `ios-ci.yml` 骨架在无账号模式下完整跑绿<br>4. 既有 Windows / Linux / Android CI 零破坏 | 任一既有测试失败；三层接口存在强绑定真实硬件/TCC 导致无头 runner 无法导入或运行；CI 依赖本地环境 |
| **Phase 1**<br>macOS 桌面端 MVP | `macos-ci.yml`（`xcode-27`） | 1. macOS 后端 pytest 全量通过（Mock `CGEvent` / `AXUIElement` / BLE / Audio）<br>2. v1 协议 + LAN TLS Fail-closed 云端回环全量通过<br>3. 固定 PCM `streaming_v2` 语音账本回环通过<br>4. 日志脱敏自动扫描通过<br>5. `skin-spec` `macos` profile 校验与离屏渲染快照归档<br>6. PyInstaller `.app`/`.dmg` 无账号 ad-hoc 逐层签名与结构校验通过 | Fail-closed 任一用例未拒收；嵌套 `.dylib`/Framework 签名失败或存在宿主机绝对路径泄漏；日志出现密钥/音频/用户输入 |
| **Phase 2**<br>iOS 客户端 MVP | `ios-ci.yml`（`xcode-27`）+ 跨端回环 | 1. iOS Simulator `xcodebuild test`（XCTest 协议/状态机 + XCUITest 交互）全量通过<br>2. 真机 `arm64` 编译（`CODE_SIGNING_ALLOWED=NO`）零错误<br>3. 固定 PCM fixture `streaming_v2` 语音契约测试通过<br>4. `skin-spec` `ios` profile 校验通过（含 EVA 08 双主题与 fallback 计数）<br>5. UI Snapshot 视觉快照归档（多机型/浅深色/安全区/权限状态） | Simulator 测试失败或存在 `#if os(iOS)` 真机编译断点；底部 Dock/触控板侵入 Home Indicator 或边缘返回手势区；未收 `voice_ready` 前提前开麦 |
| **Phase 3**<br>最小真机抽检与发布 | 全量云端 CI + 正式签名公证开关 + 真机抽检记录 | 1. 接入 Apple Developer 账号后启用正式签名/公证/TestFlight 流水线跑绿<br>2. 最小 4 项真机物理抽检全部留存可复现证据<br>3. 升级/卸载/配置回滚恢复验证通过 | 公证 `notarytool`/`spctl` 失败；4 项真机抽检任一出现权限死锁、断连失控或误输入目标窗口 |

---

## 二、v1 协议与 LAN TLS Fail-closed 云端回环用例集

对齐 [Mobile Controller 协议规范](../../mobile-controller/docs/protocol.md) 及 Phase 0 新增的 LAN TLS/TCP + Bonjour 安全契约。以下用例在 `Transport` / `InputBackend` / `AudioRouteBackend` Mock 落地后，全部通过云端本地回环（Loopback）自动执行。

### 2.1 LAN TLS 强身份绑定与配对安全（替代 RFCOMM 蓝牙地址验身）

| 用例编号 | 测试场景 | 预期结果（Fail-closed） |
| --- | --- | --- |
| `TLS-01` | 桌面接收端默认冷启动状态 | 接收端默认关闭（disabled），不开放监听端口，不广播可用邀请 |
| `TLS-02` | 60 秒邀请窗口外发起连接 | 服务端直接返回 `denied` 并断开 TLS 连接，不创建会话 |
| `TLS-03` | 邀请窗口内使用错误一次性配对码 | 返回 `denied`，不持久化任何证书指纹，不递增授权代数 |
| `TLS-04` | 未 Pinning 证书或证书指纹不匹配 | 双向 TLS 校验失败即刻断连，绝不信任消息体内自报的设备 ID/地址 |
| `TLS-05` | 撤销已授权设备后使用旧证书重连 | 返回 `denied`，原有 `resume_token` 同步失效 |
| `TLS-06` | 已有活动会话时第二台设备尝试连接 | 维持单活动控制通道约束，拒绝并发抢占（或按协议明确拒收） |

### 2.2 帧格式、会话、序列号与 1.65s 接收租约

| 用例编号 | 测试场景 | 预期结果（Fail-closed） |
| --- | --- | --- |
| `WIRE-01` | 4 字节大端长度 `<2`、`>8192`、非法 UTF-8、非 JSON 对象、`v != 1` | 立即 fail-closed 断连，不触发任何键鼠或状态变更 |
| `WIRE-02` | `seq` 非从 `1` 起步、乱序、重复、跳号或携带旧 `session` | 立即拒收并终止会话，不执行后续输入 |
| `WIRE-03` | **1.65s 接收租约超时（空闲）** | 超过 1.65s 无合法帧/心跳时服务端自动关闭会话并释放按住状态（如 `drag`） |
| `WIRE-04` | **1.65s 接收租约超时（半包 / Incomplete Frame）** | 仅发送部分长度头或残缺 payload 超过 1.65s，必须触发租约超时断连，禁止无限挂起 |
| `WIRE-05` | 正常 `ping` / `pong` 保活 | 低于 1.65s 周期内续期成功，且不产生任何输入事件 |
| `WIRE-06` | `move` 越界（`abs(dx)>128` 或 `abs(dy)>128`）与 `scroll` 越界（`>8`） | 拒收越界帧并 fail-closed，Mock `InputBackend` 调用次数为 0 |
| `WIRE-07` | `action` 携带 `expected` 与服务端当前映射不一致 | 返回 `action_mapping_changed`，不触发任何输入 |
| `WIRE-08` | `config_update` `revision` 过期或尝试覆写受保护方向键 | 返回 `error/profile_conflict` 或拒收非白名单映射；客户端忽略 `<= base_revision` 的迟到回复 |

### 2.3 `resume_token` 失效矩阵与急停/断连恢复

| 用例编号 | 测试场景 | 预期结果（Fail-closed） |
| --- | --- | --- |
| `RSM-01` | `resume_token` 格式非法（非 64 位小写十六进制）或跨设备重放 | 返回 `denied` |
| `RSM-02` | Pause / Resume / Revoke / Reapproval / Emergency Stop 任一事件后用旧 token 重连 | 全部返回 `denied`；恢复代次（recovery generation）递增 |
| `RSM-03` | 合法 `resume_token` 重连成功 | 分配全新 `session`、`seq` 归零重建输入队列；**严禁重放断连前的移动、按键或录音** |
| `RSM-04` | 急停 Stop 触发时存在按住/拖拽/录音状态 | 立即释放所有输入与语音占用，后续旧会话帧一律拒收 |
| `RSM-05` | iOS 客户端切后台、锁屏、切换目标电脑、手动 Stop、缺少权限或收到显式 `denied` | 立即终止有限重试序列，不再后台轮询建连 |

### 2.4 `dirty_shutdown` 脏退出与配置回滚

| 用例编号 | 测试场景 | 预期结果 |
| --- | --- | --- |
| `DRT-01` | 正常启动接收端并完成已验证清理后退出 | 启动前落盘 `dirty_shutdown` 标记，正常关闭后清除；下次启动状态正常 |
| `DRT-02` | 模拟进程异常崩溃（未执行清理逻辑）后重启 | 检测到残留脏标记：接收端必须**保持关闭**，要求桌面用户手动重新启用且移动端重新手动连接（拒绝静默 `resume_token` 自动恢复） |
| `DRT-03` | 配置 schema 升级前备份与回滚 | 回滚到旧版配置时保留接收端关闭状态，并要求本地重新授权后才允许移动端控制 |

### 2.5 日志与诊断产物脱敏门禁（CI 自动扫描）

每次云端回环测试结束后，CI 自动对运行日志、崩溃转储与测试报告执行正则/字面量断言，以下敏感内容出现次数必须严格为 **0**：
- 原始 PCM / base64 音频帧内容
- `resume_token`、TLS 私钥、会话密钥、一次性配对码明文
- 真实设备蓝牙 MAC 地址
- 用户听写识别文本或输入框读取内容

---

## 三、固定 PCM `streaming_v2` 云端语音契约与账本校验标准

为实现零本地硬件依赖的云端语音回归，macOS 与 iOS 端均采用**固定 16 kHz mono PCM16 LE 样本夹具**（沿用仓库既有 Android `realtime-qa.pcm` 思路）在云端 CI 跑通全链路校验：

1. **能力协商与开麦门禁**：
   - 未声明 `capabilities.voice_streaming_v2=true` 或未收到回显 `mode="streaming_v2"` 的 `voice_ready` 前，客户端**严禁**进入音频采集/发帧状态；不支持的 mode 必须返回请求级错误，禁止静默降级为缓冲发送。
2. **帧元数据与预算校验**：
   - `voice_data` 必须包含整数 `frame_seq`、`sample_offset`、`sample_count`，均从 `0` 连续递增；`sample_count * 2 == len(decoded_pcm)`；允许尾帧短于 320 samples 但必须为偶数字节。
   - 严格执行 60 秒总样本上限及服务端 500 ms 实时输出预算上限。
3. **独立账本与 SHA-256 一致性**：
   - `voice_end` 必须携带 `frame_count`、`total_samples`、`source_cutoff_samples`、`pcm_sha256`（对增益/重采样前的原始 PCM16 LE 计算小写 SHA-256）。
   - 断言 `source_cutoff_samples == total_samples`，且三项计数与 `pcm_sha256` 必须与接收端独立账本完全一致；任何偏差必须判定失败并中止该请求。
4. **超时、取消与独占锁安全**：
   - `voice_end` 必须在 1,500 ms 发送截止期限内发出（250 ms watchdog 检查），超时则回收连接。
   - `voice_cancel` 在采集期、发送期及 `voice_end` 后的排空（draining）/清理期均必须立即生效，禁止尾音续播或整句重放；客户端在等待取消确认期间忽略迟到的普通成功回报。
   - 模拟按键/音频路由/写入器清理失败时，服务端必须保留语音独占所有权并返回 `voice_cleanup_unconfirmed`，断言新请求（手机或物理遥控器）均无法抢占该所有权。
5. **错误码全覆盖**：
   - 云端用例必须显式覆盖：`voice_mode_unavailable`、`voice_mode_unsupported`、`voice_request_reused`、`voice_sample_metadata`、`voice_sample_sequence`、`voice_sample_mismatch`、`voice_duplicate_end`、`voice_data_after_end`、`voice_source_end_missing`、`voice_playback_backlog`、`voice_playback_gap`、`voice_cleanup_unconfirmed`。

---

## 四、无 Apple Developer 账号阶段的云端产物校验规则（Phase 0–2）与 Phase 3 开关

### 4.1 Phase 0–2 无账号云端模式（默认启用）

- **macOS 产物校验（`macos-ci.yml`）**：
  1. **Bundle 结构完整性**：校验 `.app` 内 `Contents/Info.plist`（版本/Bundle ID/权限说明文案）、`Contents/MacOS` 可执行入口、`Contents/Frameworks`、`.icns` 与菜单栏单色 Template Icon 齐全，且 Release 配置不含调试 entitlement。
  2. **由内向外 ad-hoc 逐层签名**：先签所有嵌套 `.dylib` / `.so` / Qt Frameworks，再签主程序与外层 `.app`；CI 必跑 `codesign -vvv --deep --strict <App.app>` 退出码为 `0`。
  3. **动态库路径卫生检查**：对主二进制与关键 `.dylib` 运行 `otool -L`，断言无 `/Users/runner` 或宿主机绝对路径硬编码泄漏。
  4. **DMG 打包与挂载冒烟**：生成 `.dmg` 后在 runner 上执行 `hdiutil attach` → 校验内部 `.app` 签名完整 → `hdiutil detach` → 输出 SHA-256 校验和并归档 artifact。
  5. **无头启动与干净退出冒烟**：在 CI 中以测试/无头模式启动核心入口并验证配置读写与退出码正常，不触发未捕获异常。
- **iOS 产物校验（`ios-ci.yml`）**：
  1. **Simulator 全量测试**：在 `xcode-27` runner 上启动 iOS Simulator 执行 `xcodebuild test`（协议 Swift Package 单测 + SwiftUI 状态机 + XCUITest 交互）。
  2. **真机架构编译门禁**：执行 `xcodebuild build -destination 'generic/platform=iOS' CODE_SIGNING_ALLOWED=NO`，确保真机 `arm64` 条件编译路径与 `Network.framework` / 触感 / 音频 API 无编译断点。
  3. **皮肤与 UI Snapshot 归档**：执行 `skin-spec/skin-builder.py` 的 `macos` / `ios` profile 校验，并归档模拟器多尺寸（标准屏/大屏）、浅色/深色、默认皮肤/EVA 08、权限未授/已授状态及安全区避让截图供设计/QA 直接在 CI 产物中评审。

### 4.2 Phase 3 正式签名与公证开关（接入 Apple Developer 账号后启用）

当仓库配置 Developer ID 证书与 App Store Connect API Key Secrets 后，同一套工作流通过开关自动升级门禁，无需重写流水线：
- **macOS**：`codesign --options runtime --timestamp --sign "Developer ID Application: ..."` → `codesign -dvv` 断言存在 `Timestamp=` → 封装 `.dmg` 并签名 → `xcrun notarytool submit --wait`（返回 `Accepted`）→ `xcrun stapler staple` & `xcrun stapler validate` → `spctl -a -t exec -vvv` 通过 Gatekeeper 裁决。
- **iOS**：使用 App Store Connect API Key 自动拉取证书与 Profile → `xcodebuild archive` + `-exportArchive` 生成签名 `.ipa` → 校验上传 TestFlight 预检通过。

---

## 五、Phase 3 最小 4 项真机物理抽检清单

当 Phase 0–2 云端 CI 全部跑绿后，仅在正式发布前执行以下 4 项云端无头环境物理上无法替代的抽检，并按 [测试与验收总则](testing.md) 留存设备型号、系统版本、commit SHA 与实测记录：

1. **macOS TCC 权限引导与 `CGEventPost(kCGHIDEventTap)` 实效**：
   - 在未授权/重置 TCC 状态下验证「菜单栏 + 权限状态卡」渐进式引导，完整走通 macOS 27.3 的「输入监控」与「System & App Protection Override（`Privacy_Accessibility`）」授权及后台 `AXIsProcessTrusted()` 自动翻绿。
   - 在原生 AppKit 窗口（如 Finder/系统设置）与浏览器中实测移动、左/右键点击、滚轮、快捷键注入，确认真实光标与命中生效（无静默丢弃）。
2. **物理 RC003 蓝牙外设实机联调**：
   - 验证 CoreBluetooth / IOHIDManager 真实配对、方向键与功能键按下/释放成对触发、遥控器休眠/断连重连恢复，以及与手机端并发触发语音时的独占锁互斥。
3. **iOS 真机生命周期与局域网权限降级**：
   - 在真实 iPhone 上验证 Bonjour 局域网权限弹窗、拒绝局域网权限后通过扫码/手动地址降级连接；验证锁屏、切后台、切换 Wi-Fi 或来电打断后自动中止重连，且急停 Stop 立即生效。
4. **macOS 虚拟声卡（BlackHole）+ 外部输入法焦点切换打断**：
   - 验证完整语音听写链路（热键/按住、BlackHole 路由、结束与文字上屏分段记录）；在录音进行中主动切换前台应用或输入框焦点，确认 `AXUIElement` 焦点校验立即取消请求，**绝不向错误窗口误提交文字**。

---

## 六、Phase 0 QA 协作衔接清单

1. **本分支已完成（`feat/apple-clients-p0-qa`）**：冻结本云端测试与验收计划（`docs/development/apple-clients-cloud-qa-plan.md`），锁定 Phase 0–3 硬门禁与全部 Fail-closed / `streaming_v2` / 产物校验标准。
2. **待 `@button point 程序 Bot`（`feat/apple-clients-p0-core`）落地后立即跟进**：
   - 基于冻结的 `Transport` / `InputBackend` / `AudioRouteBackend` Mock 接口，补齐上述 `TLS-01..06`、`WIRE-01..08`、`RSM-01..05`、`DRT-01..03` 与日志脱敏的云端自动化回环测试套件。
   - 在 `macos-ci.yml` 与 `ios-ci.yml` 中接入固定 PCM `streaming_v2` 契约用例并验收双端云端 CI 绿灯。
