> 当前云端存储：`cloud_settings.py` 读取 TOML，`cloud_database.py` 提供 MySQL 5.7 兼容适配与离线 SQLite 后端，`cloud_content.py` 管理加密配置、公共/个人用例、公共型号、资源和结果。`start_server.sh` 启动服务。MQTT 自动化在云端校验和编排，可选择绑定电脑或云服务器连接 Broker。详见 `docs/CLOUD_DEPLOYMENT.md`。

# 项目结构

- `logs/service/`：面板服务统一运行日志目录；当前日志为 `service.log`，按 10 MB 自动轮转并保留 5 份，旧版散落日志归档到 `logs/service/legacy/`。
- `reports/`：MQTT/BLE 测试报告，与服务日志分离。

## 后端

- `cloud_server.py` / `automation/cloud_hub.py`：云端登录、配对、请求分发、状态和报告存储；MySQL 使用 PyMySQL，加密使用 PyCryptodome，不启动设备运行模块。
- `windows_executor.py` / `automation/cloud_protocol.py`：单文件 Windows 设备桥，通过 `devicetest://` 接收网页的一次性授权并主动轮询云端；启动独立回环服务执行 BLE、串口等本机硬件 API。
- `automation/cloud_mqtt_bridge.py` / `automation/mqtt_bridge_transport.py`：桥接 MQTT 批次与监听会话。云端复用审核、组帧、闭环和应答判定，设备桥复用原生 MQTT 连接与订阅实现；传输请求通过账号/电脑绑定和回环令牌校验。内部传输使用临时队列，避免将报文轮询写入目录数据库。浏览器无法直接调用内部传输接口。
- 请求队列暂存内存且只领取一次；MySQL 保存账号、绑定、最近请求元数据与加密业务文档，SQLite 仅供显式离线模式与旧库迁移。已领取请求断线后状态未知，不自动重发。协议批次仍由网页编排，需要保持页面运行。

- `mqtt_visual_runner.py`：HTTP 路由、MQTT 执行和 MQTT 监听会话，只负责服务入口与模块组装。
- `automation/ble_case_data.py`：BLE 白名单、查询和通行记录用例的数据编码，只生成协议数据，不负责执行。
- `automation/capability_catalog.py`：业务级 Capability 分组、定义和用例功能族映射。Profile 只引用稳定 Capability ID，不保存用例 ID；MQTT Topic、BLE 命令字和 TLV 等协议细节不进入型号画像。
- `automation/device_profiles.py`：MQTT/BLE 共用的 Device Profile、已发布/草稿隔离、模板快照、Manufacturer ID 唯一解析和三态 Capability 判定；产品数据保存在 `profiles/device_profiles.json`。
- `automation/ble_profiles.py`：保留 BLE 固件目标、版本查询、升级后重连和旧设备 ID 兼容映射；产品 Capability 的正式执行依据已迁移到统一 Device Profile。
- `automation/ble_runtime.py`：BLE 扫描、连接、认证、Notify、资源传输和 BLE 会话状态；以扫描缓存中的 Manufacturer ID 解析已发布 Profile，不信任页面提交的型号。
- `automation/performance_runtime.py`：Windows Ping、iperf2 TCP/UDP和组合压测的参数校验、后台进程、实时输出与统计。
- `automation/ble_performance_runtime.py`：ESP32 USB串口命令会话、事件轮询和报告记录；认证秘钥只进入发往固件的单次命令，不进入公开配置。
- `automation/ble_serial_resources.py`：BLE 性能测试共用的进程级资源租约；按标准化 COM 口和目标锁原子占用，供单设备、多设备和同锁多客户端入口统一检查冲突。
- `automation/serial_support.py`：Windows串口枚举和DA16200 TTL iperf2服务启动序列。
- `automation/performance_reporting.py`：WiFi/蓝牙性能 JSON、Markdown、HTML 报告。
- `automation/ble_offline_import.py`：校验 ESP32 JSONL 记录、恢复中断数据并复用 BLE 汇总/判定；单次请求生成离线报告，不创建硬件会话。`web/ble-offline-import.mjs` 管理“离线报告生成”弹窗，不覆盖串口状态；保留旧导入 API 兼容性。
- `automation/mqtt_runtime.py`：MQTT 批次命令长连接、双 Topic SUBACK 就绪、消息收件箱、`serialNo + UUID + cmd` 回复关联和分阶段事件等待。
- `automation/configuration.py`：加载 `config/default.json`、环境配置与本机覆盖，完成深度合并、字段校验和页面配置映射；密码与秘钥只进入被 Git 忽略的本机配置。
- `automation/case_templates.py`：相似 BLE 配置开关与 MQTT 告警监听用例的数据驱动生成器，生成结果保留原用例 ID 和协议数据。
- `automation/cases.py`：稳定公共导入门面；大体量协议目录位于 `automation/case_definitions.py`，调用方不再依赖定义文件布局。
- `automation/case_definitions.py`：构造用例后统一从 Capability 目录注入 `requiredCapabilities`；正常、异常、边界和物理变体复用同一业务功能映射。
- `automation/reporting.py`：MQTT/BLE 的 JSON、Markdown、HTML 报告保存与渲染。
- `mqtt_protocol.py`：MQTT 消息构造与协议校验，不包含 UI 或网络会话状态。
- `ble_protocol.py`：BLE 帧、TLV、BCC 和纯协议解析，不包含页面状态。

