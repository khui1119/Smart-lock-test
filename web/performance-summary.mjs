function present(value) {
  return value !== null && value !== undefined && value !== "";
}

function rssiText(summary) {
  const rssi = summary?.wifiRssi;
  if (!rssi) return "";
  if (rssi.available) return `，锁端 WiFi RSSI ${rssi.rssiDbmAverage ?? "未返回"} dBm`;
  return `，锁端 WiFi RSSI 未采集（${rssi.error || "BLE 扫描未返回目标 SSID"}）`;
}

function rateValue(summary) {
  return summary?.averageRate?.value ?? summary?.lastRate?.value ?? summary?.deviceAverageRate?.value;
}

function rateText(summary, label = "吞吐") {
  const value = rateValue(summary);
  return present(value) ? `${label} ${value} Mbps` : `未解析到${label === "吞吐" ? "" : " "}${label}数据`;
}

export function wifiResultSummary(record) {
  const summary = record?.summary || {};
  const verdict = record?.evaluation?.message || "失败";
  const rssi = rssiText(summary);

  if (record?.testType === "ping") {
    return `${verdict}：接收 ${summary.received ?? 0}/${summary.sent ?? 0}，丢包 ${summary.lossPercent ?? "未统计"}%` +
      `${present(summary.averageMs) ? `，平均 ${summary.averageMs} ms` : ""}${rssi}`;
  }

  if (record?.testType === "udp") {
    const details = [rateText(summary)];
    if (present(summary.jitterMs)) details.push(`抖动 ${summary.jitterMs} ms`);
    if (present(summary.lossPercent)) details.push(`丢包 ${summary.lossPercent}%`);
    return `${verdict}：${details.join("，")}${rssi}`;
  }

  if (record?.testType === "tcp") {
    return `${verdict}：${rateText(summary)}${rssi}`;
  }

  if (record?.testType === "stress") {
    const ping = summary.ping || {};
    const details = [rateText(summary.tcp || {}, "TCP 吞吐")];
    if (present(ping.lossPercent)) details.push(`Ping 丢包 ${ping.lossPercent}%`);
    return `${verdict}：${details.join("，")}${rssi}`;
  }

  if (record?.testType === "mqtt-blocking") {
    const mqtt = summary.mqtt || {};
    const details = [
      `MQTT 回复 ${mqtt.received ?? 0}/${mqtt.sent ?? 0}`,
      `超时 ${mqtt.timedOut ?? 0}`,
    ];
    if (present(mqtt.lossPercent)) details.push(`丢失 ${mqtt.lossPercent}%`);
    details.push(rateText(summary.tcp || {}, "TCP 吞吐"));
    return `${verdict}：${details.join("，")}${rssi}`;
  }

  if (record?.testType === "mqtt-concurrency") {
    const mqtt = summary.mqtt || {};
    const details = [
      `请求 ${mqtt.totalRequests ?? 0}`,
      `成功 ${mqtt.succeeded ?? 0}`,
      `超时 ${mqtt.timedOut ?? 0}`,
      `TPS ${mqtt.tps ?? 0}`,
    ];
    if (present(mqtt.lossPercent)) details.push(`丢失 ${mqtt.lossPercent}%`);
    if (present(mqtt.p95RttMs)) details.push(`P95 RTT ${mqtt.p95RttMs} ms`);
    if (present(mqtt.crossedReplies)) details.push(`串包 ${mqtt.crossedReplies}`);
    return `${verdict}：${details.join("，")}${rssi}`;
  }

  if (record?.testType === "wifi-stability") {
    const ping = summary.ping || {};
    const mqtt = summary.mqtt || {};
    return `${verdict}：Ping 接收 ${ping.received ?? 0}/${ping.sent ?? 0}，丢包 ${ping.lossPercent ?? "未统计"}%；` +
      `MQTT 应答 ${mqtt.received ?? 0}/${mqtt.sent ?? 0}，超时 ${mqtt.timedOut ?? 0}${rssi}`;
  }

  return `${verdict}${rssi}`;
}
