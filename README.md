# 协议自动化测试

基于《1.5.6【海外锁MQTT协议文档2.0】》整理的轻量 pytest 测试集。
同时新增《海外锁（002）蓝牙透传协议 V1.2》的 BLE 协议组包、解析和自动化测试入口。

## 覆盖内容

- Topic 规则：
  - 平台下发：`access_device/v1/cmd/{uuid}`
  - 设备回复：`access_device/v1/cmd/reply`
  - 设备事件：`access_device/v1/event`
  - 平台事件回复：`access_device/v1/event/{uuid}/reply`
- 标准字段：`serialNo`、`uuid`、`cmd`、`data`、`code`、`time`、`sign`。MQTT 消息的 `serialNo` 固定为 10 位小写十六进制字符；平台按该字段关联请求与回复，并兼容历史消息的前缀关联。
- 指令类：`getConfig`、`setConfig`、`getPermission`、`insertPermission`、`delPermission`、`control`、`upgradeFirmware`，包含正向、边界和异常参数用例
- 事件类：`connect`、`alarm`、`access`、`breakLink`
- 配置项：支持查询 `sysInfo`、`netInfo`、`mqttInfo`、`doorInfo`；配置修改仅支持 `sysTime`、`openTimeout`、`sound`、`unlock`、`lock`、`keyboard`
- 权限：新增普通密码权限、新增生效时间/次数生效/时段生效/周重复密码权限、查询权限、按类型查询、按 code 查询、按 code+type 查询、删除密码权限、批量删除、清空权限
- 远程控制：重启、开门、关门、重置
- 远程升级：三个 `type` 的名称随已发布型号显示；001 为蓝牙（`type=0`）、英飞凌（`type=1`）、WiFi（`type=2`）
- 告警类型：0 到 10 全覆盖
- 通行上报：`result=0` 判成功、任意整数 `result!=0` 判失败，并覆盖密码、蓝牙、指纹和文档示例 `400`
- 回复结果码：成功、通用错误、参数异常、存储错误等常见码
- 负向校验：非法控制命令、非法升级类型、非法权限类型、非法告警类型、空权限列表、超长 `serialNo`
- 可选真实 broker 收发：设置环境变量后执行端到端 publish/subscribe 检查

## 运行

```bash
pip install -r requirements.txt
pytest
```

真实 MQTT Broker 集成测试默认跳过。需要运行时设置：

```bash
set MQTT_HOST=127.0.0.1
set MQTT_PORT=1883
set MQTT_USERNAME=
set MQTT_PASSWORD=
pytest -m integration
```

## 自动质量检查

项目提供 `scripts/check_quality.ps1`，本地与 CI 共用同一套检查：

```powershell
python -m pip install -r requirements-dev.txt
.\scripts\check_quality.ps1
```

检查内容包括 Python 语法、`web/` 下全部 JavaScript/ES Module 语法、排除真实设备集成项的离线 pytest，以及 Python 分支覆盖率。当前覆盖率质量底线为 `60%`；本地基线约为 `64%`，后续新增代码不得继续拉低整体覆盖率。

`.github/workflows/ci.yml` 会在 GitHub 的每次 push、Pull Request 和手动触发时使用 Windows、Python 3.12、Node 22 执行相同检查。CI 不设置 `MQTT_HOST`，不会连接 MQTT 真机或 BLE，也不会执行升级、重启、重置、开锁等设备操作。JUnit 与覆盖率报告仅作为当前 CI 运行产物保留 7 天，不建立测试历史数据库。

## 统一配置文件

完整字段、默认值、页面映射和多环境覆盖规则见 [配置字段说明](docs/CONFIGURATION.md)。

页面与服务默认参数集中在 `config/default.json`，包含服务端口、MQTT、BLE 入网、超时和固件升级参数。该文件只放可共享的安全默认值，密码、BLE 认证秘钥、真实设备 UUID 和固件地址保持为空。

本机使用时复制示例并填写真实值：

```powershell
Copy-Item .\config\local.example.json .\config\local.json
python mqtt_visual_runner.py
```

`config/local.json` 已加入 `.gitignore`，不会提交本机密码和秘钥。配置优先级为：

