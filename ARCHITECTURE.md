# 项目结构

## 后端

- `mqtt_visual_runner.py`：HTTP 路由、MQTT 执行和 MQTT 监听会话，只负责服务入口与模块组装。
- `automation/cases.py`：MQTT/BLE 用例目录、分类、标题、危险标记和执行顺序。新增或调整测试项只改这里。
- `automation/ble_runtime.py`：BLE 扫描、连接、认证、Notify、资源传输和 BLE 会话状态。
- `automation/physical_runtime.py`：机械臂本地 HTTP 适配、MQTT 通行监听和 MQTT 密码开关门物理闭环会话。只允许访问 loopback 地址，不承载 BLE 流程。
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
7. MQTT 与 BLE 的物理用例分别编排，不在一条用例中混用两种协议。物理动作开始前必须完成协议写入回查和事件订阅确认，结束后必须执行测试数据清理回查。

## MQTT 密码物理闭环边界

`web/app.js` 负责用例级生命周期：执行前清理、多组 MQTT 密码依次新增与查询验证、逐组启动物理会话、结束后清理和报告合并。`automation/physical_runtime.py` 只负责单组密码的物理阶段：机械臂预检、MQTT 通行及开锁/开门/关门/关锁事件监听与 ACK、动态密码与 OK、开门、关门、锁定键、负载失败分类和取消。机械臂项目继续负责坐标、键盘标定、轨迹执行和底层负载保护。
