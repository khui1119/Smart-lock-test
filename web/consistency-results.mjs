import { summarizeResults, verdictStatus } from "./result-diagnostics.mjs";

export const escapeHtml = value => String(value ?? "").replace(/[&<>"']/g, char => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[char]);
const pretty = value => JSON.stringify(value, null, 2);

export function consistencyRecord(record, context = {}) {
  const timeline = (record.steps || []).map(step => {
    const result = step.result || {};
    const category = step.resultCategory || (step.passed ? "passed" : "verification-mismatch");
    const status = verdictStatus({ passed: step.passed, resultCategory: category });
    return {
      kind: step.protocol, label: `${step.name}｜${status}`,
      sent: result.published || result.sent || {}, received: result.received || [],
      replyTopic: result.replyTopic || (step.protocol === "mqtt" ? "access_device/v1/cmd/reply" : "BLE Notify"),
      elapsedMs: Number(result.elapsedMs || 0), error: step.error || result.error || "",
      status, expected: step.expected, actual: step.actual,
    };
  });
  const resultCategory = record.resultCategory === "failed" ? "verification-mismatch" : record.resultCategory || (record.passed ? "passed" : "verification-mismatch");
  return {
    id: record.id, name: record.title, category: record.category,
    status: verdictStatus({ passed: record.passed, resultCategory }), resultCategory,
    message: record.error || record.message || (record.passed ? "各步骤应答及跨协议回查均符合预期" : "步骤校验未通过"),
    error: record.error || "", elapsedMs: record.elapsedMs ?? timeline.reduce((sum, step) => sum + step.elapsedMs, 0),
    time: record.time || context.time || "", uuid: context.uuid || "", modelId: context.modelId || "",
    cmd: "BLE/MQTT 一致性", timeline,
  };
}

export function consistencySummary(records) {
  return summarizeResults(records.map(record => consistencyRecord(record)));
}

export function formatConsistencyStep(step) {
  const lines = [];
  if (step.kind === "mqtt") {
    lines.push(`发送 Topic：${step.sent.topic || "未发送"}`, "发送数据：", pretty(step.sent.payload || {}));
    lines.push(`接收 Topic：${step.replyTopic}`, `接收数据（${step.received.length} 条）：`);
    lines.push(step.received.length ? pretty(step.received.map(item => ({ topic: item.topic, payload: item.payload ?? item }))) : "未收到回复");
  } else {
    lines.push(`发送帧：${step.sent.payload?.outerRawHex || step.sent.payload?.rawHex || "未发送"}`);
    lines.push("接收帧与解析：");
    if (!step.received.length) lines.push("未收到回复");
    for (const item of step.received) {
      const payload = item.payload || item;
      lines.push(payload.outerRawHex || payload.rawHex || "无原始帧");
      const { outerRawHex, rawHex, ...decoded } = payload;
      lines.push(pretty(decoded));
    }
  }
  lines.push(`耗时：${step.elapsedMs} ms`);
  if (step.expected !== undefined) lines.push(`预期：${pretty(step.expected)}`);
  if (step.actual !== undefined) lines.push(`实际：${pretty(step.actual)}`);
  if (step.error) lines.push(`原因：${step.error}`);
  return lines.join("\n");
}

export function renderConsistencyDetail(record, context = {}) {
  const normalized = consistencyRecord(record, context);
  return `<p class="status ${record.passed ? "ok" : normalized.status === "失败" ? "bad" : "warn"}">${escapeHtml(normalized.status)} · ${escapeHtml(normalized.message)}</p>`
    + normalized.timeline.map((step, index) => `<section class="consistency-step"><h3>步骤 ${index + 1}｜${escapeHtml(step.label)}</h3><pre>${escapeHtml(formatConsistencyStep(step))}</pre></section>`).join("")
    + (!normalized.timeline.length ? '<p class="performance-hint">本用例未发送指令。</p>' : "");
}
