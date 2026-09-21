# 智能锁测试平台 AI 交接说明

2026-09-21：已删除机械臂及全流程自动化，保留纯协议测试；新增多人云端＋Windows 执行端模式，见 [部署与使用说明](CLOUD_DEPLOYMENT.md)。下文历史记录涉及的机械臂功能不再可用。

> 更新日期：2026-09-15。本文保存新对话继续开发所需的当前状态。未提交功能以工作区实际文件为准，已提交历史以 Git 和 `CHANGELOG.md` 为准；不要把旧对话全文继续传递。BLE 同锁并发最新状态见本页“当前基线”首项和 `docs/HANDOFF_BLE_PARALLEL_TESTS.md`，完整脱机说明见 `docs/BLE_OFFLINE.md`。

## 1. 新对话从这里开始

项目仓库：`E:\TEST\Feocey\TEST1\TEST\mqtt-protocol-automation`

ESP32 BLE 性能固件唯一源码：`E:\TEST\Feocey\TEST1\TEST\esp32_ble_perf_src`

两个目录不是同一个 Git 工作区：应用仓库独立位于 `mqtt-protocol-automation`；固件由父仓库 `E:\TEST\Feocey\TEST1\TEST` 跟踪。Codex 项目目录 `C:\Users\stepan\Documents\智能锁测试平台` 保存协作规则，不是应用源码目录；不得据此改错仓库。

建议给新对话的第一条消息：

```text
继续智能锁测试平台项目。
应用：E:\TEST\Feocey\TEST1\TEST\mqtt-protocol-automation
固件：E:\TEST\Feocey\TEST1\TEST\esp32_ble_perf_src
协作规则：C:\Users\stepan\Documents\智能锁测试平台\AGENTS.md
先完整阅读适用的 AGENTS.md、应用 docs/AI_HANDOFF.md、ARCHITECTURE.md 和 CHANGELOG.md，
再分别检查应用仓库与固件父仓库的 git status、当前分支和最近提交。
保留所有已有修改；用户于 2026-09-11 已授权将应用仓库全部有效改动提交并推送 master。不要操作真实设备或打包 EXE。
当前需求：让 ESP32-S3 脱离电脑独立执行蓝牙性能测试，不依赖电脑串口下发测试指令。
脱机首版已完成离线验证和固件构建，详见第 9 节与 docs/BLE_OFFLINE.md；
先了解用户试用反馈，未经明确授权不要烧录或运行真实设备。不要把已有功能重做一遍。
```

## 2. 当前基线

- 2026-09-15：真实三并发会话 `1A727F` 中 COM6、COM22 完成完整心跳和业务流量，COM3 第一次在认证后被锁主动断开，后续在订阅/服务发现阶段失败。根因是先准备完成的两路立即开始高频数据，干扰第三路仍在准备。应用与固件 `ESP32_BLE_1.1.15` 增加两阶段屏障：所有客户端仍同步建链，认证完成后等待，全部可用客户端再统一开始数据并从此计算持续时长；一路失败只释放屏障，不停止成功客户端。并发报告新增逐业务指令的发送/成功/失败、失败原因及平均/最长 RTT，HTML、Markdown、XLSX 均显示，不再只有心跳汇总。应用完整回归和服务状态以最新运行结果为准；固件已通过 32 项离线测试及 ESP-IDF 5.5.5 构建，ZIP 位于 `release/ESP32_BLE_1.1.15/ESP32_BLE_1.1.15.zip`，尚未烧录或实机验收。

- 2026-09-14：会话 `B6F45A` 证实并发固定先失败一块是 MTU 协商竞态：失败板卡连接和 9 dBm 回读均成功，锁端先协商 MTU 后本地调用返回 `BLE_HS_EALREADY`（code=2）。应用端重试条件已修正；固件 `ESP32_BLE_1.1.10` 接受对端 MTU 完成和 EALREADY，源码测试与 IDF 5.5.5 构建通过，未烧录。实时输出更新、任务切换及恢复后自动滚至底部。应用回归 `850 passed, 26 skipped`。

- 2026-09-11 后续修复：两类汇总将连接时长/RTT 合成单列耗时，行内标明含义；并行任务支持删除终态记录。COM3 初始连接失败、COM5 正常运行的真实报告已核查，工具针对首次扫描/连接失败最多补试两次，等待失败终态并使用新 ID，失败证据保留并纳入判定。全回归 `850 passed, 26 skipped`，服务已重启；未自动实测门锁。

- 2026-09-11 最新修复：串口二次主动握手确认命令接收就绪，同锁并发所有板卡就绪后一起发 run；修复长运行日志撑开左侧网格并覆盖右侧配置。两类 XLSX 汇总显示默认网格线，连接时长和唯一通用 RTT 列相邻，保留不同业务指标。完整离线回归 `845 passed, 26 skipped`，29 个前端模块语法及任务恢复检查通过；真实设备未自动重测。用户已授权提交全部有效改动并推送应用仓库 master，覆盖此前暂不上传限制。