```text
config/default.json
< config/environments/{环境名}.json
< config/local.json 或 --config 指定文件
< 当前环境下浏览器已保存的页面值
```

多环境使用方式：

```powershell
Copy-Item .\config\environments\lab.example.json .\config\environments\lab.json
python mqtt_visual_runner.py --environment lab
```

也可设置 `AUTOMATION_ENV=lab`，或通过 `AUTOMATION_CONFIG` / `--config D:\path\device-a.json` 指定本机覆盖文件。不同环境使用独立浏览器存储空间，切换环境不会把另一套页面参数带入。命令行 `--host/--port` 仍可临时覆盖配置中的服务监听地址；不要在非可信网络暴露包含密码的本地配置服务。

## 错误恢复与智能重试

批量执行支持一次完整用例级自动重试。只读 MQTT `getConfig/getPermission`、BLE 查询/列表用例未收到匹配回复，或只读查询遇到本地 `Failed to fetch` 等瞬时传输错误时，最多重新执行 1 次。新增、删除、配置、控制、升级、重启和重置等写操作在结果未知时不会自动重发；设备已明确返回业务失败或断言失败也不会重试。

## 可视化测试面板

启动本地页面：

```bash
python mqtt_visual_runner.py
```

Windows 下优先直接双击应用程序入口（不依赖 `.bat` 文件关联）：

```text
启动协议自动化测试面板.exe
```

如本机允许执行批处理，也可以使用 `启动协议自动化测试面板-兼容脚本.bat`。启动程序检测到服务已经运行时不会重复启动，只会打开测试页面。

然后打开：

```text
http://127.0.0.1:8765
```

### 便携 EXE 发布包

