# 智能锁测试平台 AI 交接说明

> 更新日期：2026-08-21。本文只保存新对话继续开发所需的当前状态；具体历史以 Git 和 `CHANGELOG.md` 为准，不要把旧对话全文继续传递。

## 1. 新对话从这里开始

项目仓库：`E:\TEST\Feocey\TEST1\TEST\mqtt-protocol-automation`

ESP32 BLE 性能固件唯一源码：`E:\TEST\Feocey\TEST1\TEST\esp32_ble_perf_src`

建议给新对话的第一条消息：

```text
项目位于 E:\TEST\Feocey\TEST1\TEST\mqtt-protocol-automation。
请先完整阅读 AGENTS.md、docs/AI_HANDOFF.md、ARCHITECTURE.md 和 CHANGELOG.md，
再检查 git status、最近 Git 提交和相关代码。保留所有已有未提交文件。
阅读完成后继续处理：<本次需求>。
```

## 2. 当前基线

- 当前分支：`master`。
- 当前提交：`242bc7c fix: restore mqtt workflows and pc ble authentication`。
- 最近完整离线测试：`701 passed, 1 skipped`；真实锁、真实 Broker 和机械臂不属于该离线结果。
- 本地面板：`http://127.0.0.1:8765/`；本文生成时 HTTP 状态为 200。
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
- 已发布型号显示统一为 `001/002/004/004_FP`；004 内部标识仍可为 `K004`。001 升级目标显示为蓝牙、英飞凌、WiFi。
- MQTT 与 BLE 均支持平台目录持久化的手动自定义用例；新增用例默认不加入全流程、不默认标记危险。
- MQTT 性能包含消息堵塞、业务并发、WiFi 稳定性和内嵌 Mosquitto 链路追踪；内嵌 Broker 本质上是可供锁连接的真实 Broker。
- WiFi 性能支持最多 5 台锁同步并行；“多设备并行”弹窗只保存同行设备，实际运行仍由当前测试项的“开始”按钮触发，清空设备后恢复单设备运行。每台只填写一个“设备 SN / UUID”，并由后端作为 MQTT UUID 使用。电脑、AP、Broker 与网络资源会共享，页面和报告必须提示多设备测试可能影响结果。多锁模式不绑定逐锁 BLE RSSI。
- 蓝牙性能支持最多 5 台锁、5 块 ESP32；“多设备并行”弹窗只保存锁与 ESP32 配置，实际运行仍由当前测试项的“开始”按钮触发，清空配置后恢复单设备运行；认证密钥不保存。连续压力为收到完整 Notify 应答后立即发送下一条，指令组合中开锁与落锁之间会穿插安全查询。
- BLE 链路参数组合压力测试遍历 MTU `23/64/128/256/512` 与连接间隔 `20/50/100/200 ms` 共 20 组。
- ESP32-S3 当前支持发射功率 `-24/-21/-18/-15/-12/-9/-6/-3/0/+3/+6/+9/+12/+15/+18/+20 dBm`；固件源码当前版本为 `ESP32_BLE_1.0.9`。`README.md`、`UART_PROTOCOL.md` 中出现的 `1.0.3` 只是尚未同步的旧示例，不是当前源码版本。
- ESP32 固件构建发布默认输出 ZIP；烧录工具独立于固件包，除非用户明确要求，不要因新固件重复打包烧录工具。

## 6. 最近完成、仍需真机确认

最新提交 `242bc7c` 完成：

- MQTT 高级组合流程不再把 `advanced.*` 内部 workflow ID 当作设备 `cmd`；报告记录每一步真实 `cmd`、`data`、Topic、Payload、`serialNo`、回复、耗时和错误。
- 权限高级流程分页改回设备已验证的 `page=0,size=5`；四项 MQTT 高级流程不再默认勾选并排在普通用例之后。
- Windows BLE 每次连接重新核对 SmartLock GATT，依次订阅所有有效 Notify/Indicate 特征，并等待 CCCD 生效后再认证。

离线回归已通过，但下面两项需要用户真机操作确认：

1. 在 BLE 协议自动化中使用电脑蓝牙重新连接，确认不再出现“BLE 认证等待应答超时”。若仍失败，检查 `logs/service/service.log` 中发现的 Write UUID、Notify 候选、成功订阅 UUID，以及超时发生在随机数请求 `0x07` 还是认证请求 `0x08`。
2. 重新执行 MQTT 协议自动化并导出新报告，确认普通用例使用真实协议 `cmd`，高级流程的真实流量位于 `advancedSteps` / `actualCommands`，不再显示 `advanced.*` 为设备命令。

## 7. 固定开发与安全规则

- 用户举出的页面、字段或用例通常是同类问题的例子。修改前检查全部匹配的 UI、前端、后端、配置、报告、测试和文档；业务含义不同的例外要明确说明。
- 优先复用公共连接参数、校验、会话和报告组件；不要为每个页面复制一套近似逻辑。
- 用户可见修改更新 `CHANGELOG.md`，执行相关窄测试和 `python -m pytest -q`，再创建清晰的本地 Git 提交。
- 普通代码修改完成后重启本地服务供用户验证；仅文档修改无需重启。不要在用户未要求时打包 EXE。
- 不得在代码、日志、报告、命令或回复中泄露 MQTT 密码、BLE 认证密钥、Token 或生产负载秘密。
- 固件升级、设备重启/重置、权限清空、开锁和落锁属于危险真机操作；必须获得用户对具体目标和具体动作的明确授权。
- 离线测试通过不能表述为真实硬件验证通过；真实 Broker 测试继续使用 `integration` 标记并在未配置时跳过。

## 8. 当前工作区保护清单

生成本文时，下列内容已有用户未提交修改或未跟踪文件，不能擅自覆盖、删除或混入无关提交：

- `.serena/project.yml`
- `web/embedded-broker.mjs`
- `config/custom_cases.json`
- `docs/` 下现有 Word 文档及 Word 临时锁文件
- `logs/service/service.log.1`
- `tools/`

每次开始和结束都运行 `git status --short`。只提交本次任务明确修改的文件。

## 9. 维护规则

重要功能、架构边界、当前阻塞项或验证基线变化后，更新本文对应段落；不要把逐次修复历史追加进来。历史继续写入 `CHANGELOG.md`，实现细节由 Git 提交保存。
