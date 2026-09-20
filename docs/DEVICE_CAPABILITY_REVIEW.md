# 设备能力核对

核对日期：2026-09-20。基于 `profiles/device_profiles.json`、能力目录和可见 BLE 用例注册表。
下表是配置声明，不等于实机验证；必须按固件版本重新验证。

## 已发布型号矩阵

| profile | 显示名 | 查询广播间隔 | 修改广播间隔 | 其余能力 |
|---|---|---|---|---|
| `001` | 001 | 支持 | 支持 | 按已发布版本及型号覆盖项 |
| `002` | 002 | 支持 | 支持 | 按已发布版本及型号覆盖项 |
| `004_FP` | 004_FP | 支持 | 不支持 | 按已发布版本及型号覆盖项 |
| `K004` | 004 | 支持 | 不支持 | 按已发布版本及型号覆盖项 |

`config.queryBleAdvertise` 要求 `configuration.ble_advertising`，
`config.setBleAdvertise` 要求 `configuration.ble_advertising.write`，二者独立。

## 全部能力矩阵（配置声明）

能力目录共有 96 项。为避免重复，矩阵采用“默认值 + 例外”表示，覆盖每一项：
四型号对所有未列为例外的能力均为 `supported`。

| 能力状态 | 型号 | 能力 ID |
|---|---|---|
| `unsupported` | 001、002、004_FP、K004 | `credential.nfc` |
| `unsupported` | 004_FP、K004 | `configuration.ble_advertising.write` |
| `unsupported` | 004_FP | `resource.type2` |
| `unsupported` | 002 | `device.binding.write` |
| `supported` | 001、002、004_FP、K004 | 其余配置目录能力（包括 `configuration.ble_advertising`） |

因此完整逐能力展开可由 `CAPABILITIES` 与上述默认/例外规则无歧义还原；没有把未实测能力擅自改为 `unknown`。

## 可见 BLE 用例与引用核对

当前注册表有 23 个可见 BLE 用例。构建时每个用例由
`required_capabilities_for_case` 产生 `requiredCapabilities`；离线测试覆盖全部
用例，并验证每个引用都存在于能力目录。前后端运行时使用同一份 profile catalog。

`bind.bindApp` 与 `bind.unbindApp` 保留历史 ID，显示为绑定设备/解绑设备，独立引用
`device.binding.write`：001、004、004_FP 支持，002 不支持。`appBinding.bind/unbind`
引用 `app.binding.write`，四个已发布型号都支持。`devInfo.queryBindStatus` 查询 APP 绑定状态，
继续引用 `device.binding.read`。依据为用户于 2026-09-20 明确确认的型号范围及请求/回复帧，
本次仅离线回放，未声称完成真机验证。

## 证据字段与 004_FP 观察记录

现有 profile 只有 `capabilityOverrides`、`finalCapabilities`、时间戳和 actor 等
字段，没有能可靠区分“协议文档依据、用户确认、设备实测、历史配置待核实”的
结构化 evidence/notes 字段。运行结果中的 `profileEvidence` 是执行时使用的型号版本和门禁依据，并非能力实测证明。现有“待确认”筛选表示支持状态为 `unknown`，也不等于“未实测”；页面已补充说明。因此本文件单独记录来源，不新增一套型号管理或自动改写已发布版本。

| 结论 | 依据 | 验证边界 |
|---|---|---|
| 004/004_FP 不支持修改广播间隔，其他现有型号支持 | 用户明确确认，已体现在型号配置中 | 004_FP 历史回放确有写入成功应答但回查不一致；不再下发写入验证 |
| 防拆用 tag `16`，绑定/解绑用 `22`/`20` | 用户提供工具验证帧 | 固件适用范围仍应保留；只有请求帧的样本不声称操作成功 |
| 查询指纹 `0x21` 可表示空结果；绑定 `0x01` 是错误 | 已有 004_FP 报告摘录及既有协议规则 | 脱敏样本用于离线回归，不等于修正后整套真机已通过 |
| 矩阵内其余支持状态 | 历史已发布配置声明 | 本次未取得逐型号、逐能力、逐固件的实测证据，不能全部标作已验证 |

用户提供的观察记录为：防拆 tag `16`；绑定命令
`22` 携带当前 SN、目标 SN 和 MAC（`D85F77` + 目标六位 SN）；解绑命令 `20`
携带当前 SN。APP 绑定/解绑操作为 `11`/`10`，携带当前 SN；查询 `01/05` 返回 `050101` 表示已绑定，
特殊短帧 `55AA0F0700000030FF0000FFC7` 表示未绑定，仅在该查询上下文适用。

## 待确认清单

- 按每个目标固件确认能力，尤其是查询返回编码、广播间隔单位及写入结果。
- 后续经授权实测时补录型号、固件版本、日期和脱敏请求/回复；004/004_FP 不安排广播写入操作。
- 保留用户已验证的设备绑定、APP 绑定和防拆字段；新固件变化时复核。绑定写入能力已按用户确认独立声明。
- 本次修改及离线验证未访问真实设备、broker、凭据或秘密配置。
