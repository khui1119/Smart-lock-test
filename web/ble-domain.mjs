const DEFAULT_FIRMWARE_PROFILE = Object.freeze({
  type0: "主设备固件",
  type2: "子设备固件",
  supportsType2: true,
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

export function resolveBleFirmwareProfile(deviceType, profiles = {}) {
  const deviceId = normalizeBleDeviceId(deviceType);
  const fallback = profiles.default || DEFAULT_FIRMWARE_PROFILE;
  const selected = profiles[deviceId] || fallback;
  return {
    type0: String(selected.type0 || fallback.type0 || DEFAULT_FIRMWARE_PROFILE.type0),
    type2: String(selected.type2 || fallback.type2 || DEFAULT_FIRMWARE_PROFILE.type2),
    supportsType2: selected.supportsType2 !== false,
  };
}

export function bleCaseSupportedForDevice(item, deviceType, profiles = {}) {
  const profile = resolveBleFirmwareProfile(deviceType, profiles);
  return !(item?.id === "resource.type2.full" && !profile.supportsType2);
}

export function bleResourceFileType(caseId, preset = {}) {
  if (Object.hasOwn(preset, "fileType")) return Number(preset.fileType);
  const matched = String(caseId || "").match(/^resource\.type(\d+)\.full$/);
  return Number(matched?.[1] ?? 0);
}

export function judgeBleWifiList(caseId, payload = {}) {
  if (!["wifi.list", "wifi.listStrong"].includes(caseId)) return null;
  const list = payload?.wifiList;
  if (!Array.isArray(list)) {
    return {
      passed: false,
      code: payload?.status || "0x00",
      message: "WiFi 列表回复未完成解析",
    };
  }
  const belowThreshold = caseId === "wifi.listStrong"
    ? list.filter((entry) => Number(entry?.rssi) < -60).length
    : 0;
  return {
    passed: true,
    code: payload?.status || "0x00",
    message: belowThreshold
      ? `status=0x00，已解析 ${list.length} 条 WiFi，其中 ${belowThreshold} 条 RSSI 低于 -60dBm`
      : `status=0x00，已解析 ${list.length} 条 WiFi`,
  };
}
