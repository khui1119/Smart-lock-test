const DEFAULT_FIRMWARE_PROFILE = Object.freeze({
  type0: "主设备固件",
  type1: "WiFi 固件",
  type2: "子设备固件",
  supportsType2: true,
  capabilities: ["resource.type2"],
});

export function normalizeBleDeviceId(deviceType) {
  const normalized = String(deviceType || "").trim().toUpperCase().replaceAll("-", "_");
  const aliases = {
    L001: "001",
    L002: "002",
    K004_FP: "004_FP",
  };
  return aliases[normalized] || normalized;
}

export function bleBindingInputIssue(caseId, targetSn) {
  if (!["bind.bindApp", "bind.unbindApp"].includes(caseId)) return "";
  const target = String(targetSn || "").trim();
  if (!target) return "未填写绑定目标 SN，已跳过绑定/解绑，未发送设备命令";
  if (!/^[0-9a-f]{6}$/i.test(target)) return "绑定目标 SN 必须为 6 位十六进制字符，已跳过，未发送设备命令";
  return "";
}

export function resolveBleFirmwareProfile(deviceType, profiles = {}) {
  const deviceId = normalizeBleDeviceId(deviceType);
  const fallback = profiles.default || DEFAULT_FIRMWARE_PROFILE;
  const selected = profiles[deviceId] || fallback;
  const capabilities = Array.isArray(selected.capabilities)
    ? selected.capabilities.map(String)
    : (selected.supportsType2 === false ? [] : ["resource.type2"]);
  return {
    type0: String(selected.type0 || fallback.type0 || DEFAULT_FIRMWARE_PROFILE.type0),
    type1: String(selected.type1 || fallback.type1 || DEFAULT_FIRMWARE_PROFILE.type1),
    type2: String(selected.type2 || fallback.type2 || DEFAULT_FIRMWARE_PROFILE.type2),
    supportsType2: selected.supportsType2 !== false,
    capabilities,
  };
}

export function bleCaseSupportedForDevice(item, deviceType, profiles = {}) {
  const profile = resolveBleFirmwareProfile(deviceType, profiles);
  const supported = new Set(profile.capabilities);
  const required = Array.isArray(item?.requiredCapabilities)
    ? item.requiredCapabilities.map(String)
    : [];
  return required.every((capability) => supported.has(capability));
}

export function bleResourceFileType(caseId, preset = {}) {
  if (Object.hasOwn(preset, "fileType")) return Number(preset.fileType);
  const matched = String(caseId || "").match(/^resource\.type(\d+)\.full$/);
  return Number(matched?.[1] ?? 0);
}

function normalizeBleCode(value) {
  const text = String(value ?? "").trim();
  if (/^0x[0-9a-f]+$/i.test(text)) {
    return `0x${Number.parseInt(text.slice(2), 16).toString(16).padStart(2, "0").toUpperCase()}`;
  }
  if (/^\d+$/.test(text)) {
    return `0x${Number(text).toString(16).padStart(2, "0").toUpperCase()}`;
  }
  return text;
}

export function selectBleReplyPayload(payloads = [], command = "", acceptableStatuses = []) {
  const parsed = (payloads || []).filter(
    (payload) => payload && typeof payload === "object" && "status" in payload,
  );
  if (!parsed.length) return null;
  const expectedCommand = normalizeBleCode(command);
  const expectedStatuses = new Set((acceptableStatuses || []).map(normalizeBleCode));
  const commandMatches = expectedCommand
    ? parsed.filter((payload) => normalizeBleCode(payload.command) === expectedCommand)
    : [];
  return commandMatches.find((payload) => expectedStatuses.has(normalizeBleCode(payload.status)))
    || commandMatches[0]
    || parsed.find((payload) => expectedStatuses.has(normalizeBleCode(payload.status)))
    || parsed[0];
}

export function bleAbsenceStatusMeansMissing(payload = {}) {
  return ["0x13", "0x21"].includes(normalizeBleCode(payload?.status));
}

export function bleEmptyQueryMessage(payload = {}) {
  const command = normalizeBleCode(payload.command);
  const status = normalizeBleCode(payload.status);
  if (command === "0x13" && ["0x13", "0x21"].includes(status)) {
    return `status=${status}，未查询到匹配的白名单，按空结果处理`;
  }
  if (command === "0x14" && ["0x13", "0x26"].includes(status)) {
    return `status=${status}，未查询到匹配的通行记录，按空结果处理`;
  }
  return "";
}