- 2026-09-11：左侧新增“报告汇总”工作区，可混选 2～50 个电脑侧 BLE/WiFi 性能 JSON 和 ESP32 BLE JSONL，输出 XLSX/HTML/Markdown/JSON，并可选择是否包含详细数据。支持 BLE/WiFi 单设备、多设备和 WiFi 综合报告；XLSX 根据测试项动态列出连接时长、RTT、时延、吞吐、抖动等指标。输入递归清除密钥、密码和令牌，多格式在临时目录全部生成成功后才发布。该功能专项回归 `833 passed, 26 skipped`，并以现有 8 MB BLE 压力报告加合成 WiFi Ping 数据实际生成 XLSX；前端语法、桌面和 375×812 窄屏只读布局检查通过。未操作设备；新增接口已随当前 PID `36628` 服务重启加载。

- 2026-09-11：BLE 性能不同测试类型并行第一版已在工作区实现。一个页面通过任务列表管理不同 ESP32、COM 口和目标锁的独立会话；后端按端口保存串口连接，并以统一租约隔离单设备、多设备和同锁多客户端入口。相同 COM 或相同目标拒绝，终态只释放本任务。页面任务轻状态保存在当前标签页，不保存认证密钥和完整报告。同锁多客户端并发会一次同时启动全部已选 ESP32，只执行一个并发阶段；运行器显示客户端数和预计剩余时间，ESP32 错误立即结束，全部线程共用截止时间，超时关闭串口。停止操作在工作线程清理完成后才释放资源租约。页面左右区域改为独立纵向列，消除了任务卡撑高网格行产生的标签下方留白。完整离线回归 `840 passed, 26 skipped`，全部 29 个 `web/*.mjs` 语法和 `git diff --check` 通过；桌面与 390×844 窄屏布局实测通过。服务 PID `36628`，主页及新前端 HTTP 200；未自动重新开始硬件测试。

- 2026-09-11：离线报告弹窗多选 `.bleperf.jsonl` 时同步生成总 XLSX，按用户调整后的汇总表样式输出；设备 SN、连接时长、RTT、RSSI 和断链列根据实际设备数、测试类型及数据动态出现，前端提供“下载总 XLSX”。
- 2026-09-11：蓝牙和 WiFi 性能报告的 HTML、Markdown、JSON 文件名统一包含填写的测试场景，覆盖单设备、多设备和 WiFi 综合报告；保留时间戳、离线 BLE 批次/设备防重名规则，并过滤 Windows 文件名非法字符。
- 2026-09-11：BLE 协议自动化的广播间隔修改改为最小/最大毫秒值动态输入、`uint16` 小端组包和动态回查，仅选中用例时显示并随页面草稿保存。固件 `ESP32_BLE_1.1.9` 在 `stress`/`parameterSweep` 中依据实际广播厂家型号识别 K004（`0x0003`），只查询设备信息，不发送权限写入、开锁或关锁；每个并行上下文独立保存识别结果。未连接或烧录设备。
  - 验证：应用 `810 passed, 26 skipped`，固件 `24 passed`；JS 语法和两个仓库 `git diff --check` 通过。已用 ESP-IDF 5.5.5 在独立 `build_offline_v119` 目录完成构建，并生成 `release/ESP32_BLE_1.1.9/ESP32_BLE_1.1.9.zip`，未打包 EXE、未烧录设备。电脑服务已重启为 PID 43280，主页 HTTP 200。

- 2026-09-10：固件 1.1.8 修复连接超时与取消双重所有者，改为工作任务超时后单次取消并等终态；计时/循环测试不再连续失败 5 次即提前结束。真实控制器无法清理仍停止并阻止新批次，补充具体停止原因。需用户更新固件，未烧录。实际射频/取消回调时序待用户实测；不能把离线测试当作硬件验收。
  - 验证：固件 22 项通过（含抽取生产 C 函数的取消延迟/超时、连续失败后继续、全失败和停止模拟）；应用 816 passed, 1 skipped。独立 `build_offline_v118` 构建通过，ZIP 位于固件 `release/ESP32_BLE_1.1.8/ESP32_BLE_1.1.8.zip`，未打包 EXE、未操作设备。仅凭旧记录的空 stopReason 不能证明实机根因已消失，需用户复测。

- 2026-09-10：离线报告弹窗支持多选 JSONL 生成多场景总报告（HTML/MD/JSON）。新增 `automation/ble_scenario_report.py`，复用原解析、判定和报告详情；兼容 v1/v2 混选，限制 2～50 份、合计 16 MiB，拒绝重复 ID。单选入口兼容。仅应用修改，无需更新固件；本轮未重启用户后台，需保存结果并获授权后重启加载。桌面布局使用隔离合成数据检查，未连接真实设备。

