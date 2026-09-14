export const MAX_OUTPUT_LINES = 400;
const MAX_LINE_LENGTH = 600;

export function appendBoundedText(currentText, lines, maxLines = MAX_OUTPUT_LINES) {
  const incoming = (lines || [])
    .map((line) => String(line ?? "").replaceAll("\r", ""))
    .flatMap((line) => line.split("\n"))
    .filter(Boolean)
    .map((line) => line.length > MAX_LINE_LENGTH ? `${line.slice(0, MAX_LINE_LENGTH)}…` : line);
  if (!incoming.length) return currentText;
  const initial = ["等待开始测试", "正在启动…"].includes(currentText) ? [] : String(currentText || "").split("\n").filter(Boolean);
  return [...initial, ...incoming].slice(-maxLines).join("\n");
}

function eventFailureLine(event) {
  const operation = event.operation || event.action || event.stage || event.type;
  const sequence = event.sequence == null ? "" : ` #${event.sequence}`;
  const reason = event.error || event.message;
  const code = event.code == null ? "" : `（code=${event.code}）`;
  return `[失败] ${operation}${sequence}${reason ? `：${reason}` : ""}${code}`;
}

export function bleEventLines(event) {
  if (!event || typeof event !== "object") return [];
  if (["query-result", "actuator-result"].includes(event.type)) {
    return event.success === false ? [eventFailureLine(event)] : [];
  }
  if (event.type === "rssi" || event.type === "tx-power" || event.type === "metric") return [];
  if (event.type === "progress") return [`[进度] ${event.message || event.stage || "测试进行中"}`];
  if (event.type === "sample") {
    const metrics = event.metrics || {};
    const total = Number(metrics.totalMs);
    return [`[样本 ${event.sample ?? "-"}]${Number.isFinite(total) ? ` 总时长 ${total.toFixed(0)} ms` : " 已完成"}`];
  }
  if (event.type === "result") {
    const summary = event.summary || {};
    const succeeded = summary.querySucceeded ?? summary.succeeded;
    const failed = summary.queryFailed ?? summary.failed;
    const parts = [`状态 ${event.status || "完成"}`];
    if (succeeded != null) parts.push(`成功 ${succeeded}`);
    if (failed != null) parts.push(`失败 ${failed}`);
    if (summary.averageRttMs != null) parts.push(`平均 RTT ${Number(summary.averageRttMs).toFixed(0)} ms`);
    return [`[结果] ${parts.join("，")}`];
  }
  if (["error", "disconnect", "reconnect", "reconnect-failure"].includes(event.type) || event.success === false) {
    return [eventFailureLine(event)];
  }
  return [];
}

export function updateOutput(output, text) {
  output.textContent = text || "";
  output.scrollTop = output.scrollHeight;
  requestAnimationFrame(() => { output.scrollTop = output.scrollHeight; });
}
