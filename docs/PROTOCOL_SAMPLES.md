# 脱敏协议样本与离线回归

样本位于 `tests/fixtures/ble_protocol_samples.json`，回归入口为 `tests/test_ble_protocol_samples.py`。测试不会连接门锁、BLE、MQTT 或机械臂。

```powershell
python -m pytest -q tests/test_ble_protocol_samples.py tests/test_result_diagnostics.py tests/test_device_capability_consistency.py
```

## 来源与范围

目前 8 个样本包括用户提供的绑定、解绑、绑定状态查询、防拆查询及回复，历史报告中的指纹空结果和绑定错误，以及广播间隔历史摘要和模拟回查不一致。`source` 标明手工验证帧、历史报告摘录或模拟来源；`provenance` 区分已有观察与 `synthetic`。未知型号或固件保留 `null`，SN 不用作型号名。

只有请求帧的样本标为 `request-only`，只验证构造是否与用户提供的字节一致，不证明设备执行成功。历史广播间隔写入不生成可执行指令；004/004_FP 的写入仍受现有型号能力门禁阻止。模拟不一致样本明确标记 `synthetic`。

回归调用生产构帧和解析函数，并把解析结果送入生产页面判定函数，检查命令匹配、状态码、TLV、空结果、错误状态、缺字段及回查不一致。损坏长度/BCC 的变体必须被解析器拒绝。结果分类另有页面与 JSON/HTML/Markdown 报告一致性回归。

## 新增样本

1. 填写唯一 `id`、操作、来源，以及确知的型号/固件；不要根据 SN 猜测型号。
2. 仅保留复现问题所需的请求、回复和预期解析。不要复制完整生产报告、认证密钥、真实凭证或 MQTT 配置。SN/MAC 使用测试值；更换字节后重新计算长度及校验，并说明哪些字节经过替换。
3. 未采集到的请求或回复填 `null`。模拟样本明确标记 `synthetic`；不得伪造实测回包。
4. 添加调用生产实现的断言，覆盖通过与失败分支，并运行上述离线检查。

当前保留的 `000004`/`000001` 是用户给出的测试帧标识，不含认证凭证。样本不会被自动发送到设备，也不会自动发布型号能力。
