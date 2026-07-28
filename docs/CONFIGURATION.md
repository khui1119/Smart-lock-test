# 配置字段说明

配置用于提供安全默认值和多环境参数。真实密码、认证秘钥、设备 UUID、固件地址不要写入 `config/default.json`，应写入被 Git 忽略的 `config/local.json` 或指定的本机覆盖文件。

## 加载顺序

后加载层覆盖前一层；对象按字段递归合并，不需要在覆盖文件中复制完整配置：

1. `config/default.json`
2. `config/environments/<环境名>.json`
3. `config/local.json`，或 `--config` / `AUTOMATION_CONFIG` 指定文件
4. 当前配置环境下浏览器已保存的页面值
5. `--host`、`--port` 只临时覆盖本地 Web 服务监听地址

选择环境：

```powershell
python mqtt_visual_runner.py --environment lab
$env:AUTOMATION_ENV = "lab"
python mqtt_visual_runner.py
```

指定覆盖文件：

```powershell
python mqtt_visual_runner.py --config "D:\device-a.json"
$env:AUTOMATION_CONFIG = "D:\device-a.json"
python mqtt_visual_runner.py
```

## 字段字典

### 本地服务 `server`

| 字段 | 类型 / 默认值 | 页面对应 | 用途 |
|---|---|---|---|
| `server.host` | 字符串 / `127.0.0.1` | 无 | 本地测试面板监听地址。通常保持回环地址。 |
| `server.port` | 整数 / `8765` | 无 | 本地测试面板端口，范围 `1~65535`。 |

### MQTT 自动化连接 `mqtt`

| 字段 | 类型 / 默认值 | 页面对应 | 用途 |
|---|---|---|---|
| `mqtt.host` | 字符串 / `127.0.0.1` | MQTT Host | MQTT 自动化连接 Broker 地址。 |
| `mqtt.port` | 整数 / `1883` | MQTT Port | Broker 端口，范围 `1~65535`。 |
| `mqtt.username` | 字符串 / 空 | MQTT 用户名 | MQTT 自动化登录账号。 |
| `mqtt.password` | 字符串 / 空 | MQTT 密码 | MQTT 自动化登录密码。敏感。 |
| `mqtt.uuid` | 字符串 / `1` | 设备 UUID | MQTT Topic 和消息归属使用的门锁 UUID。 |
| `mqtt.timeout` | 数字 / `15` | MQTT 回复等待时间 | 单条命令等待匹配回复的秒数。 |
| `mqtt.keepalive` | 数字 / `30` | 无 | MQTT 批次长连接 Keep Alive 秒数。 |
| `mqtt.sessionReadyTimeout` | 数字 / `10` | 无 | 批次连接和订阅确认等待秒数。 |

### BLE 连接 `ble`

| 字段 | 类型 / 默认值 | 页面对应 | 用途 |
|---|---|---|---|
| `ble.searchSn` | 字符串 / 空 | 设备 UUID | 扫描时匹配广播设备；也是设备型号/固件能力判断依据。 |
| `ble.authKey` | 字符串 / 空 | BLE 认证秘钥 | 16 字节 HEX 或 16 位文本。页面明文输入，报告脱敏。敏感。 |
| `ble.timeout` | 数字 / `5` | BLE 回复等待时间 | 单条 BLE 命令等待 Notify 的秒数。 |
| `ble.scanTimeout` | 数字 / `8` | 无 | 每次 BLE 扫描持续秒数。 |

### BLE 配网 WiFi `ble.network`

| 字段 | 类型 / 默认值 | 页面对应 | 用途 |
|---|---|---|---|
| `ble.network.wifiSsid` | 字符串 / 空 | WiFi SSID | BLE“配置 WiFi 和 MQTT”下发的 WiFi 名称。 |
| `ble.network.wifiPassword` | 字符串 / 空 | WiFi 密码 | BLE 配网 WiFi 密码，页面明文显示。敏感。 |

### BLE 配网 MQTT `ble.mqtt`