执行 `scripts\build_portable_exe.ps1` 后，会生成 `dist\SmartLockTestPlatform\` 便携文件夹，EXE 位于 `SmartLockTestPlatform.exe`。该 EXE 已内置 Python、网页资源和运行依赖，复制整个文件夹到其他 Windows 10/11 64 位电脑后可直接双击运行，无需预装 Python。EXE 使用内嵌 Microsoft Edge WebView 窗口显示测试平台，不会启动 Chrome、Edge 或其他外部浏览器；目标电脑需有 Windows WebView2 Runtime。

所有可写数据都在 EXE 同级目录：`config`、`profiles`、`reports` 和 `logs`。本机 `config\local.json`、MQTT/BLE 密钥、历史报告与日志不会打包；目标电脑请把 `config.local.example.json` 复制为 `config\local.json` 后填写本机配置。可用环境变量 `SMARTLOCK_AUTOMATION_DATA_DIR` 改为指定数据目录。

页面最左侧固定提供 `MQTT 协议自动化`、`BLE 协议自动化`、`WiFi 性能` 和 `蓝牙性能` 四个入口。MQTT 与 BLE 均只提供纯协议自动化，不调用机械臂；远程开门、远程关门等普通协议成功用例继续保留。

### WiFi 与蓝牙性能

- WiFi 的 Ping、iperf2 TCP、iperf2 UDP和“TCP满载 + 并行Ping”分别启动；每项都有独立参数、测试场景、实时输出和报告。DA16200 服务由设备端手工执行 `dpm off`、进入 `NET` 目录，再按需启动 TCP `iperf -s -I wlan0` 或 UDP `iperf -s -u -I wlan0`；电脑端只通过 IP 运行客户端，不连接 DA16200 TTL。
- WiFi 性能支持最多 5 台锁同步并行执行当前测试项。“多设备并行”弹窗只配置同行设备，不直接启动；保存后仍从当前测试项的“开始”按钮运行，清空设备配置后恢复单设备运行。每台锁只配置一个“设备 SN / UUID”标识和按测试类型需要的目标 IP；该标识同时用于设备展示、结果归属和 MQTT Topic UUID。公共参数与阈值复用当前测试页。多设备同时测试会叠加电脑、AP、Broker 和网络负载，页面与报告会明确提示可能影响性能。多设备模式未绑定逐锁 BLE 会话，因此不采集锁端 WiFi RSSI。
- WiFi 页面采用渐进披露：BLE 门锁连接与各测试项执行参数在弹窗中配置；公共参数、结果判定、测试场景、设备端结果、运行状态及实时输出固定保留在主页面。
- 蓝牙性能由右侧USB连接的ESP32-S3执行，分为连接阶段计时、长时间连接稳定性、完整循环连接断开和只读门状态查询阶梯压测。电脑端只负责下发参数、显示事件和导出报告。
- 蓝牙性能多设备并行最多支持 5 台锁，每台绑定独立 ESP32；“多设备并行”弹窗只配置同行设备，不直接启动，保存后仍从当前测试项的“开始”按钮运行，清空配置后恢复单设备运行。设备 SN 同时作为显示名称和唯一标识；认证密钥不保存。
- ESP32固件唯一源码位于上级项目的 `../esp32_ble_perf_src`，目标为 `esp32s3`。构建、烧录与安全边界见该目录的 `README.md`；本仓库不再保留固件副本。
- 性能测试不包含开锁、落锁、重启、重置或升级动作；真实开门/关门的物理结果仍需人工观察或后续外部传感器方案。

### 型号管理与能力过滤

页面顶部“型号管理”可新增、编辑、预览、保存草稿和发布 Device Profile。基础模板固定包含当前完整功能目录并默认全部支持；新增型号只需把少量例外改为“不支持”。功能按设备信息、配置、密码与权限、网络、升级等业务分组，支持查看全部、只看差异、只看待确认和整组批量设置。未覆盖项继承发布时固定的模板快照。只有已发布型号参与执行：

- MQTT 在“设备与 MQTT 连接”中手动选择已发布型号；未选择时用例不发送，结果为 `blocked`。
- BLE 不增加型号筛选步骤，扫描后按广播 Manufacturer ID 自动识别已发布型号。
- 用例声明 `requiredCapabilities`。明确不支持时不发送并记为 `not-supported`；能力未知、型号未知或 Manufacturer ID 冲突时不发送并记为 `blocked`。
- 页面过滤用于展示，服务端仍在发送前复核；报告记录型号来源、Profile 版本、Capability 判定和未发送原因。

同一业务功能的正常、异常和边界用例共用功能项。例如“普通密码新增”和“生效时间、次数、三个时段、星期、组合周期”分别控制；无时钟型号可以继续执行普通密码新增，同时自动跳过全部时间/周期相关用例。

产品能力保存在 `profiles/device_profiles.json`。Broker、UUID、SN、认证秘钥和固件地址仍属于环境配置，不进入型号 Profile。

左侧会列出全部测试项：

- `自动化测试` 区只放平台下发给设备的测试项，默认勾选安全项，可以直接点击 `执行选中测试` 一次性执行。
- `设备主动上报` 区只放设备主动上报测试项，不参与 `执行选中测试`；需要先选择上报项，再点击 `开始监听上报`。
- 远程升级、重启/重置、远程开门/关门会标记为 `危险`；`code` 为空按 `type` 删除、`data` 为空清空全部权限、`code` 缺省按 `type` 删除不显示 `危险`。危险用例默认不勾选，需要手动选择。
- 可以用 `全选`、`选择安全项` 和 `全不选` 快速切换选择范围。
- 每个大类都有 `选择本类` / `清空本类`，例如可以一键选择全部配置查询。
- MQTT 与 BLE 页面均提供 `用例管理（新增 / 删除 / 恢复）`。MQTT 可填写 `cmd`、发送 `data`、预期 `code` 和可选回复 `data` 子集；BLE 可填写命令字、发送 `dataHex`、预期 `status` 和可选预期回复 `dataHex`。两者均支持单条请求与多步骤逻辑闭环。自定义用例统一保存在平台目录 `config/custom_cases.json`，不依赖浏览器；默认不标记危险。
- 自定义 MQTT 用例继续使用固定命令 Topic `access_device/v1/cmd/{uuid}`、标准消息包络和命令回复 Topic；适用于新增同一设备 MQTT 协议中的 `cmd/data`。如果新协议使用完全不同的 Topic、签名或多阶段闭环，仍需先扩展对应运行规则。
- 配置设置会自动闭环验证：发送 `setConfig` 成功后，会再查询对应父级配置组，并比对目标字段是否真的修改成功。
- 配置修改 `data` 使用嵌套对象格式，例如 `{"doorInfo":{"sound":1}}`，不是 `{"doorInfo.sound":1}`。
- 权限类会按流程串联执行并闭环验证：新增普通密码及生效时间、次数、时段 1/2/3、周重复、全部周期组合密码后会查询确认存在，删除、批量删除或清空后会查询确认不存在。
- 添加权限 `data` 使用对象格式，例如 `{"type":0,"code":"133456","repeat":0}`，不包含 `tag` 和 `range`。
- `repeat` 是位掩码：BIT0=周、BIT1=时段1、BIT2=时段2、BIT3=时段3、BIT4=次数；周期密码权限覆盖生效时间、次数、三个时段和周重复。
- `weekRepeat` 使用七位星期掩码：BIT0=周日、BIT1=周一、BIT2=周二、BIT3=周三、BIT4=周四、BIT5=周五、BIT6=周六。
- 权限包含一条 `repeat=31` 的全部周期组合用例，同时携带生效时间、周、三个时段和次数，并配套字段缺失、类型异常、越界等异常用例。
- 删除权限支持三种范围：`{"type":0}` 或 `{"type":0,"code":""}` 删除该 type 全部权限，`{"code":"123456"}` 按 code 删除，`data: {}` 清空全部权限；每种方式都会先新增权限、查询确认新增成功，再在删除后查询确认。
- 查询权限 `data` 包含 `page`、`size`、`code`、`type` 四个参数，其中 `page` 和 `size` 为必填，`page` 从 0 开始，`size` 是每页数量，`code` 和 `type` 为可选；页面已补充正常分页、按 code、按 type、code 不存在、code 为空、缺 page、缺 size、page/size 为空、type 异常等用例。
- 其他平台下发指令也已补充边界和异常用例，包括未知配置查询、空 data、类型异常、删除不存在权限、空删除对象、异常远程控制命令等；升级 URL 支持 `http://` 与 `https://`，URL/MD5 异常分别覆盖 `type=0/1/2`，协议明确不支持修改的配置项不加入设备测试。
- 告警上报、通行上报、连接上报和遗嘱消息会监听设备真实上报数据，再按实际收到的设备上报生成结果；触发哪条就显示哪条，未触发的候选项不显示。上报监听固定使用协议 Topic `access_device/v1/event`，并按页面填写的设备 UUID 匹配。
- 对上报类测试，使用 `开始监听上报` 后再操作设备。监听没有超时时间，每个所选项只记录一次，全部所选上报匹配后自动完成；也可以随时手动停止。
- 远程升级按已选型号动态显示三组 URL 和 MD5。001 显示蓝牙 `type=0`、英飞凌 `type=1`、WiFi `type=2`；002 显示前锁、后锁、WiFi；004 显示蓝牙、英触摸、WiFi。每类用例只使用对应升级包，并依次按 `sysInfo.version`、`sysInfo.subVersion1`、`sysInfo.subVersion2` 回查。主设备升级收到同 UUID 的成功告警 `alarm(type=5,value=1)` 并重新连接 MQTT 后，查询完整配置并核对升级前后稳定配置；其余升级等待设备重新连接后回查。固件名中的 `Release_`、末尾构建时间戳和语义版本前重复 `V` 会先按设备版本格式规范化再比对。工具不会提供真实固件地址。
- `WiFi SSID`、明文 WiFi 密码和独立 MQTT 地址、端口、用户名、明文密码、QoS、Keep Alive、TLS 位于 BLE“设备入网参数”；只供 BLE“配置 WiFi 和 MQTT”用例组包使用，不借用 MQTT 测试连接字段。页面与导出报告中的 MQTT、WiFi 和门锁凭证密码均明文展示，BLE 认证秘钥仍脱敏。
- MQTT 等待回复默认 15 秒。批量开始时建立一条命令长连接，同时订阅命令回复和设备事件，两个 Topic 的 SUBACK 全部确认后才发送首条指令；后续步骤复用同一连接和收件箱，晚到消息不会因用例切换而丢失。回复严格按 `serialNo + UUID + cmd` 归属，未匹配但在当前步骤到达的原始回复仍保留在报告中便于排查。设备重启要求指令回复 `code=000000`，并收到同一 UUID 的非保留 `connect` 上报后判定通过；不再额外查询或比较重启前后配置。设备重置只要求指令回复 `code=000000`。批量全选时，设备重启固定倒数第二，设备重置固定最后，避免它们影响其他用例。
- 升级异常测试包含三种固件升级过程中发送配置查询：升级指令成功后立即查询 `sysInfo`，设备应返回 `100002`（设备正忙）；前锁随后等待升级成功告警和连接上报，后锁和 WiFi 等待连接上报，最后查询版本号才结束。
- 前锁升级的 `alarm(type=5,value=1)` 和 `connect` 分阶段等待：收到成功告警后重新开始 `connect` 超时计时，不再从升级指令回复时刻共用一个窗口。收到 `connect` 后，版本回查会在 60 秒内每 3 秒重试 `getConfig`，直到设备命令通道恢复且版本和稳定配置通过，防止后锁升级或后续用例抢在设备真正就绪前开始。
- 本地 HTTP 服务启动时不会连接 MQTT，也不会发送重启或升级指令。点击执行 MQTT 批次时才创建带 `mqtt-batch-*` 的命令长连接。若设备此时真实断线重连，优先检查 Broker 是否限制同一账号只能保持一个连接，并为自动化配置独立账号；Broker 下发的历史保留 `connect/alarm` 消息会记录在原始数据中，但不再满足升级、重启等当前步骤条件。
- 页面提供“实时执行日志”，只按时间记录阶段开始、最终结果和跳过原因；状态栏仍会实时更新等待进度，完整 JSON 收发数据保留在顺序化报告中。
- 测试结果只在人工点击某条记录时切换右侧“完整执行流程”；后续新结果只追加列表并更新统计，不自动选中、不滚动到顶部，也不重绘当前查看的详情。
- `导出报告` 会把当前页面结果导出到 `reports/` 目录，包含 HTML、Markdown 和 JSON 三份报告。
- 面板服务日志统一写入 `logs/service/service.log`，单文件最大 10 MB，自动保留 5 份轮转日志；旧版散落的 stdout/stderr 日志位于 `logs/service/legacy/`。测试报告仍独立保存在 `reports/`。
- `清空结果` 会清空当前页面结果。

