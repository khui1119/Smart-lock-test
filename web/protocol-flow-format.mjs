import { formatLogTime } from "./log-time.mjs";
import { bleEmptyQueryMessage } from "./ble-domain.mjs";
import { blePlainText, formatBleStructuredPlain } from "./ble-plain-format.mjs";

export function formatMqttExchange(step) {
  return [
    "类型：MQTT 请求/回复",
    `发送 Topic：${step.sent?.topic || "-"}`,
    "发送数据：", JSON.stringify(step.sent?.payload || {}, null, 2),
    `接收 Topic：${step.replyTopic || "-"}`,
    `接收数据（${(step.received || []).length} 条，${Number(step.elapsedMs || 0)} ms）：`,
    JSON.stringify(step.received || [], null, 2),
    ...(step.error ? [`错误：${step.error}`] : []),
  ].join("\n");
}

export function formatBleExchange(step) {
  const action = String(step.label || "BLE 请求").replace(/^BLE\s+/, "");
  const sent = step.sent?.payload?.outerRawHex || step.sent?.payload?.rawHex;
  const lines = [`完整发送帧: ${sent || "无"}`, `解析：${sent ? `平台向设备发送${action}指令` : "未发送指令"}`, ""];
  const replies = (step.received || []).flatMap(item => item.messages || [item]);
  if (!replies.length) lines.push("完整返回帧: 无", `解析：设备未返回${action}应答`);
  for (const item of replies) {
    const payload = item.payload || item;
    const status = String(payload.status || "");
    const empty = bleEmptyQueryMessage(payload);
    const meaning = empty ? `设备返回${action}：${empty}` : status === "0x00"
      ? `设备返回${action}成功（status=0x00）`
      : status ? `设备返回${action}失败（status=${status}${payload.statusText ? `，${payload.statusText}` : ""}）`
      : `设备返回${action}应答，${payload.error || "缺少解析状态"}`;
    const plain = Array.isArray(payload.businessLines) ? payload.businessLines.join("；")
      : formatBleStructuredPlain(payload) || (payload.tlv || []).map(tlv => blePlainText(payload, tlv) || `${tlv.tag}：原始值 ${tlv.valueHex || "(空)"}`).join("；");
    lines.push(`完整返回帧: ${payload.outerRawHex || payload.rawHex || "无"}`, `解析：${meaning}${plain ? `；${plain.trim()}` : ""}`, "");
  }
  if (step.error) lines.push(`业务校验：${step.error}`);
  return lines.join("\n").trimEnd();
}

export function renderProtocolLog(container, entries) {
  container.replaceChildren();
  if (!entries.length) {
    const empty = document.createElement("p"); empty.className = "event-log-empty"; empty.textContent = "等待执行测试"; container.append(empty);
    return;
  }
  const labels = { ok: "完成", bad: "失败", warn: "进行中", info: "信息" };
  for (const entry of entries) {
    for (const line of String(entry.message ?? "").replaceAll("\r", "").split("\n")) {
      const row = document.createElement("div"); row.className = `event-log-entry ${entry.kind || "info"}`;
      const stamp = document.createElement("time");
      stamp.textContent = `[${formatLogTime(entry.time || new Date())}]`;
      const level = document.createElement("strong"); level.textContent = labels[entry.kind] || "信息";
      const message = document.createElement("span"); message.textContent = line;
      row.append(stamp, level, message); container.append(row);
    }
  }
  container.scrollTop = container.scrollHeight;
}
