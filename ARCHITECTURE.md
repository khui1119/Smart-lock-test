# 项目结构

- `logs/service/`：面板服务统一运行日志目录；当前日志为 `service.log`，按 10 MB 自动轮转并保留 5 份，旧版散落日志归档到 `logs/service/legacy/`。
- `reports/`：MQTT/BLE 测试报告，与服务日志分离。

## 后端

- `mqtt_visual_runner.py`：HTTP 路由、MQTT 执行和 MQTT 监听会话，只负责服务入口与模块组装。
- `automation/cases.py`：MQTT 用例目录与 BLE 用例总装入口，保留旧公开导入兼容；不再承载设备映射或 BLE 数据编码逻辑。
- `automation/ble_case_data.py`：BLE 白名单、查询和通行记录用例的数据编码，只生成协议数据，不负责执行。
- `automation/capability_catalog.py`：业务级 Capability 分组、定义和用例功能族映射。Profile 只引用稳定 Capability ID，不保存用例 ID；MQTT Topic、BLE 命令字和 TLV 等协议细节不进入型号画像。
- `automation/device_profiles.py`：MQTT/BLE 共用的 Device Profile、已发布/草稿隔离、模板快照、Manufacturer ID 唯一解析和三态 Capability 判定；产品数据保存在 `profiles/device_profiles.json`。
- `automation/device_profile_service.py`：Profile HTTP 数据适配、预览/草稿/发布服务，以及 MQTT 发送前的服务端门禁。
- `automation/ble_profiles.py`：保留 BLE 固件目标、版本查询、升级后重连和旧设备 ID 兼容映射；产品 Capability 的正式执行依据已迁移到统一 Device Profile。
- `automation/ble_runtime.py`：BLE 扫描、连接、认证、Notify、资源传输和 BLE 会话状态；以扫描缓存中的 Manufacturer ID 解析已发布 Profile，不信任页面提交的型号。
- `automation/performance_runtime.py`：Windows Ping、iperf2 TCP/UDP和组合压测的参数校验、后台进程、实时输出与统计。
- `automation/ble_performance_runtime.py`：ESP32 USB串口命令会话、事件轮询和报告记录；认证秘钥只进入发往固件的单次命令，不进入公开配置。
- `automation/serial_support.py`：Windows串口枚举和DA16200 TTL iperf2服务启动序列。
- `automation/performance_reporting.py`：WiFi/蓝牙性能 JSON、Markdown、HTML 报告。
- `automation/mqtt_runtime.py`：MQTT 批次命令长连接、双 Topic SUBACK 就绪、消息收件箱、`serialNo + UUID + cmd` 回复关联和分阶段事件等待。
- `automation/configuration.py`：加载 `config/default.json`、环境配置与本机覆盖，完成深度合并、字段校验和页面配置映射；密码与秘钥只进入被 Git 忽略的本机配置。
- `automation/case_templates.py`：相似 BLE 配置开关与 MQTT 告警监听用例的数据驱动生成器，生成结果保留原用例 ID 和协议数据。
- `automation/cases.py`：稳定公共导入门面；大体量协议目录位于 `automation/case_definitions.py`，调用方不再依赖定义文件布局。
- `automation/case_definitions.py`：构造用例后统一从 Capability 目录注入 `requiredCapabilities`；正常、异常和边界变体复用同一业务功能映射。
- `automation/reporting.py`：MQTT/BLE 的 JSON、Markdown、HTML 报告保存与渲染。
- `mqtt_protocol.py`：MQTT 消息构造与协议校验，不包含 UI 或网络会话状态。
- `ble_protocol.py`：BLE 帧、TLV、BCC 和纯协议解析，不包含页面状态。

## 前端

- `web/app.js`：页面状态、DOM 渲染和测试流程编排。
- `web/domain.mjs`：固件版本提取、配置取值、升级/重启配置比较、权限结果和序列号匹配等纯业务规则。
- `web/ble-domain.mjs`：BLE 设备 ID 归一化、服务端 Capability 解析和用例适用性判断。
- `web/device-profile-domain.mjs`：Profile 目录归一化、模板差异预览和 MQTT/BLE 共用的 Capability 适用性纯规则。
- `web/device-profile-manager.mjs`：型号管理弹窗、MQTT 型号选择、BLE 自动识别展示和用例适用性页面状态。
- `web/ble-workflows.mjs`：BLE 用例的准备、预期状态、验证和恢复请求映射；通过注入的请求构造器生成流程，不读取 DOM 或全局页面状态。
- `web/crypto.mjs`：BLE 资源文件 MD5 计算。
- `web/persistence.mjs`：页面参数和 BLE 资源文件持久化；页面参数按配置环境隔离，浏览器保存值覆盖该环境的文件默认值。
- `web/case-dependencies.mjs`：递归依赖展开、跨方案校验、循环检测、拓扑排序和失败前置识别。
- `web/mqtt-case-catalog.mjs`：自定义 MQTT 单条/闭环用例校验、存储和运行时元数据转换。
- `web/performance.mjs`：左侧工作区切换、WiFi/蓝牙性能参数、后台会话轮询、指标展示和报告导出。

用例依赖由后端 `dependencies` 元数据声明。页面执行前递归加入同方案前置用例并做拓扑排序；前置失败时，依赖用例写入“未发送设备命令”的跳过记录。`runOrder` 只负责无依赖节点的稳定顺序，不再表达前置关系。
- `web/index.html` / `web/styles.css`：页面结构和样式。
- `../esp32_ble_perf_src/`：ESP32-S3 N16R8的唯一NimBLE Central性能测试固件源码，使用右侧USB转UART0与电脑交换JSON Lines；本仓库不再保存副本。

## 修改原则

1. MQTT 用例放入 `automation/cases.py`；BLE 数据编码放入 `automation/ble_case_data.py`。不要把用例字典写回 HTTP 入口。
2. 设备回复的业务判断优先写成 `web/domain.mjs` 中的纯函数，并补输入输出测试。
3. 型号产品能力只修改统一 Device Profile；BLE 固件升级适配修改 `automation/ble_profiles.py`，连接或资源流程修改 `automation/ble_runtime.py`，帧格式修改 `ble_protocol.py`。
4. 报告格式只修改 `automation/reporting.py`，不要在接口处理器里拼接 Markdown 或 HTML。
5. `mqtt_visual_runner.py` 不重新承载用例目录、BLE 会话类或报告模板。
6. MQTT 与 BLE 用例分别编排，只暴露纯协议自动化；前端不维护第二份用例清单。
7. BLE 前端工作流映射只修改 `web/ble-workflows.mjs`；MQTT/BLE 用例通过 `requiredCapabilities` 声明适用条件，运行时统一读取已发布 Device Profile。MQTT 页面手选型号，BLE 根据广播 Manufacturer ID 自动匹配，不提供额外型号选择。
8. 服务地址、MQTT/BLE、超时和固件参数优先修改 `config/default.json` 或本机/环境覆盖文件；不得重新在 Python、HTML 和 JavaScript 中加入真实密码、认证秘钥、设备 UUID 或固件地址。