export function judgeBleVerificationPayloads(payloads = [], request = {}, kind = "", expected = {}) {
  const command = request?.command ?? request?.cmd ?? "";
  const payload = selectBleReplyPayload(payloads, command, ["0x00", "0x13", "0x21"]);
  if (!payload) return { passed: false, message: "验证回复为空" };
  if (kind === "bleTlvEquals" && normalizeHexText(expected.valueHex)) {
    const actual = (payload.tlv || []).find((item) => normalizeBleCode(item.tag) === normalizeBleCode(expected.tag));
    if (actual && !normalizeHexText(actual.valueHex)) {
      return { passed: false, resultCategory: "malformed-reply", message: `设备返回成功状态，但 ${expected.tag} 未返回状态值，无法确认配置是否生效`, expected: expected.valueHex, actual: "(空)" };
    }
  }
  if (kind === "bleWifiListEmpty") {
    if (bleAbsenceStatusMeansMissing(payload)) return { passed: true };
    return Array.isArray(payload.wifiList) && payload.wifiList.length === 0
      ? { passed: true }
      : { passed: false, message: `WiFi 扫描关闭后仍返回 ${payload.wifiList?.length ?? "未知"} 条记录` };
  }
  if (!["bleContainsHex", "bleNotContainsHex"].includes(kind)) return null;
  const expectedHex = expected.valueHex
    ? normalizeHexText(expected.valueHex)
    : textToHex(expected.valueText);
  const expectedText = String(expected.valueText || "");
  const contains = blePayloadHexValues(payload).some((value) => value.includes(expectedHex))
    || Boolean(expectedText && JSON.stringify(payload).includes(expectedText));
  const label = expectedText || expected.valueHex || expectedHex;
  if (kind === "bleContainsHex") {
    return contains && !bleAbsenceStatusMeansMissing(payload)
      ? { passed: true } : { passed: false, message: `未找到 ${label}` };
  }
  if (bleAbsenceStatusMeansMissing(payload)) return { passed: true };
  return contains ? { passed: false, message: `${label} 仍存在` } : { passed: true };
}

export function judgeBleWifiList(caseId, payload = {}) {
  if (caseId !== "wifi.list") return null;
  const list = payload?.wifiList;
  if (!Array.isArray(list)) {
    return {
      passed: false,
      code: payload?.status || "0x00",
      resultCategory: "malformed-reply",
      message: "WiFi 列表回复未完成解析",
    };
  }
  return {
    passed: true,
    code: payload?.status || "0x00",
    message: `status=0x00，已解析 ${list.length} 条 WiFi`,
  };
}

function blePayloadHexValues(payload) {
  const values = [];
  const pushHex = (value) => {
    const normalized = normalizeHexText(value);
    if (normalized) values.push(normalized);
  };
  pushHex(payload?.dataHex);
  pushHex(payload?.rawHex);
  pushHex(payload?.outerRawHex);
  (payload?.tlv || []).forEach((item) => pushHex(item?.valueHex));
  return values;
}

function normalizeHexText(value) {
  const normalized = String(value || "").replace(/[^0-9a-fA-F]/g, "").toUpperCase();
  return normalized.length % 2 === 0 ? normalized : "";
}

function textToHex(text) {
  return [...String(text || "")]
    .map((char) => char.charCodeAt(0).toString(16).padStart(2, "0"))
    .join("")
    .toUpperCase();
}

// A configuration acknowledgement does not establish either network connection.
export function bleProvisionReplyMeaning(payload, raw = "") {
  const bytes = String(raw).replace(/\s+/g, "").toUpperCase();
  const command = payload?.command || (bytes.startsWith("55AA0F") ? `0x${bytes.slice(18, 20)}` : "");
  const status = payload?.status || (bytes.startsWith("55AA0F") ? `0x${bytes.slice(20, 22)}` : "");
  if (command === "0x17" && status === "0x00") {
    return "设备已接收 WiFi/MQTT 配置（status=0x00）；连接结果以网络状态上报为准";
  }
  const event = payload?.networkEvent;
  if (!event) return "";
  const wifiOnly = event.wifiConnected || ["0x04", "0x05", "0x06"].includes(event.code);
  return `设备上报${event.text || event.code || "未知网络状态"}${event.code ? `（code=${event.code}）` : ""}${wifiOnly && !event.mqttConnected ? "；WiFi 已连接，MQTT 尚未连接成功" : ""}`;
}

export function judgeBleCalibration(caseId, payload) {
  if (caseId !== "calibrate.autoLock") return null;
  const passed = payload?.command === "0x05" && payload.status === "0x00"
    && String(payload.dataHex || "").replace(/\s+/g, "").toUpperCase() === "0400";
  return { passed, code: payload?.status || "", message: passed ? "开关锁校准成功" : "开关锁校准失败或缺少 0400 校准确认" };
}

// Firmware TLV 05: flags (bit 0 APP, bit 1 device), link status, SN[6], MAC[6].
export function bleBindingStates(binding) {
  if (!binding) return null;
  const value = String(binding.valueHex || "").replace(/\s/g, "").toUpperCase();
  if (!/^(?:[0-9A-F]{2})+$/.test(value)) return null;
  const length = value.length / 2;
  if (binding.length !== undefined && Number(binding.length) !== length) return null;
  if (length === 1 && ["00", "01"].includes(value)) return { app: value, device: "" };
  if (length !== 14) return null;
  const flags = parseInt(value.slice(0, 2), 16);
  if (flags & ~3) return null;
  return { app: flags & 1 ? "01" : "00", device: flags & 2 ? "01" : "00" };
}

export function bleAppBindingState(binding) {
  return bleBindingStates(binding)?.app || "";
}
