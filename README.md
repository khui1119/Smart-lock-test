# 协议自动化测试

基于《1.5.6【海外锁MQTT协议文档2.0】》整理的轻量 pytest 测试集。
同时新增《海外锁（002）蓝牙透传协议 V1.2》的 BLE 协议组包、解析和自动化测试入口。

## 覆盖内容

- Topic 规则：
  - 平台下发：`access_device/v1/cmd/{uuid}`
  - 设备回复：`access_device/v1/cmd/reply`
  - 设备事件：`access_device/v1/event`
  - 平台事件回复：`access_device/v1/event/{uuid}/reply`
- 标准字段：`serialNo`、`uuid`、`cmd`、`data`、`code`、`time`、`sign`
- 指令类：`getConfig`、`setConfig`、`getPermission`、`insertPermission`、`delPermission`、`clearPermission`、`control`、`upgradeFirmware`，包含正向、边界和异常参数用例
- 事件类：`connect`、`alarm`、`access`、`breakLink`
- 配置项：支持查询 `sysInfo`、`netInfo`、`mqttInfo`、`doorInfo`、锁状态、门状态、开门超时、开门模式、声音/键盘/告警等；配置修改仅支持 `sysTime`、`openTimeout`、`sound`、`unlock`、`lock`、`keyboard`、`alerts`
- 权限：新增普通密码权限、新增生效时间/次数生效/时段生效/周重复密码权限、查询权限、按类型查询、按 code 查询、按 code+type 查询、删除密码权限、批量删除、清空权限
- 远程控制：重启、开门、关门、重置
- 远程升级：本机、子设备 1、WiFi
- 告警类型：0 到 10 全覆盖
- 通行上报：成功/失败、密码/NFC/蓝牙/指纹/文档示例 `400`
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

## 可视化测试面板

启动本地页面：

```bash
python mqtt_visual_runner.py
```

Windows 下也可以直接双击：

```text
启动协议自动化测试面板.bat
```

然后打开：

```text
http://127.0.0.1:8765
```

页面里可以直接修改 MQTT Host、Port、账号、密码、Client ID 和设备 UUID。
顶部可以在 `MQTT 自动化` 和 `BLE 自动化` 之间切换，两个协议的配置区和用例列表分开显示。

左侧会列出全部测试项：

- `自动化测试` 区只放平台下发给设备的测试项，默认勾选安全项，可以直接点击 `执行选中测试` 一次性执行。
- `设备主动上报` 区只放设备主动上报测试项，不参与 `执行选中测试`；需要先选择上报项，再点击 `开始监听上报`。
- 只有远程升级、重启设备、重置设备会标记为 `危险`，默认不勾选，需要手动选择。
- 可以用 `全选`、`选择安全项` 和 `全不选` 快速切换选择范围。
- 每个大类都有 `选择本类` / `清空本类`，例如可以一键选择全部配置查询。
- 配置设置会自动闭环验证：发送 `setConfig` 成功后，会再查询对应父级配置组，并比对目标字段是否真的修改成功。
- 配置修改 `data` 使用嵌套对象格式，例如 `{"doorInfo":{"sound":1}}`，不是 `{"doorInfo.sound":1}`。
- 权限类会按流程串联执行并闭环验证：新增普通密码和四类周期密码后会查询确认存在，删除、批量删除或清空后会查询确认不存在。
- 周期密码权限覆盖四种形态：生效时间、次数生效、时段生效、周重复生效。
- 查询权限 `data` 包含 `page`、`size`、`code`、`type` 四个参数，其中 `page` 和 `size` 为必填，`code` 和 `type` 为可选；页面已补充正常分页、按 code、按 type、code 不存在、code 为空、缺 page、缺 size、page/size 为空、type 异常等用例。
- 其他平台下发指令也已补充边界和异常用例，包括未知配置查询、不支持配置修改、空 data、类型异常、删除不存在权限、空删除列表、异常远程控制命令、异常升级参数等。
- 告警上报、通行上报、连接上报和遗嘱消息会监听设备真实上报数据，再按实际收到的设备上报生成结果；触发哪条就显示哪条，未触发的候选项不显示。上报监听固定使用协议 Topic `access_device/v1/event`，并按页面填写的设备 UUID 匹配。
- 对上报类测试，建议使用 `开始监听上报`：先启动监听，再操作设备，收到数据后页面会实时追加成功结果；完成后点 `停止监听上报`。
- 远程升级需要手动填写升级 URL 和升级 MD5。工具不会提供真实固件地址；之前的示例 URL 只是占位，已移除。
- `导出报告` 会把当前页面结果导出到 `reports/` 目录，包含 Markdown 和 JSON 两份报告。
- `清空结果` 会清空当前页面结果。

报告内容包含每条用例的成功/失败、发送 Topic、发送 Payload、期望回复 Topic、实际接收数据、耗时和错误信息。

页面结果只展示总数、成功、失败、未收到和每条实际结果的简洁列表；点击某条结果可以查看发送/期望数据和接收数据。

## 文件说明

- `mqtt_protocol.py`：协议消息构造与校验。
- `tests/test_protocol_contract.py`：离线协议契约测试，默认可直接跑。
- `tests/test_broker_roundtrip.py`：真实 MQTT Broker 收发测试。
- `mqtt_visual_runner.py` + `web/`：本地可视化测试面板。
- `ble_protocol.py`：BLE 透传协议组包、TLV、BCC 校验与应答解析。
- `tests/test_ble_protocol_contract.py`：BLE 离线协议契约测试。

## BLE 自动化

BLE 测试需要先连接设备，连接成功后才能执行指令测试。页面支持两种连接方式：

- 扫描连接：点击 `扫描设备`，在下拉框里选择设备，再点击 `连接选中`
- SN 连接：在 `搜索 SN/名称` 输入 SN 或设备名关键字，点击 `搜索并连接`，工具会扫描 BLE 广播，匹配后直接连接

需要填写：

- 搜索 SN/名称：可选，用于扫描并自动连接
- 扫描到的设备：扫描后自动填充
- 认证秘钥：16 字节 HEX 或 16 位文本；默认 `01234567890123456789012345678901`
- 等待回复秒数：发送指令后等待 notify 应答的时间

连接逻辑参考 `SmartLock` 示例：扫描时只匹配 Koodle 厂商 ID `0x0FAA` 的智能锁设备，并从 manufacturer data 解析 SN；连接后使用固定服务 `00010000-e985-b7e8-b186-e5a49ae5bca6` 和特征 `00010001/00010002-e985-b7e8-b186-e5a49ae5bca6`。认证流程为先发送 `0x07` 获取随机数，再用认证秘钥做 AES-128-ECB 加密，通过 `0x08` 完成认证。业务指令使用 `0x0F + 000030` 外层蓝牙透传帧。

真实 BLE 连接依赖 `bleak`：

```bash
pip install -r requirements.txt
python mqtt_visual_runner.py
```