## 前端

- `web/cloud.html` / `cloud-ui.mjs`：独立登录入口，已有会话或登录成功后直接进入测试平台。
- `web/workspace-shell.js`：首屏即绑定左侧工作区导航，避免等待测试模块初始化后才能切换菜单；型号与协议共用工作区，旧型号/协议工作区名称保留为导航别名。
- `web/platform-cloud.mjs`：测试平台内的账号、设备桥下载/一键连接和管理员用户维护；云端报告按需加载到报告汇总页。
- `web/cloud-session.js`：测试页面请求绑定与云端配置保存；`storage-scope.mjs` 隔离不同账号和执行端的浏览器数据。

- `web/app.js`：页面状态、DOM 渲染和测试流程编排。
- `web/domain.mjs`：固件版本提取、配置取值、升级/重启配置比较、权限结果和序列号匹配等纯业务规则。
- `web/ble-domain.mjs`：BLE 设备 ID 归一化、服务端 Capability 解析和用例适用性判断。
- `web/device-profile-domain.mjs`：Profile 目录归一化、模板差异预览和 MQTT/BLE 共用的 Capability 适用性纯规则。
- `web/device-profile-manager.mjs`：合并管理页的型号导航、功能展示与型号编辑弹窗，及 MQTT 型号选择、BLE 自动识别展示和用例适用性页面状态。
- `web/protocol-manager.mjs`：合并管理页的当前型号协议列表、共享协议入口与文档导入、草稿审核、确认发布；复用既有目录 API，不更改存储结构。
- `web/ble-workflows.mjs`：BLE 用例的准备、预期状态、验证和恢复请求映射；通过注入的请求构造器生成流程，不读取 DOM 或全局页面状态。
- `web/crypto.mjs`：BLE 资源文件 MD5 计算。
- `web/persistence.mjs`：页面参数和 BLE 资源文件持久化；页面参数按配置环境隔离，浏览器保存值覆盖该环境的文件默认值。
- `web/case-dependencies.mjs`：递归依赖展开、跨方案校验、循环检测、拓扑排序和失败前置识别。
- `web/mqtt-case-catalog.mjs`：自定义 MQTT 单条/闭环用例校验、存储和运行时元数据转换。
- `web/performance.mjs`：左侧工作区切换、WiFi/蓝牙性能参数、后台会话轮询、指标展示和报告导出。
- `web/ble-parallel-state.mjs`：单页面 BLE 并行任务的轻量持久化、终态判断和任务选择纯函数；不保存认证密钥或完整报告记录。

用例依赖由后端 `dependencies` 元数据声明。页面执行前递归加入同方案前置用例并做拓扑排序；前置失败时，依赖用例写入“未发送设备命令”的跳过记录。`runOrder` 只负责无依赖节点的稳定顺序，不再表达前置关系。
- `web/index.html` / `web/styles.css`：页面结构和样式。
- `../esp32_ble_perf_src/`：ESP32-S3 N16R8的唯一NimBLE Central性能测试固件源码，使用右侧USB转UART0与电脑交换JSON Lines；本仓库不再保存副本。

## 修改原则

2. 设备回复的业务判断优先写成 `web/domain.mjs` 中的纯函数，并补输入输出测试。
3. 型号产品能力只修改统一 Device Profile；BLE 固件升级适配修改 `automation/ble_profiles.py`，连接或资源流程修改 `automation/ble_runtime.py`，帧格式修改 `ble_protocol.py`。
4. 报告格式只修改 `automation/reporting.py`，不要在接口处理器里拼接 Markdown 或 HTML。
5. `mqtt_visual_runner.py` 不重新承载用例目录、BLE 会话类或报告模板。
9. BLE 前端工作流映射只修改 `web/ble-workflows.mjs`；MQTT/BLE 用例通过 `requiredCapabilities` 声明适用条件，运行时统一读取已发布 Device Profile。MQTT 页面手选型号，BLE 根据广播 Manufacturer ID 自动匹配，不提供额外型号选择。
