# 项目结构

## 后端

- `mqtt_visual_runner.py`：HTTP 路由、MQTT 执行和 MQTT 监听会话，只负责服务入口与模块组装。
- `automation/cases.py`：MQTT/BLE 用例目录、分类、标题、危险标记和执行顺序。新增或调整测试项只改这里。
- `automation/ble_runtime.py`：BLE 扫描、连接、认证、Notify、资源传输和 BLE 会话状态。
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