MQTT 页面详情和导出报告按实际执行顺序合并展示完整流程。每一步先列发送 Topic 和 Payload，紧接着列该步骤的接收 Topic、实际接收数据和耗时，不再把“发送数据”和“接收数据”拆成两块来回对照。

页面结果展示总数、成功、失败、未收到和每条实际结果的简洁列表；点击某条 MQTT 结果可以查看顺序化完整执行流程，BLE 结果继续按发送帧、返回帧和帧解析展示。

## 文件说明

- `mqtt_protocol.py`：协议消息构造与校验。
- `tests/test_protocol_contract.py`：离线协议契约测试，默认可直接跑。
- `tests/test_broker_roundtrip.py`：真实 MQTT Broker 收发测试。
- `mqtt_visual_runner.py`：可视化服务入口、HTTP 路由和 MQTT 运行时。
- `automation/cases.py`：MQTT 用例目录和 BLE 用例总装入口。
- `automation/ble_case_data.py`：BLE 白名单、查询和通行记录用例数据编码。
- `automation/capability_catalog.py`：完整业务功能目录，以及 MQTT/BLE 用例到功能项的集中映射。
- `automation/device_profiles.py` / `profiles/device_profiles.json`：MQTT/BLE 共用的型号、发布版本、Manufacturer ID 和 Capability。
- `automation/device_profile_service.py`：型号管理接口与 MQTT 服务端发送前门禁。
- `automation/ble_profiles.py`：BLE 旧设备 ID 兼容和固件升级能力配置。
- `automation/ble_runtime.py`：BLE 扫描、连接、认证、会话和资源传输。
- `automation/mqtt_runtime.py`：批次级 MQTT 命令连接、SUBACK 就绪、消息收件箱、回复关联和升级分阶段事件等待。
- `automation/configuration.py`：默认、环境和本机 JSON 配置的加载、合并、校验及页面字段映射。
- `automation/reporting.py`：MQTT/BLE 报告生成。
- `web/app.js`：页面状态和测试流程编排；`web/device-profile-manager.mjs` 管理型号页面状态，`web/device-profile-domain.mjs`、`web/domain.mjs`、`web/ble-domain.mjs`、`web/ble-workflows.mjs`、`web/retry-policy.mjs` 和 `web/crypto.mjs` 保存可独立测试的规则；`web/persistence.mjs` 按配置环境隔离页面持久化值。
- `ble_protocol.py`：BLE 透传协议组包、TLV、BCC 校验与应答解析。
- `tests/test_ble_protocol_contract.py`：BLE 离线协议契约测试。
- `ARCHITECTURE.md`：模块边界和后续修改原则。

