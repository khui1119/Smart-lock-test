export function formatBleStructuredPlain(payload) {
  if (Array.isArray(payload?.wifiList)) {
    if (!payload.wifiList.length) return "  WiFi 列表为空";
    return payload.wifiList
      .map((item, index) => `  ${index + 1}. SSID=${item.ssid || "-"}  BSSID=${item.bssid || "-"}  RSSI=${item.rssi ?? "-"}dBm  安全=${item.securityText || item.security}`)
      .join("\n");
  }
  if (payload?.networkEvent) {
    const event = payload.networkEvent;
    return `  网络状态上报: ${event.text || event.code || "-"}`;
  }
  if (payload?.networkState) {
    const state = payload.networkState;
    return [
      `  网络状态: ${state.text || state.code || "-"}`,
      `  MQTT 已连接: ${state.mqttConnected ? "是" : "否"}`,
      state.ip ? `  IP: ${state.ip}` : "",
      state.gateway ? `  网关: ${state.gateway}` : "",
      state.dns0 ? `  DNS: ${state.dns0}${state.dns1 ? ` / ${state.dns1}` : ""}` : "",
    ].filter(Boolean).join("\n");
  }
  return "";
}

export function blePlainText(payload, tlv) {
  const bytes = hexToBytes(tlv?.valueHex || "");
  if (!bytes.length) return "";
  const tag = tlv?.tag || "";
  const command = payload?.command || "";
  const ascii = bytes.every((value) => value >= 32 && value <= 126)
    ? String.fromCharCode(...bytes)
    : "";
  if (command === "0x01" && tag === "0x02" && ascii) return `设备版本: ${ascii}`;
  if (command === "0x01" && (tag === "0x08" || tag === "0x09") && ascii) {
    return `${tag === "0x08" ? "子设备版本" : "子设备版本 2"}: ${ascii}`;
  }
  if (command === "0x01" && tag === "0x10" && ascii) return `固件发布时间: ${ascii}`;
  if ((command === "0x01" || !command) && tag === "0x07" && bytes.length === 6) {
    return `MAC ${bytes.map((value) => value.toString(16).padStart(2, "0").toUpperCase()).join(":")}`;
  }
  if ((command === "0x01" || !command) && tag === "0x0B" && bytes.length === 1) return `电量 ${bytes[0]}%`;
  if (command === "0x17") {
    const labels = {
      "0x02": "WiFi SSID", "0x03": "WiFi 密码", "0x05": "MQTT 地址",
      "0x06": "MQTT 端口", "0x08": "MQTT 用户名", "0x09": "MQTT 密码",
      "0x0A": "MQTT QoS", "0x0B": "Keep Alive 秒数", "0x0C": "TLS",
    };
    const label = labels[tag];
    if (tag === "0x03" || tag === "0x09") return `${label}: ${ascii || "(空)"}`;
    if (["0x06", "0x0A", "0x0B", "0x0C"].includes(tag)) {
      return `${label}: ${bytes.reduce((sum, value, index) => sum + value * (256 ** index), 0)}`;
    }
    if (label && ascii) return `${label}: ${ascii}`;
  }
  return "";
}

export function hexToBytes(value) {
  const cleaned = String(value || "").replace(/[^0-9a-fA-F]/g, "");
  if (!cleaned || cleaned.length % 2) return [];
  const bytes = [];
  for (let index = 0; index < cleaned.length; index += 2) {
    bytes.push(Number.parseInt(cleaned.slice(index, index + 2), 16));
  }
  return bytes.some((item) => Number.isNaN(item)) ? [] : bytes;
}

export function bleTagName(tag) {
  const names = {
    "0x01": "主字段/状态", "0x02": "版本/参数/数据", "0x03": "类型/结果",
    "0x04": "控制/端口", "0x05": "键盘/索引", "0x06": "时间", "0x07": "时区",
    "0x08": "告警", "0x0D": "门状态", "0xFF": "全部",
  };
  return names[tag] ? `(${names[tag]})` : "";
}