这组字段写入门锁，只供 BLE 配网用例使用；与自动化工具自身连接 Broker 的 `mqtt.*` 不同。

| 字段 | 类型 / 默认值 | 页面对应 | 用途 |
|---|---|---|---|
| `ble.mqtt.host` | 字符串 / `127.0.0.1` | 配网 MQTT 地址 | 下发给门锁的 Broker 地址。 |
| `ble.mqtt.port` | 整数 / `1883` | 配网 MQTT 端口 | 下发给门锁的 Broker 端口。 |
| `ble.mqtt.username` | 字符串 / 空 | 配网 MQTT 用户名 | 下发给门锁的登录账号。 |
| `ble.mqtt.password` | 字符串 / 空 | 配网 MQTT 密码 | 下发给门锁的登录密码，页面明文显示。敏感。 |
| `ble.mqtt.qos` | 整数 / `0` | QoS | 下发给门锁的 MQTT QoS。 |
| `ble.mqtt.keepAlive` | 整数 / `60` | Keep Alive | 下发给门锁的 MQTT Keep Alive 秒数。 |
| `ble.mqtt.tls` | 整数 / `0` | TLS | `0` 关闭、`1` 开启，以设备协议支持为准。 |

### 机械臂 `robot`

| 字段 | 类型 / 默认值 | 页面对应 | 用途 |
|---|---|---|---|
| `robot.baseUrl` | 字符串 / `http://127.0.0.1:8877` | 机械臂服务地址 | 机械臂调试服务 HTTP 地址。安全限制为本机回环地址。 |
| `robot.openWorkflow` | 字符串 / `开门轨迹` | 开门流程 | 机械臂服务中已保存的开门流程名。 |
| `robot.closeWorkflow` | 字符串 / `关门轨迹` | 关门流程 | 机械臂服务中已保存的关门流程名。 |
| `robot.eventTimeout` | 数字 / `30` | 通行上报超时 | 物理闭环等待 MQTT/BLE 设备事件的秒数。 |
| `robot.stepTimeout` | 数字 / `45` | 单键动作超时 | 单个键盘按压动作最长等待秒数。 |
| `robot.workflowTimeout` | 数字 / `180` | 轨迹动作超时 | 开门、关门等保存流程最长等待秒数。 |

### 固件升级 `firmware`

| 字段 | 类型 / 默认值 | 页面对应 | 用途 |
|---|---|---|---|
| `firmware.reconnectTimeout` | 数字 / `300` | 升级完成等待时间 | 升级后等待设备恢复连接的秒数。 |
| `firmware.type0.url` | 字符串 / 空 | type=0 URL | 前锁/蓝牙固件 HTTP 下载地址，目标含义按设备型号变化。只支持 `http://`。 |
| `firmware.type0.md5` | 字符串 / 空 | type=0 MD5 | type=0 文件 32 位十六进制 MD5。 |
| `firmware.type1.url` | 字符串 / 空 | type=1 URL | 后锁固件 HTTP 下载地址；是否支持按设备型号判断。 |
| `firmware.type1.md5` | 字符串 / 空 | type=1 MD5 | type=1 文件 MD5。 |
| `firmware.type2.url` | 字符串 / 空 | type=2 URL | WiFi/英飞凌/触摸固件 HTTP 下载地址，目标含义按设备型号变化。 |
| `firmware.type2.md5` | 字符串 / 空 | type=2 MD5 | type=2 文件 MD5。 |

## 本机配置示例

复制 `config/local.example.json` 为 `config/local.json`，只填写需要覆盖的字段：

```json
{
  "mqtt": {
    "host": "192.168.1.10",
    "username": "automation",
    "password": "本机密码",
    "uuid": "设备UUID"
  },
  "ble": {
    "searchSn": "设备UUID",
    "authKey": "BLE认证秘钥"
  }
}
```

`config/local.json` 和真实环境配置不会进入 Git。页面保存值按环境名隔离；需要回到文件值时，清除浏览器中当前环境保存的页面配置。
