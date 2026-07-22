# 项目结构

## 后端

- `mqtt_visual_runner.py`：HTTP 路由、MQTT 执行和 MQTT 监听会话，只负责服务入口与模块组装。
- `automation/cases.py`：MQTT/BLE 用例目录、分类、标题、危险标记和执行顺序。新增或调整测试项只改这里。
- `automation/ble_runtime.py`：BLE 扫描、连接、认证、Notify、资源传输和 BLE 会话状态。
- `automation/physical_runtime.py`：机械臂本地 HTTP 适配，以及 MQTT 密码开关门、开门超时、键盘关闭无上报、已删除密码失败通行、远程开关门和 BLE 一键开锁物理闭环会话。机械臂服务只允许访问 loopback 地址；BLE 连接复用 `automation/ble_runtime.py`，不复制传输实现。
- `automation/reporting.py`：MQTT/BLE 的 JSON、Markdown、HTML 报告保存与渲染。
- `mqtt_protocol.py`：MQTT 消息构造与协议校验，不包含 UI 或网络会话状态。
- `ble_protocol.py`：BLE 帧、TLV、BCC 和纯协议解析，不包含页面状态。

## 前端

- `web/app.js`：页面状态、DOM 渲染和测试流程编排。
- `web/domain.mjs`：固件版本提取、配置取值、升级/重启配置比较、权限结果和序列号匹配等纯业务规则。
- `web/crypto.mjs`：BLE 资源文件 MD5 计算。
- `web/index.html` / `web/styles.css`：页面结构和样式。

## 修改原则

1. 新增测试项放入 `automation/cases.py`，不要把用例字典写回 HTTP 入口。
2. 设备回复的业务判断优先写成 `web/domain.mjs` 中的纯函数，并补输入输出测试。
3. BLE 连接或资源流程只修改 `automation/ble_runtime.py`；帧格式只修改 `ble_protocol.py`。
4. 报告格式只修改 `automation/reporting.py`，不要在接口处理器里拼接 Markdown 或 HTML。
5. `mqtt_visual_runner.py` 不重新承载用例目录、BLE 会话类或报告模板。
6. 机械臂保持独立服务和独立标定数据；协议自动化只通过 `automation/physical_runtime.py` 调用公开 HTTP 接口，不复制机械臂运动控制代码。
7. MQTT 与 BLE 普通用例分别编排；只有业务规范明确要求跨协议触发的物理功能可由 `automation/physical_runtime.py` 组合。例如一键开锁使用 MQTT 设备 UUID 匹配 BLE 广播 SN，必须先建立 MQTT 常驻监听和 BLE 连接/认证，收到 BLE 成功回复后才能按键，再按时间边界匹配 MQTT 上报。数字 `0~9` 用例共享一个带心跳的批次 BLE 会话，单条失败不释放，整批结束后统一断开；物理动作仍必须恢复门关、锁关状态。
8. MQTT 用例归属由 `automation/cases.py` 的 `suites` 元数据和 `MQTT_FULL_FLOW_REPLACEMENTS` 统一生成：纯协议方案不含物理用例；全流程方案保留共享协议用例，并用物理闭环替代重复的普通成功项。前端只按元数据筛选，不维护第二份用例清单。

## MQTT 密码物理闭环边界

`web/app.js` 负责用例级生命周期：执行前配置快照、测试密码清理与新增回查、查询设备 `sysTime`、按规则生成允许/拒绝阶段、在阶段间删除并重新下发权限、核对全部限制字段、启动对应物理会话、结束后配置恢复和测试密码清理、报告合并。纯时间和星期计算保存在 `web/domain.mjs`；`weekRepeat` 使用 BIT0=周日到 BIT6=周六。次数权限必须在同一配置上连续消耗，不能在每次机械臂动作前重新新增。

`automation/physical_runtime.py` 负责单次物理阶段：先确认 MQTT 订阅，再执行动态按键、远程控制或明确允许的 BLE 触发，匹配并 ACK 对应上报、驱动开关门轨迹、执行负载保护、超时分类和取消。删除或规则失效后的密码必须匹配同 UUID、同 code 的 `access(type=0,result!=0)` 通行失败记录，不能以静默代替；远程开关门因“订阅必须早于指令”而由同一物理会话发送 MQTT 控制命令，命令回复按完整或设备截短的 `serialNo` 前缀关联。一键开锁物理用例在每条数字用例内临时创建带 15 秒心跳的 BLE 会话，等待 `0x06/status=0x00` 后才按键，结束时断开。机械臂项目继续负责坐标、键盘标定、轨迹执行和底层负载保护。
