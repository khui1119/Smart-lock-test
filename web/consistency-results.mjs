import { formatMqttExchange, formatBleExchange } from "./protocol-flow-format.mjs";
import { summarizeResults, verdictStatus } from "./result-diagnostics.mjs";

export const escapeHtml = value => String(value ?? "").replace(/[&<>"']/g, char => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[char]);
const pretty = value => JSON.stringify(value, null, 2);

export function consistencyRecord(record, context = {}) {
  const timeline = (record.steps || []).map(step => {
    const result = step.result || {};
    const category = step.resultCategory || (step.passed ? "passed" : "verification-mismatch");
    const status = verdictStatus({ passed: step.passed, resultCategory: category });
    return {
      kind: step.protocol, label: String(step.name || "协议步骤").replace(/^(BLE|MQTT)\s+/, ""),
      sent: result.published || result.sent || {}, received: result.received || [],
      replyTopic: result.replyTopic || (step.protocol === "mqtt" ? "access_device/v1/cmd/reply" : "BLE Notify"),
      elapsedMs: Number(result.elapsedMs || 0), error: step.error || result.error || "",
      status, expected: step.expected, actual: step.actual,
    };
  });
  const resultCategory = record.resultCategory === "failed" ? "verification-mismatch" : record.resultCategory || (record.passed ? "passed" : "verification-mismatch");
  const parameterText = record.parameters?.permissionCode ? `本次测试密码：${record.parameters.permissionCode}；` : record.parameters?.openTimeoutSeconds != null ? `本次开门超时：${record.parameters.openTimeoutSeconds} 秒；` : "";
  return {
    parameters: record.parameters || {},
    id: record.id, name: record.title, category: record.category,
    status: verdictStatus({ passed: record.passed, resultCategory }), resultCategory,
    message: parameterText + (record.error || record.message || (record.passed ? "各步骤应答及跨协议回查均符合预期" : "步骤校验未通过")),
    error: record.error || "", elapsedMs: record.elapsedMs ?? timeline.reduce((sum, step) => sum + step.elapsedMs, 0),
    time: record.time || context.time || "", uuid: context.uuid || "", modelId: context.modelId || "",
    cmd: "BLE/MQTT 一致性", timeline,
  };
}

export function consistencySummary(records) {
  return summarizeResults(records.map(record => consistencyRecord(record)));
}

export function formatConsistencyStep(step) {
  const text = step.kind === "mqtt" ? formatMqttExchange(step) : formatBleExchange(step);
  const mismatch = step.error ? [
    step.expected !== undefined ? `预期：${pretty(step.expected)}` : "",
    step.actual !== undefined ? `实际：${pretty(step.actual)}` : "",
  ].filter(Boolean).join("\n") : "";
  return text + (mismatch ? `\n${mismatch}` : "");
}

export function formatConsistencyFlow(record, context = {}) {
  return consistencyRecord(record, context).timeline.map((step, index) =>
    `步骤 ${index + 1}｜${step.label}\n${formatConsistencyStep(step)}`
  ).join("\n\n────────────────────────────────────────\n\n");
}

export function renderConsistencyDetail(record, context = {}) {
  const normalized = consistencyRecord(record, context);
  return `<p class="status ${record.passed ? "ok" : normalized.status === "失败" ? "bad" : "warn"}">${escapeHtml(normalized.status)} · ${escapeHtml(normalized.message)}</p>`
    + (normalized.timeline.length ? `<h3>完整执行流程</h3><pre class="consistency-flow">${escapeHtml(formatConsistencyFlow(record, context))}</pre>`
      : '<p class="performance-hint">本用例未发送指令。</p>');
}
