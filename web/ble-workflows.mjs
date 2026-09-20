const PRIMARY_PASSWORD_LABEL = "123456";
const UPDATED_PASSWORD_LABEL = "Upd";
const REPLACED_PASSWORD_LABEL = "135790";
const PASSWORD_EFFECTIVE_TIME_LABEL = "246801";
const PASSWORD_COUNT_LABEL = "246802";
const PASSWORD_PERIOD_LABEL = "246803";
const PASSWORD_PERIOD_2_LABEL = "246804";
const PASSWORD_PERIOD_3_LABEL = "246805";
const PASSWORD_WEEK_LABEL = "246806";
const PASSWORD_COMBINED_LABEL = "246807";

const EXPECTED_CODES_BY_CASE = Object.freeze({
  "restore.reboot": "0x00",
  "restore.factoryConfig": "0x00",
  "whitelist.addPassword": "0x00|0x1F",
  "whitelist.addPassword.effectiveTime": "0x00|0x1F",
  "whitelist.addPassword.count": "0x00|0x1F",
  "whitelist.addPassword.period": "0x00|0x1F",
  "whitelist.addPassword.period2": "0x00|0x1F",
  "whitelist.addPassword.period3": "0x00|0x1F",
  "whitelist.addPassword.week": "0x00|0x1F",
  "whitelist.addPassword.combined": "0x00|0x1F",
  "whitelist.deletePassword": "0x00|0x13|0x21",
  "whitelist.updatePassword": "0x00|0x1F",
  "whitelist.replacePassword": "0x00|0x1F",
  "whitelist.queryPassword": "0x00|0x13|0x21",
  "whitelist.queryAll": "0x00|0x13|0x21",
  "whitelist.queryBluetooth": "0x00|0x13|0x21",
  "whitelist.queryFingerprint": "0x00|0x13|0x21",
  "whitelist.queryPhysicalPassword": "0x00|0x13|0x21",
  "whitelist.queryAllPasswords": "0x00|0x13|0x21",
  "whitelist.queryPrimaryAnyType": "0x00|0x13|0x21",
  "whitelist.queryPasswordNotFound": "0x00|0x13|0x21",
  "whitelist.queryUpdatedPassword": "0x00|0x13|0x21",
  "whitelist.queryReplacedPassword": "0x00|0x13|0x21",
  "whitelist.addPassword.effectiveTime.query": "0x00|0x13|0x21",
  "whitelist.addPassword.count.query": "0x00|0x13|0x21",
  "whitelist.addPassword.period.query": "0x00|0x13|0x21",
  "whitelist.addPassword.period2.query": "0x00|0x13|0x21",
  "whitelist.addPassword.period3.query": "0x00|0x13|0x21",
  "whitelist.addPassword.week.query": "0x00|0x13|0x21",
  "whitelist.addPassword.combined.query": "0x00|0x13|0x21",
  "access.queryRecords": "0x00|0x13|0x26",
  "access.queryBluetoothRecords": "0x00|0x13|0x26",
  "access.queryPasswordRecords": "0x00|0x13|0x26",
  "access.queryPasswordNamedRecords": "0x00|0x13|0x26",
  "access.queryTimeRangeRecords": "0x00|0x13|0x26",
  "access.deleteRecords": "0x00|0x13|0x26",
});