## 页面新增和管理 MQTT 用例

“新增/管理 MQTT 用例”和“新增/管理 BLE 用例”按钮位于各自测试方案栏。点击后可在同一个弹窗中新增、删除或恢复用例；配置统一保存在平台目录 `config/custom_cases.json`，不需要修改 Python 或 JavaScript 源码：

- `单条 MQTT 请求`：填写名称、分类、`cmd`、发送 `data`、预期 `code` 和可选的回复 `data` 子集，适合新增一条独立协议测试。
- `逻辑闭环流程`：动态添加多个主流程和清理步骤，每一步独立填写名称、`cmd`、发送 `data`、预期 `code` 和回复 `data` 子集；至少需要两个主流程步骤，步骤可上移、下移或删除。

闭环按主流程顺序逐步发送。MQTT 以每一步请求的 `serialNo` 关联回复，BLE 以命令字匹配 Notify。任一主流程步骤失败后，后续主流程不会继续发送并在报告中标记为“跳过”；清理步骤仍会执行，用于删除测试权限或恢复配置。人工点击“终止测试”时立即停止，不再额外发送清理命令。实时日志和报告会按实际顺序保存每一步收发、耗时、预期值和失败原因。已知的 MQTT 控制、升级或危险删除命令会强制把整条自定义用例标记为危险。