- 2026-09-10：报告 `_report_scalar` 对字符串保持原样，修复 SN 前导零丢失（000004→4）及长数字/科学计数形式标识；BLE 单/多设备和 Wi-Fi 多设备共用修复。此修改需重启后台后重新生成报告，未修改固件或已有报告。
- 最新目录调整：在删除 advanced.config 后，用户又删除 advanced.permission/report/idempotency 及密码目标容量输入。四个 MQTT 高级组均不再列出或执行，旧请求拒绝；仅保留 BLE 高级组，普通 MQTT 测试与历史报告不变。前端容量字段及提交参数已移除；后台需保存旧结果后重启，本文较早的高级 MQTT 能力描述不再适用。
- 最新目录调整：用户要求删除“配置异常值未改写闭环”，已移除 MQTT `advanced.config` 目录/排序/能力映射、单项执行路由及旧批次调用；普通配置异常单项与 BLE 测试保留。底层配置校验辅助实现及离线测试保留，不再作为可执行测试组。尚未重启后台，保存旧结果后重启并刷新目录生效；历史报告不修改。
- 最新报告修正：`_threshold_sections` 统一从 BLE HTML/MD 阈值表过滤功率验证、脱机完整性、批次完整性检查，JSON 和最终判定不变；连接计时单台 2 行、两台 4 行。已覆盖正常、功率失败、停止、存储异常及总/子报告。此修改尚未重启现有后台；需保存当前结果后重启，并用原 JSONL 重新生成报告，旧报告不会自动改写。
- 2026-09-09 13:39 最新服务状态：用户反馈离线报告 `Failed to fetch`，确认 8765 无监听、HTTP 连接被拒绝；已启动本仓库源码后台（本次 PID 36024，仅为快照）。使用明确标注的合成 JSONL 实际生成报告及访问 HTML 均 HTTP 200，未连接设备。前端断连改为明确服务/地址/网络提示，保留文件和手动重试；应用回归 `793 passed, 1 skipped`。此状态优先于下文历史“尚未启动/重启”记录，后续操作仍需重新核对进程，不能按旧 PID 操作。
- 应用当前分支：`master`；HEAD：`752ce02 fix: unify shared BLE dropdown controls`。
- 应用此前提交：`b2c05a6 chore: exclude runtime log from frozen branch`、`9dba2a5 fix: port protocol automation fixes from release`。连接功率及第 8 节列出的多项修改仍未提交，不能仅凭 HEAD 判断功能是否存在。
- 固件父仓库当前分支：`main`；HEAD：`6cc327d feat(firmware): support full ESP32-S3 BLE power range`。`ESP32_BLE_1.0.10` 的连接功率修改仍在工作区，尚未提交。
- 最近完整离线测试：应用 `793 passed, 1 skipped`；固件 `21 passed`（2026-09-09，1.1.7）。真实锁、真实 Broker、射频校准和机械臂不属于该结果。固件测试包含源码约束、手机页 JS 模拟、原 C 按键状态机和实际生产 GAP/GATT 回调提取后的 MSVC 主机执行，不代表硬件验证。
- `node --check web/performance.mjs`、`node --check web/ble-multi-device.mjs` 与 `git diff --check` 已通过；已在现有 Chrome 的临时标签只读确认功率控件为整数输入、范围 -24～20，并关闭临时标签，未启动测试。
- 本地面板：`http://127.0.0.1:8765/`；本次文档核对 HTTP 200，监听 PID 为 `35956`，进程创建时间为 2026-09-08 11:32:51。该进程早于连接功率修改完成，不能认定已加载新后端。PID 只是快照，后续操作前重新核对。
- 新功率功能完成后未重启服务、未刷新用户原测试标签；原标签有已完成结果，优先让用户保存报告，不能为交接擅自清空、刷新、停止服务或中断测试。
- 启动命令：`python mqtt_visual_runner.py`。
- 完整回归：`python -m pytest -q`。
- 统一质量检查：`.\scripts\check_quality.ps1`。
- 便携 EXE：只在用户明确要求时运行 `.\scripts\build_portable_exe.ps1`；普通修改不要重新打包。

## 3. 代码与数据位置