const VERIFICATION_SPECS = {
  "control.unlock": [
    {
      id: "devInfo.queryLockStatus",
      tag: "0x06",
      valueHex: "01",
      label: "查询确认锁体已开锁",
      timeoutMs: 12000,
      intervalMs: 2000,
    },
  ],
  "control.lock": [
    {
      id: "devInfo.queryLockStatus",
      tag: "0x06",
      valueHex: "00",
      label: "查询确认锁体已落锁",
      timeoutMs: 12000,
      intervalMs: 2000,
    },
  ],
  "control.cancel": { id: "control.queryResult", kind: "bleTlvExists", tag: "0x03", label: "查询确认控制结果已更新" },
  "appBinding.bind": { id: "devInfo.queryBindStatus", kind: "appBindingState", valueHex: "01", label: "查询确认 APP 已绑定" },
  "appBinding.unbind": { id: "devInfo.queryBindStatus", kind: "appBindingState", valueHex: "00", label: "查询确认 APP 未绑定" },
  "config.soundOn": { id: "config.querySound", tag: "0x02", valueHex: "01", label: "查询确认锁声音开启" },
  "config.soundOff": { id: "config.querySound", tag: "0x02", valueHex: "00", label: "查询确认锁声音关闭" },
  "config.autoUnlockOn": { id: "config.queryAutoUnlock", tag: "0x03", valueHex: "01", label: "查询确认自动开锁开启" },
  "config.autoUnlockOff": { id: "config.queryAutoUnlock", tag: "0x03", valueHex: "00", label: "查询确认自动开锁关闭" },
  "config.autoLockOn": { id: "config.queryAutoLock", tag: "0x04", valueHex: "01", label: "查询确认自动落锁开启" },
  "config.autoLockOff": { id: "config.queryAutoLock", tag: "0x04", valueHex: "00", label: "查询确认自动落锁关闭" },
  "config.autoLockDelay30s": { id: "config.queryAutoLock", tag: "0x04", valueHex: "0130750000", label: "查询确认自动落锁延时" },
  "config.keyboardOn": { id: "config.queryKeyboard", tag: "0x05", valueHex: "01", label: "查询确认键盘启用" },
  "config.keyboardOff": { id: "config.queryKeyboard", tag: "0x05", valueHex: "00", label: "查询确认键盘禁用" },
  "config.setBleAdvertise": { id: "config.queryBleAdvertise", tag: "0x08", label: "查询确认蓝牙广播间隔" },
  "config.alertsOn": { id: "config.queryAlerts", tag: "0x16", valueHex: "01", label: "查询确认防拆报警开启", timeoutMs: 3000, intervalMs: 500 },
  "config.alertsOff": { id: "config.queryAlerts", tag: "0x16", valueHex: "00", label: "查询确认防拆报警关闭", timeoutMs: 3000, intervalMs: 500 },
  "config.openTimeout15s": { id: "config.queryOpenTimeout", tag: "0x15", valueHex: "0F00", label: "查询确认开门超时" },
  "config.setTime": { id: "config.queryTime", kind: "bleTlvExists", tag: "0x06", label: "查询确认设备时间已返回" },
  "config.setTimezoneEast8": { id: "config.queryTimezone", tag: "0x07", valueHex: "08", label: "查询确认设备时区" },
  "whitelist.addPassword": { id: "whitelist.queryPassword", kind: "bleContainsHex", valueText: PRIMARY_PASSWORD_LABEL, label: "查询确认密码白名单已新增" },
  "whitelist.addBluetooth": { id: "whitelist.queryBluetooth", kind: "bleContainsHex", valueText: "1234567890", label: "查询确认蓝牙白名单已新增" },
  "whitelist.deletePassword": { id: "whitelist.queryPassword", kind: "bleNotContainsHex", code: "0x00|0x13|0x21", valueText: PRIMARY_PASSWORD_LABEL, label: "查询确认密码白名单已删除" },
  "whitelist.deleteFingerprint": { id: "whitelist.queryFingerprint", kind: "bleStatusOnly", code: "0x00|0x13|0x21", label: "查询确认指纹白名单删除后可正常查询" },
  "whitelist.deleteAll": { id: "whitelist.queryAll", kind: "bleNotContainsHex", code: "0x00|0x13|0x21", valueText: "123456", label: "查询确认白名单已清空" },
  "whitelist.updatePassword": { id: "whitelist.queryPassword", kind: "bleContainsHex", valueText: UPDATED_PASSWORD_LABEL, label: "查询确认密码白名单已更新" },
  "whitelist.replacePassword": { id: "whitelist.queryReplacedPassword", kind: "bleContainsHex", valueText: REPLACED_PASSWORD_LABEL, label: "查询确认密码白名单已替换" },
  "access.deleteRecords": { id: "access.queryRecords", kind: "bleStatusOnly", code: "0x00|0x13|0x26", label: "查询确认通行记录删除后可正常查询" },
  "net.configWifiMqtt": { id: "net.queryWifiMqtt", kind: "bleTlvContains", expectedTags: ["0x02", "0x05", "0x06"], label: "MQTT 连接成功后查询确认 WiFi/MQTT 配置" },
  "whitelist.addPassword.physical": { id: "whitelist.queryPhysicalPassword", kind: "bleContainsHex", valueText: "123456", label: "查询确认机械臂测试密码已新增" },
  "whitelist.deletePassword.physical": { id: "whitelist.queryPhysicalPassword", kind: "bleNotContainsHex", code: "0x00|0x13|0x21", valueText: "123456", label: "查询确认机械臂测试密码已删除" },
};
Object.assign(VERIFICATION_SPECS, {
  "whitelist.addPassword.effectiveTime": { id: "whitelist.addPassword.effectiveTime.query", kind: "bleContainsHex", valueText: PASSWORD_EFFECTIVE_TIME_LABEL, label: "查询确认生效时间密码权限已新增" },
  "whitelist.addPassword.count": { id: "whitelist.addPassword.count.query", kind: "bleContainsHex", valueText: PASSWORD_COUNT_LABEL, label: "查询确认次数生效密码权限已新增" },
  "whitelist.addPassword.period": { id: "whitelist.addPassword.period.query", kind: "bleContainsHex", valueText: PASSWORD_PERIOD_LABEL, label: "查询确认时段1生效密码权限已新增" },
  "whitelist.addPassword.period2": { id: "whitelist.addPassword.period2.query", kind: "bleContainsHex", valueText: PASSWORD_PERIOD_2_LABEL, label: "查询确认时段2生效密码权限已新增" },
  "whitelist.addPassword.period3": { id: "whitelist.addPassword.period3.query", kind: "bleContainsHex", valueText: PASSWORD_PERIOD_3_LABEL, label: "查询确认时段3生效密码权限已新增" },
  "whitelist.addPassword.week": { id: "whitelist.addPassword.week.query", kind: "bleContainsHex", valueText: PASSWORD_WEEK_LABEL, label: "查询确认周重复密码权限已新增" },
  "whitelist.addPassword.combined": { id: "whitelist.addPassword.combined.query", kind: "bleContainsHex", valueText: PASSWORD_COMBINED_LABEL, label: "查询确认全部周期组合密码权限已新增" },
});
Object.freeze(VERIFICATION_SPECS);