## BLE 自动化

BLE 测试需要先连接设备，连接成功后才能执行指令测试。BLE 协议自动化、BLE/MQTT 一致性验证与 WiFi 性能共用同一个前端连接服务、后端会话和刷新恢复状态。三个入口字段顺序统一为“设备 SN/名称、扫描到的设备、认证秘钥、等待回复秒数”。页面支持两种连接方式：

- 扫描连接：点击 `扫描设备`，在下拉框里选择设备，再点击 `连接设备`
- SN 连接：在 `设备 SN/名称` 输入 SN 或设备名关键字，直接点击 `连接设备`；工具自动扫描、匹配并认证，不要求先操作下拉框

需要填写：

- 搜索 SN/名称：可选，用于扫描并自动连接
- 扫描到的设备：扫描后自动填充
- 认证秘钥：16 字节 HEX 或 16 位文本；安全默认配置为空，应在被 Git 忽略的 `config/local.json` 或页面中填写
- 等待回复秒数：发送指令后等待 notify 应答的时间

MQTT 协议自动化、一致性验证、MQTT 消息堵塞、MQTT 业务并发与 WiFi 稳定性共用统一连接参数定义和顺序：“MQTT 地址、MQTT 端口、用户名、密码、设备 UUID、已发布型号、等待回复秒数”；页面不适用的末尾字段可省略。内嵌 Broker 的“一键应用”也复用同一字段映射。BLE/MQTT 一致性页面的“开门超时时间”属于一致性测试数据，单独放在“一致性测试参数”，不属于 MQTT 连接配置。

连接逻辑参考 `SmartLock` 示例：扫描时只匹配 Koodle 厂商 ID `0x0FAA` 的智能锁设备，并从 manufacturer data 解析 SN；连接后使用固定服务 `00010000-e985-b7e8-b186-e5a49ae5bca6` 和特征 `00010001/00010002-e985-b7e8-b186-e5a49ae5bca6`。认证流程为先发送 `0x07` 获取随机数，再用认证秘钥做 AES-128-ECB 加密，通过 `0x08` 完成认证。业务指令使用 `0x0F + 000030` 外层蓝牙透传帧。