| 范围 | 位置 |
| --- | --- |
| HTTP 服务入口与路由组装 | `mqtt_visual_runner.py` |
| MQTT 协议构造与校验 | `mqtt_protocol.py` |
| BLE 帧、TLV、BCC 与解析 | `ble_protocol.py` |
| 后端会话、用例、性能和报告 | `automation/` |
| 页面结构、样式与前端流程 | `web/` |
| 离线及集成测试 | `tests/` |
| 公共默认配置 | `config/default.json` |
| 本机私密覆盖 | `config/local.json`（Git 忽略） |
| 自定义 MQTT/BLE 用例 | `config/custom_cases.json` |
| 已发布型号能力 | `profiles/device_profiles.json` |
| 测试报告 | `reports/` |
| 服务日志 | `logs/service/service.log`，10 MB 轮转、保留 5 份 |
| 内嵌 Mosquitto 与追踪插件 | `runtime/mosquitto/`、`automation/embedded_mqtt_broker.py` |
| ESP32 固件发布包 | `..\esp32_ble_perf_src\release\` |

模块边界和修改路由见 `ARCHITECTURE.md`。不要把协议定义、报告模板或用例目录重新堆回 `mqtt_visual_runner.py` / `web/app.js`。

## 4. 必须分清的三条 BLE 链路

1. **BLE 协议自动化**：使用 Windows 电脑蓝牙和 `BleakClient`，执行扫描、GATT 连接、认证、Notify 和协议用例。
2. **WiFi 性能、BLE/MQTT 一致性中的 BLE 连接**：复用平台的电脑 BLE 共享连接、SN 直连和认证参数；主要用于设备配置回查或获取锁端 WiFi RSSI。
3. **蓝牙性能**：不使用电脑蓝牙，平台通过 USB 串口控制 ESP32-S3 NimBLE Central；多锁并行时一把锁绑定一块 ESP32，最多 5 台。

因此，电脑 BLE 的认证超时与 ESP32 蓝牙性能不是同一传输问题，排查时不可混用日志或修复路径。

## 5. 当前主要能力与协议约束

- 左侧主要页面包含 MQTT 协议自动化、BLE 协议自动化、BLE/MQTT 一致性、WiFi 性能、蓝牙性能、型号管理和内嵌 MQTT Broker。
- MQTT 消息 `serialNo` 固定为 **10 位小写十六进制字符**；请求和回复按 `serialNo + UUID + cmd` 关联，并兼容历史前缀。
- MQTT 协议自动化型号只显示并接受 `001/002`；BLE 广播识别仍保留 `K004/004_FP` Profile，不要从共享 Profile 数据中删除。
- BLE 协议自动化的内置目录按型号隔离：002 恢复现有完整协议目录与内部回查；其他型号使用精简目录：仅设备状态、绑定状态、蓝牙 MAC、设备版本、SN/声音/键盘/广播间隔/防拆报警/设备密钥查询，声音/键盘/广播间隔/防拆报警修改，指纹权限查询、蓝牙固件升级、设备绑定/解绑和 APP 绑定/解绑。设备间绑定仅 001/004/004_FP 支持；APP 绑定全部现有型号支持，查询按用户短帧识别未绑定，不能泛化所有 FF 为成功。内置 SN、设备密钥用例仅查询；已删除的旧固定用例仍拒绝。API 下发目录并附 supportedModels，前端按型号过滤，后端按实际 session 广播型号确定可执行集合，不信任请求 modelId。2026-09-19 按用户要求恢复 BLE 自定义用例：后台只允许已保存、未隐藏且与目录中请求/步骤匹配的命令，并使用保存的能力要求和实际连接型号做门禁。
- MQTT 与 BLE 均支持平台目录持久化的手动自定义用例；新增用例默认不加入全流程、不默认标记危险。
- MQTT 性能包含消息堵塞、业务并发、WiFi 稳定性和内嵌 Mosquitto 链路追踪；内嵌 Broker 本质上是可供锁连接的真实 Broker。WiFi 稳定性不持续 Ping，保持 MQTT 订阅监控锁端连接事件，启动时及后续随机探测间隔只发送 `getConfig` 并校验回复。
- WiFi 性能支持最多 50 台锁同步并行；多设备开关明确区分单设备/多设备，关闭时配置按钮不可点击、不弹窗。弹窗只保存设备信息，右上角关闭放弃草稿，右下角“保存”才提交；实际运行由当前测试项的“开始”触发。每台只填写一个“设备 SN / UUID”，并由后端作为 MQTT UUID 使用。电脑、AP、Broker 与网络资源会共享，页面和报告必须提示多设备测试可能影响结果。多锁模式不绑定逐锁 BLE RSSI。
- 蓝牙性能支持最多 5 台锁、5 块 ESP32；多设备开关、配置和启动职责与 WiFi 一致，认证密钥不保存。连续压力为收到完整 Notify 应答后立即发送下一条，指令组合中开锁与落锁之间会穿插安全查询。同锁客户端并发测试中，004 最多 2 块独立 ESP32，其他设备最多 3 块，不要与 5 把锁的多设备并行混淆。
- WiFi/BLE 多设备报告必须包含全部设备汇总与对比，不能只导出最后一台。BLE 时长测试保留每轮详情及最低/平均/峰值连接时长；报告“阈值”应为配置的判定阈值，不是“通过”文本。
- BLE 链路参数组合压力测试遍历 MTU `23/64/128/256/512` 与连接间隔 `20/50/100/200 ms` 共 20 组。
- ESP32-S3 连接发射功率允许输入 `-24～+20 dBm` 整数，默认 `+9`，由固件映射到硬件档位；控制器还有 3 dB 量化限制（例如 +20 可能回读 +18）。固件源码版本 `ESP32_BLE_1.0.10`；每次连接建立后、认证前按连接句柄设置并回读，重连重新应用。主机要求 hello 的 `capabilities.connectionTxPower=true`，旧固件必须升级；设置/回读失败不能判通过。页面和报告分别记录请求、回读和验证状态，不把请求值冒充实测发射功率。
- BLE 弱信号测试降低的是 ESP32→门锁方向；页面 RSSI 为门锁→ESP32。此功能不调整扫描/建链前的功率，不代表双向射频衰减或 iPhone 等效信号。未连接真实门锁验证，不能将离线通过视为射频校准完成。
- ESP32 固件构建发布默认输出 ZIP；烧录工具独立于固件包，除非用户明确要求，不要因新固件重复打包烧录工具。

## 6. 最近完成：ESP32-S3 连接功率（待部署与真机验证）

### 已实现范围

- 页面固定档位下拉改为整数输入；单设备、多锁并行、同锁多客户端统一校验和下发请求。输入变化仅影响下次测试，不是运行中实时调节。
- 固件使用 `esp_ble_tx_power_set_enhanced(...CONN, connHandle, ...)` 和对应 getter；每次连接建立后、认证前应用，重连重新设置。任一次设置/回读失败被会话锁存，不能被后续成功覆盖；最终结果及 LED 不报假成功。
- 主机通过 hello 能力字段拦截旧固件；`tx-power` 事件记录 `scope=connection`、`requestedTxPowerDbm`、`actualTxPowerDbm`、`success`、`connHandle`。汇总包含 `txPowerVerified`；无有效回读不能伪造 actual，异常中断仍保留已有功率事件。
- 请求与回读继续保留在原始 JSON 和内部判定；最新 HTML/Markdown 已按用户要求删除功率展示与 RSSI 方向说明。数值是控制器回读，不是射频仪器实测。
- 用户已确认要调的是 ESP32 发射功率，不是目标 RSSI；已说明 +40/-40 dBm 不在芯片可配置范围内。不得仅放宽 UI/API 范围来宣称硬件支持，也没有经校准的 iPhone 17 Pro Max 等效功率。

主要修改位置：

| 范围 | 文件 |
| --- | --- |
| 请求校验、旧固件门禁、串口会话 | `automation/ble_performance_runtime.py` |
| 多锁与同锁并发 | `automation/ble_multi_device_runtime.py`、`automation/ble_concurrency_runtime.py` |
| 汇总、功率验证及导出 | `automation/performance_reporting.py` |
| 输入与实时反馈 | `web/performance.mjs`、`web/ble-multi-device.mjs` |
| 离线回归 | `tests/test_ble_connection_power.py`、`tests/test_performance_runtime.py`、`tests/test_ble_multi_device_runtime.py` |
| 固件实现及协议 | 固件目录 `main/main.c`、`UART_PROTOCOL.md` |

### 固件构建与发布包

- ESP-IDF：`C:\Espressif\frameworks\esp-idf-v5.5.5`；目标 `esp32s3`，独立构建目录 `build_txpower`。
- 构建命令（已初始化 ESP-IDF 环境）：`idf.py -B build_txpower build`；已成功。
- 打包命令（固件目录）：`.\tools\build_release.ps1 -Version ESP32_BLE_1.0.10 -BuildDirectory build_txpower`。未加 `-BuildFlasher`，未打包新的烧录器或平台 EXE。
- 发布包：`E:\TEST\Feocey\TEST1\TEST\esp32_ble_perf_src\release\ESP32_BLE_1.0.10\ESP32_BLE_1.0.10.zip`。
- ZIP 大小：369658 字节；SHA256：`16EBD0C23109709635C0B77EC0A7EDB0C1993D0D29FBC007E4E5B39DEE053E6F`。
- 最新源码、bin、ZIP 的写入时间依次为 2026-09-08 12:09:48、12:10:27、12:10:28（本机时间）。本次交接只核对文件，未重新构建。
- 范围/量化依据：本地 ESP-IDF `components/bt/include/esp32c3/include/esp_bt.h` 同时覆盖 S3；官方说明 [ESP32-C3/S3 Controller TX Power](https://docs.espressif.com/projects/esp-idf/en/stable/esp32c3/api-reference/bluetooth/controller_vhci.html)。

### 尚未完成的验证

- 未烧录 1.0.10、未连接真实门锁执行新功率测试，也未做射频测量。不要把源码版本当作板上版本。
- 需在用户保存当前报告、确认可以中断后，重新核对并重启正确的应用服务、刷新页面；烧录和门锁运行必须另有明确的目标/动作授权。
- 后续实测应覆盖旧固件拒绝、不同请求值的回读、每次重连重新设置、低功率下认证/回复/断链表现，以及多设备报告。扫描/建链前功率不在这次功能范围内。
- 旧交接中关于 2026-08-20 MQTT 高级流程和电脑 BLE 认证的记录已属于历史，查 Git/`CHANGELOG.md`；本次未重测，不作为当前待办自动执行。

## 7. 固定开发与安全规则

- 用户举出的页面、字段或用例通常是同类问题的例子。修改前检查全部匹配的 UI、前端、后端、配置、报告、测试和文档；业务含义不同的例外要明确说明。
- 优先复用公共连接参数、校验、会话和报告组件；不要为每个页面复制一套近似逻辑。
- 以用户提供的项目协作规则为准：当前主代理使用用户选定模型，默认直接完成小任务；只有至少两个有实质工作量、边界清楚、文件不重叠且并行确实省时的工作流才用 Luna low 子代理，最多 3 个。
- 用户可见功能修改更新 `CHANGELOG.md`，执行相关窄测试和 `python -m pytest -q`。用户于 2026-09-11 已授权将应用仓库全部有效未提交改动提交并推送 `master`；临时报告、Office 锁文件、凭据和本地配置仍不上传。此授权不包含固件父仓库。
- 服务重启前核对路径、监听进程、正在执行的测试及结果保存情况，不按文档中的旧 PID 直接杀进程。本次仅更新交接文档，无需重启；不要在用户未要求时打包 EXE。
- 当前工作在应用 `master` 和固件父仓库 `main`；不要混同两个分支名，不改封存的 release 目录或将其恢复成 master。保留 master 的全流程和机械臂相关功能。
- 不得在代码、日志、报告、命令或回复中泄露 MQTT 密码、BLE 认证密钥、Token 或生产负载秘密。
- 固件升级、设备重启/重置、权限清空、开锁和落锁属于危险真机操作；必须获得用户对具体目标和具体动作的明确授权。
- 离线测试通过不能表述为真实硬件验证通过；真实 Broker 测试继续使用 `integration` 标记并在未配置时跳过。

## 8. 当前工作区保护清单

2026-09-08 核对时，以下为已有修改（包含用户历史工作和本轮连接功率实现），不是新对话可丢弃的临时内容。该清单是快照，后续以两个仓库实时 `git status --short` 为准。

应用仓库已修改：

- 文档：`CHANGELOG.md`、`README.md`、`docs/AI_HANDOFF.md`、`智能锁测试平台使用手册.md`。
- 后端：`automation/ble_concurrency_runtime.py`、`automation/ble_multi_device_runtime.py`、`automation/ble_performance_runtime.py`、`automation/performance_reporting.py`、`automation/performance_runtime.py`、`automation/wifi_multi_device_runtime.py`。
- 测试：`tests/test_ble_multi_device_runtime.py`、`tests/test_performance_runtime.py`、`tests/test_performance_summary.py`、`tests/test_visual_presets.py`、`tests/test_wifi_multi_device_runtime.py`。
- 前端：`web/ble-multi-device.mjs`、`web/index.html`、`web/performance-summary.mjs`、`web/performance.mjs`、`web/styles.css`、`web/wifi-multi-device.mjs`、`web/wifi-performance-dialogs.mjs`。
- 未跟踪：`tests/test_ble_connection_power.py`（新功率回归测试，必须保留）、`docs/~$锁性能测试项目说明（简版）.docx`（Word 临时锁文件，不擅自删除或提交）。

固件父仓库中，`esp32_ble_perf_src/` 范围内已修改：

- `README.md`、`UART_PROTOCOL.md`、`main/main.c`、`tests/test_continuous_stress_source.py`、`tools/build_release.ps1`。
- 未跟踪：`.serena/`。发布 ZIP/构建目录可能被 Git 忽略，不能仅用 Git 状态判断是否存在；不要清理或覆盖旧 release。

以上为脱机首版前已有的工作区修改；本轮新增范围见第 9 节。没有提交、推送、重启服务或操作硬件。其他文件的完整 diff 必须保留；切勿用重置、检出覆盖或清理命令消除“脏工作区”。

## 9. ESP32 脱机首版：已实现，待用户实机试用

用户已批准“先做一版”。确定方案：手机网页配置/启动；密钥一次输入后断电复用；BOOT 长按 3 秒停止并有灯光反馈；测试时 Wi-Fi 关闭，结束恢复；手机手动下载 JSONL 并转到电脑任意文件夹，平台导入后沿用原报告；手动删除、不自动清理。串口启动不落本地数据，按启动入口而非 USB 插线判定模式。

本轮实现：

- 固件 `ESP32_BLE_1.1.3`：嵌入手机页、NVS 配置/密钥、SPIFFS 有界异步记录、文件下载/删除、容量门禁/写入失败停止、BOOT 状态灯；支持既有五种测试。写业务模式网页每次确认；串口接口保持兼容。 热点名称/密码均为 `ESP32-BLE`，AP/网关为 `192.168.1.1`；无草稿/无保存密钥时预填默认测试密钥；输入框明文，已存板上密钥仍不回传。按测试类型展示有效参数/阈值，隐藏字段不校验/提交。sessionStorage 保存当前标签页草稿（含输入密钥），按 deviceId 隔离，刷新/暂时离线不清空或被旧配置覆盖；关闭标签页可能丢失。业务授权不保存，清除密钥同步清空当前草稿密钥。读取状态前禁止启动。
- 应用：`automation/ble_offline_import.py` + `POST /api/performance/ble/import`；`web/ble-offline-import.mjs` 独立文件导入状态；复用性能报告出口。中断/丢事件不能判通过，不会覆盖已有串口页面记录。 脱机报告命名为场景名＋时间＋随机标识，中文 URL 编解码已处理；手机原始下载名为场景名＋记录 ID，板内路径仍为原 ID。场景来自记录自身，非法文件名字符替换，长名称截短；其他报告命名不变。
- 文档/试用：`docs/BLE_OFFLINE.md` 为完整手册；`docs/examples/offline-demo.bleperf.jsonl` 为合成数据。已生成演示报告 `reports/ble_performance_20260908_163304.html` 与同名 MD/JSON，不代表实机成绩。
- 已验证：应用完整离线测试 `761 passed, 1 skipped`（清空子进程 MQTT_HOST，未连接 Broker）；固件 `18 passed`（源码约束与手机 JS 模拟，不是实机）；新增 JS 语法和两库 diff 检查通过。ESP-IDF 5.5.5 实际构建通过，应用 BIN 大小 `0x114d00`。
- ZIP：固件目录 `release/ESP32_BLE_1.1.3/ESP32_BLE_1.1.3.zip`。SHA256：`53A45A83392880A1A40549EB00AE632C8E5B62AF3D84E5BF24A1609D3F3B9A4E`。只打包 ZIP，未烧录、未打包 EXE。

限制：NVS 未加密、热点密码固定 `ESP32-BLE`，只适合隔离测试环境。没有 eFuse 或硬件安全变更。SPIFFS 使用 70% 容量再留 256 KiB，最多 100 文件，缺少新增 64 KiB 空间时拒绝启动；损坏分区不自动格式化。Flash 写入本身仍可能影响 BLE 计时/吞吐，需与串口模式实测比较，不能声称零干扰。手机时间不是可信 RTC。

后续：先让用户保存旧页面测试结果并正常重启源码服务，新接口才加载；本轮没有重启现有服务或刷新用户原测试标签。实机验证见手册清单，必须另行明确设备及授权。不要直接操作真实门锁或烧录板卡。

两库均有大量前置未提交修改，且本轮依赖此前连接功率修改；全部保留，未将它们混入一个新提交，未推送 GitHub。后续提交前按来源检查 diff，不要 blanket add/commit 或 reset/clean。

构建环境：`C:\Espressif\frameworks\esp-idf-v5.5.5`、Python `C:\Espressif\python_env\idf5.5_py3.14_env\Scripts\python.exe`；PATH 需含 `C:\Espressif\tools\xtensa-esp-elf\esp-14.2.0_20260121\xtensa-esp-elf\bin`、CMake 3.30.2、Ninja 1.12.1。命令 `idf.py -B build_offline_v1 -D SDKCONFIG=sdkconfig.offline -D IDF_TARGET=esp32s3 build`，该配置为生成文件已忽略；配置来源为 `sdkconfig.defaults`。不要复用旧目录打包而给它标新版本。

## 10. 维护规则

重要功能、架构边界、当前阻塞项或验证基线变化后，更新本文对应段落；不要把逐次修复历史追加进来。历史继续写入 `CHANGELOG.md`，实现细节由 Git 提交保存。

## 10. 最新：离线报告弹窗 / BOOT，ESP32_BLE_1.1.4

- 用户要求：删除串口设置下的独立导入卡片，将“离线报告生成”放在“导出报告”左侧；选文件一次生成，不要独立“导入结果”。已在六个蓝牙性能页统一入口，报告按钮区右侧预留 24px；Wi-Fi/MQTT 导出不改。采用原生 dialog，键盘焦点/关闭恢复、窄屏、生成防重入和错误重试有检查，关闭重开保留本页选文件/链接。
- `POST /api/performance/ble/offline-report` 直接校验 JSONL、调用原报告管线并返回链接/判定；不创建硬件会话、不改串口记录。旧 `/api/performance/ble/import` 保持兼容；两个文件入口均有 HTTP 长度限制。文件仍按场景命名，停止/中断不判通过。
- “接口不存在”已用空请求只读诊断确认：原 8765 的旧 Python 进程未加载新路由，而静态文件已更新。界面现提示先保存旧报告、待测试结束后正常重启源码服务；仅刷新网页无效。未重启或刷新用户原服务/标签，旧 EXE 未打包。
- BOOT：原代码检查了 GPIO0，但按键任务创建/GPIO 初始化错误未处理，且采样阻塞于运行锁、LED 刷新与 BLE 停止调用；这是源码隐患，不是该真实板卡根因的最终证明。新代码每 20ms 独立采样、以非阻塞运行锁投递停止信号，LED 任务单独刷新；任务在 Wi-Fi 分配前创建并检查失败。完成结果前锁存停止，结果形成后不改写；按住跨测试边界需松开重按。
- 空闲 BOOT 青闪→3秒青常亮，松开恢复旧灯；运行中黄闪计时→接受停止红闪，收尾后红常亮。手机刷新状态显示 version/buttonReady/buttonGpio/buttonPressed/buttonHeldMs/buttonStopCount。主机 C 状态机测试覆盖3秒边界、短按、锁忙重试、保持按住、跨测试与空闲；没有操作板卡。
- 验证：应用 769 passed, 1 skipped；固件 19 passed；ESP-IDF 5.5.5 构建成功，BIN 0x115280。隔离 Chrome + 临时 loopback 服务禁用设备 API，使用合成文件实际一次生成并检查4个报告链接 HTTP 200；桌面/375px 弹窗无横向溢出。临时报告仅在系统 Temp 内，不替代真实成绩。
- 新包 `release/ESP32_BLE_1.1.4/ESP32_BLE_1.1.4.zip`，SHA256 `B5FD945B52BF17E1F44494DCA35CF863F653C032DDFC4AFD84BA08A57F57E886`；已核对 ZIP 内 BIN 与本次构建一致。保留旧包，未烧录、未打包 EXE、未推送。两库原有未提交工作全部保留，本轮仍未混合提交。
- 下次优先处理用户实机反馈：核对手机显示板上实际固件1.1.4及空闲按键诊断，不将电脑源码版本当作板上版本；需真机操作时另行授权。用户流程详见 `docs/BLE_OFFLINE.md`。

## 11. 最新：默认认证密钥恢复，ESP32_BLE_1.1.5

- 用户反馈默认认证密钥消失。根因：手机页在板上已有密钥时故意清空输入框，同时清除密钥会把空值保存到 sessionStorage；这与用户要求的默认密钥明文填写不一致。
- 修复：状态接口只增加 `defaultKeySaved` 布尔值。若板上保存值为默认测试密钥，页面继续明文显示默认值；没有板上密钥或清除密钥后也恢复默认值和当前标签页草稿。若板上是其他自定义密钥，不回传原文，页面无草稿时留空复用。电脑蓝牙性能页原默认值未丢失，无需修改。
- 验证：固件完整离线测试 `19 passed`；ESP-IDF 5.5.5 构建成功，BIN `0x115430`；ZIP 内 BIN 与构建产物一致。未连接、烧录或控制设备。
- 新包：`release/ESP32_BLE_1.1.5/ESP32_BLE_1.1.5.zip`，SHA256 `07AEDE735BA02DAAF063D97C86E2765C788A9D56152EA64F220DF69F0437367F`。保留 1.1.4 及更早发布包，未打包 EXE、未提交或推送。

## 12. 当前交付：脱机多设备与报告精简，ESP32_BLE_1.1.7

- 用户偏好：功能说明不要常驻页面；必要信息使用短提示。电脑端功率提示保留 `-24～+20 dBm（默认 +9）`，所有性能参数标签顶部对齐，带提示字段不再挤乱同排输入框。
- ESP32 脱机页删除或压短教程式文案；保留运行状态、存储用量、指示灯短提示、危险业务警告和删除确认。默认认证密钥仍明文填写，表单草稿和按类型显示逻辑不变。
- 手机页每行一个 SN、最多 3 台，共用配置和密钥。固件独立 device_ctx/连接/回调/缓冲/任务；仅扫描、建链和 MTU 协商协调，等待协调锁不计入连接样本。单板共享射频、CPU 和 Flash，不等同于一锁一板。BOOT 停止整批；连接取消/断开未确认或控制器重置时禁止新批次，须用户重启。
- 单设备仍 v1，多设备保存一个 v2 JSONL；全局 eventIndex，设备事件带 deviceIndex/target、最终 device-result，整批最后 result。应用按设备复用旧统计/判定，生成总报告与逐 SN 子报告；缺失事件/终态不能通过，倒序/重复/串台拒绝。串口仍单设备不落盘。
- HTML/MD 删除脱机 ESP32 来源/固件版本/Wi-Fi/记录状态/功率、RSSI 方向说明，同类单设备/多设备/同锁并发报告一致精简；JSON 原始证据和功率/完整性检查保留。前置条件改“连接样本数”，测试类型不改。串口模式保留串口号，脱机总报告省略空串口列。
- 验证：应用 `793 passed, 1 skipped`，固件 `21 passed`；最新 ESP-IDF 5.5.5 构建目录 `build_offline_v117`，BIN `0x115c70`。实际生产 GAP/GATT 回调经 SDK 边界模拟验证分片/句柄/结束后事件隔离。隔离 loopback 页面检查桌面/375px 对齐、无横向溢出、3 个 SN 刷新保留；合成双设备报告字段与表格列数一致。没有真实硬件、Broker 或射频验证。
- 新包：`release/ESP32_BLE_1.1.7/ESP32_BLE_1.1.7.zip`，SHA256 `BED672E62735FC0ECFBFB2F3296A56BA0564249B1508D12746653CE01EEDDE3F`。保留全部旧包，未打包 EXE、未提交或推送。未重启用户 8765 源码服务、未刷新原标签；新后端需用户保存旧结果后正常重启。首次实机需验收 2/3 台、单台失败、整批停止、长时存储和串口兼容，未经明确授权不要执行。
## 2026-09-15：004 三并发准备阶段修复，ESP32_BLE_1.1.16

- 真实 002 会话 `BC2202` 中 COM6、COM3、COM22 均使用 1.1.15，三路从统一起跑后完整并发运行 300 秒，心跳与业务指令均成功。
- 真实 004 会话 `983D7A` 中 COM6、COM3 约 9.3 秒完成认证，COM22 首次连接超时、后续约 50.7 秒完成认证。统一 `start-data` 后，先就绪两路立即因等待期间连接失效而失败，COM22 继续运行。这说明 004 可建立第三路连接，但连接竞争和屏障静默等待需要处理。
- 平台继续同时向所有 ESP32 下发 `run` 并并行扫描，只把发现目标后的实际连接请求按选择顺序错开 0/500/1000/1500 ms。固件 1.1.16 等待 `start-data` 时每 10 秒发送一次不计入测试数据的保活心跳；测试计时及心跳/业务统计仍从统一起跑开始。
- 页面进度显示正在运行和已失败客户端数。单路失败时其结果独立判失败，其他正常客户端继续到各自结果；全部客户端结束后自动收尾。
- 离线测试与 ESP-IDF 构建通过；不得把这些结果当作 004 真机通过。参与测试的 ESP32 必须全部升级到同一 1.1.16 后再验收。