function workflowContext(options = {}) {
  return {
    presets: options.presets || {},
    buildRequest: options.buildRequest,
  };
}

function requireRequestBuilder(buildRequest) {
  if (typeof buildRequest !== "function") throw new TypeError("buildRequest 必须是函数");
  return buildRequest;
}

function cloneSpec(spec) {
  const cloned = { ...spec };
  if (Array.isArray(spec.expectedTags)) cloned.expectedTags = [...spec.expectedTags];
  return cloned;
}

export function bleExpectedCodeForCase(caseId) {
  return EXPECTED_CODES_BY_CASE[caseId] || "";
}

export function buildBlePreparationRequests(item, options = {}) {
  const { presets, buildRequest: rawBuildRequest } = workflowContext(options);
  const buildRequest = requireRequestBuilder(rawBuildRequest);
  const id = item?.id || "";
  const physicalPasswords = Array.isArray(presets[id]?.physicalPasswords)
    ? presets[id].physicalPasswords
    : [];
  if (item?.physicalScenario && physicalPasswords.length && id !== "whitelist.addPassword.physical") {
    return [{
      label: "准备机械臂测试密码 123456",
      acceptableCodes: ["0x00", "0x1E", "0x1F"],
      request: buildRequest("whitelist.addPassword.physical"),
      confirmation: {
        label: "查询确认机械臂测试密码",
        kind: "bleContainsHex",
        expected: { valueText: "123456" },
        request: buildRequest("whitelist.queryPhysicalPassword"),
      },
    }];
  }
  // Replace already carries the old credential in its request.  Do not send a
  // second add command here: some locks reject that legacy add frame with
  // status=0x11 even when the subsequent 0x18 replacement succeeds.
  if (id === "whitelist.replacePassword") return [];
  if (!["whitelist.deletePassword", "whitelist.updatePassword"].includes(id)) return [];
  return [{
    label: "确认旧密码白名单 123456 存在",
    acceptableCodes: ["0x00", "0x1E", "0x1F"],
    request: buildRequest("whitelist.addPassword"),
    confirmation: {
      label: "查询确认准备密码白名单",
      kind: "bleContainsHex",
      expected: { valueText: PRIMARY_PASSWORD_LABEL },
      request: buildRequest("whitelist.queryPassword"),
    },
  }];
}

export function buildBleVerificationRequests(item, options = {}) {
  const { presets, buildRequest: rawBuildRequest } = workflowContext(options);
  const buildRequest = requireRequestBuilder(rawBuildRequest);
  const protocolCaseId = presets[item?.id]?.protocolCaseId || item?.id;
  const rawSpec = VERIFICATION_SPECS[item?.id] || VERIFICATION_SPECS[protocolCaseId];
  if (!rawSpec) return [];
  return (Array.isArray(rawSpec) ? rawSpec : [rawSpec]).map((value) => {
    const spec = cloneSpec(value);
    if (item?.id === "config.setBleAdvertise") {
      const min = Number(options.bleAdvertiseMin || 1000);
      const max = Number(options.bleAdvertiseMax || 2000);
      spec.valueHex = [min, max].map((v) => v.toString(16).padStart(4, "0")).map((v) => v.slice(2) + v.slice(0, 2)).join("").toUpperCase();
    }
    return {
      label: spec.label,
      kind: spec.kind || "bleTlvEquals",
      expected: spec,
      request: buildRequest(spec.id),
      timeoutMs: Number(spec.timeoutMs || 0),
      intervalMs: Number(spec.intervalMs || 0),
    };
  });
}

export function buildBleRestorationRequests(item, options = {}) {
  const { presets, buildRequest: rawBuildRequest } = workflowContext(options);
  const buildRequest = requireRequestBuilder(rawBuildRequest);
  const specs = [];
  const needsPhysicalPasswordCleanup = item?.physicalScenario
    && Array.isArray(presets[item.id]?.physicalPasswords)
    && item.id !== "whitelist.deletePassword.physical";
  if (needsPhysicalPasswordCleanup) {
    specs.push({
      restoreId: "whitelist.deletePassword.physical",
      queryId: "whitelist.queryPhysicalPassword",
      kind: "bleNotContainsHex",
      code: "0x00|0x13|0x21",
      valueText: "123456",
      label: "清理机械臂测试密码 123456",
    });
  }
  return specs.map((spec) => ({
    label: spec.label,
    acceptableCodes: ["0x00", ...(spec.restoreId === "whitelist.deletePassword.physical" ? ["0x13", "0x21"] : [])],
    request: buildRequest(spec.restoreId),
    confirmation: spec.queryId ? {
      label: `${spec.label}后回查确认`,
      kind: spec.kind || "bleTlvEquals",
      expected: cloneSpec(spec),
      request: buildRequest(spec.queryId),
    } : null,
    confirmationDelayMs: 600,
  }));
}