BLE 自动化按 MQTT 自动化的同一套执行模型处理：

- `BLE 纯协议自动化`：保留远程开锁、远程落锁、白名单增删、配置修改等普通协议用例。
- 执行前必须先连接并认证设备。
- 每条指令都有预期 BLE `status`，默认按 `0x00` 判断成功。
- 查询类指令在 `status=0x00` 后会继续校验返回 TLV 是否包含目标 tag。
- 配置、绑定、白名单等可验证操作会自动追加查询指令做闭环确认。
- 远程开锁/落锁只回查锁体状态，不再额外读取开锁/关锁校准位置；校准位置返回 `0x28` 不再误判远程控制失败。

MQTT 页面把 Broker 地址、认证信息、设备 UUID 和等待时间集中在“设备与 MQTT 连接”主卡；已发布型号下拉统一显示 `001/002/004/004_FP`，不附带 Profile 版本，内部仍保留 `K004` 标识。远程升级设置默认折叠，需要执行升级用例时再展开；三个固件标题随已选型号变化。

BLE 页面把常用配置和低频资源分开：设备扫描、认证、等待时间集中在“设备连接”；WiFi 与 MQTT 配网字段独立放在“设备入网参数”，WiFi 密码明文显示；固件、音频和证书资源默认折叠，需要升级或资源传输时再展开。

BLE 配置开关统一按“关闭并回查 → 开启并回查”执行。关闭锁声音、自动开锁、自动落锁、键盘、告警或 WiFi 扫描的用例不会在自身末尾发送相反的开启指令；开启状态由后续独立开启用例验证。关闭 WiFi 扫描额外查询并确认列表为空。

每条 BLE 用例发送主指令前都会检查连接、Notify、认证和心跳状态。发现异常时，工具按当前设备 UUID 重新扫描，并在原会话中完成连接、订阅 Notify、认证后继续当前用例；重连过程写入实时日志和报告。自动重连失败会明确显示原始状态和重连错误，并终止剩余 BLE 批次，避免产生连续无意义失败。自动重连只发生在发送主指令前；指令已发送但结果未知时不会自动重发升级、重置、开锁等危险操作。

BLE 设备恢复顺序固定为：设备重启倒数第二、设备重置最后。设备重启收到指令回复后自动重新扫描、连接、订阅 Notify 并认证，仍复用原页面会话 ID。
- `0xB0` 重启/重置会从当前扫描设备自动取得 6 位 UUID/SN，发送“操作 TLV + 设备 SN TLV”的完整协议帧。两项都只接受 `status=0x00`；`status=0x01` 表示数据包错误。重启还必须完成重新扫描、连接、订阅 Notify 和认证才通过；错误回复不会触发重连。
- 删除/更新白名单这类依赖已有数据的用例，会先准备测试数据并查询确认，再执行主测试。
- 替换密码白名单若准备新增返回旧密码已存在，仍会查询确认旧密码真实存在，再继续替换和回查，不会在准备阶段误判失败。
- “配置 WiFi 和 MQTT”发送后会持续接收网络状态 Notify；等待阶段释放 BLE 命令锁，15 秒心跳继续保活。判定以最后一条有效网络状态为准：收到“MQTT连接成功”后查询并核对 WiFi/MQTT 配置；收到 `0xF0` 未找到网络、`0xF1` 网络连接超时、`0xF2` WiFi 密码错误时立即按该终态失败；忽略无关 `0xFF` 通用回复。60 秒内仍处于连接中时，报告最后网络状态且不执行配置回查。
- BLE Notify 会先重组完整外层帧再解析，支持一条长回复被拆成多个延迟分片；关闭 WiFi 扫描按命令回包确认，WiFi 列表和 RSSI 过滤列表按完整解析结果判定。
- BLE 主动上报使用当前连接的 Notify 队列监听，和给设备发送指令的测试项分开展示。
- 页面不再显示“首条发送帧/首条返回帧”和 MQTT Topic/判断方式摘要卡。BLE 报告把每条指令的完整发送帧、发送语义、一条或多条完整返回帧和返回语义合并到同一个“发送帧解析”流程；返回解析只展示操作结果和关键业务值：普通白名单显示总数与明文凭证，受限白名单额外显示已启用的有效期/时段/次数，通行记录只显示类型，WiFi 列表只显示总数，配置、版本、状态和电压电流显示实际值，不再输出索引、原始 TLV、重复时间戳等协议噪声。
- 资源传输按 001 固件 `ble_cmd.c` 的快速更新流程执行：`0xA4` 开始传输、`0xA5` 发送数据包、`0xA6` 结束校验。
- 资源文件按页面槽位 `0x00~0x08` 分别选择；其中 `0x01` 为 WiFi 固件槽。文件名显示在框内左侧，只有末尾“选择文件”按钮会打开文件选择器。发送数据包时按页面包号读取对应文件的当前分片。`0x00/0x01/0x02` 固件不再手填期望版本，选择文件后自动从文件名提取并规范化版本号，无法识别时在执行前拦截。
- 页面刷新后自动恢复设备 UUID、MQTT 升级参数和 BLE 设备入网参数。BLE 资源文件内容、文件名、MD5 和自动识别版本保存在当前浏览器 IndexedDB 中，刷新后可直接继续测试；浏览器安全限制导致文件选择框本身无法重新赋值，但页面会显示已恢复文件名。
- Windows BLE 下每包资源数据限制为最多 128 字节；中间数据包可能无应答，页面会按协议判断为正常。

真实 BLE 连接依赖 `bleak`：

```bash
pip install -r requirements.txt
python mqtt_visual_runner.py
```

### BLE 资源传输自动化

BLE 资源传输页面只需要为 `0x00~0x08` 对应资源类型选择文件。执行资源传输用例时，工具会自动完成 `0xA4` 开始传输、`0xA5` 数据分包传输、`0xA6` 结束校验，不需要手动选择命令字、包号或包大小。`0x09~0x0B` 不受支持，不提供用例或文件入口。

资源数据会按 Windows BLE 限制自动切成最大 128 字节，包号从 0 递增。中间数据包允许无应答；开始传输、最后数据包和结束校验需要应答，未收到应答或返回 status 非 `0x00` 会判失败。报告会展示每一步的发送帧、返回帧和解析结果。

资源传输期间 `A4/A5/A6` 会独占 BLE 命令链路，15 秒心跳不会插入传输流。工具优先采用 `A4` 成功回复 TLV `0x04` 给出的最小推送间隔；未返回时固件使用 40ms、其他资源使用 25ms。连续 `A5` 之间不会清空接收队列，稍晚到达的错误帧仍会终止当前传输并完整写入页面、HTML、Markdown 和 JSON 报告。
BLE 固件资源升级按已连接设备 ID 动态解释页面资源槽位 `type`：`type=1` 统一为 WiFi 固件；`001` 的 `type=0` 为蓝牙固件、`type=2` 为英飞凌固件；`K004` 的 `type=0` 为蓝牙固件、`type=2` 为英触摸固件；`002` 的 `type=0` 为前锁固件、`type=2` 为后锁固件；`004_FP` 的 `type=0` 为蓝牙固件且不提供 `type=2`。页面槽位与 `A4` 线协议类型分离：页面 `type=0` 发送文件类型 `0x01`，页面 `type=1` 发送 WiFi 文件类型 `0x00`，`type=2~8` 保持原值。版本回查按设备映射：001 的 WiFi/英飞凌分别查 `0x08/0x09`，K004 的 WiFi/英触摸分别查 `0x09/0x08`，002 的 WiFi/后锁分别查 `0x09/0x08`。所有 `type=0` 固件升级结束后设备会重启并自动重连；`type=1/2` 保持当前连接，等待 5 秒恢复通讯后再查询版本。升级前仅在完整版本字符串严格相同时跳过，`Debug_K002_V20_2.0.26` 与 `K002_V20_2.0.26` 仍视为不同版本。报告同时记录实际文件名、大小、MD5 和目标版本。
