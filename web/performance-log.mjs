import { timestampLogLines } from "./log-time.mjs";
export const MAX_OUTPUT_LINES = 400;
const MAX_LINE_LENGTH = 600;
const BOTTOM_THRESHOLD_PX = 24;
const outputFollowState = new WeakMap();
const outputPendingText = new WeakMap();

export function uniqueSerialPorts(ports) {
  const seen = new Set();
  return (ports || []).filter((port) => {
    const key = String(port?.device || "").trim().toUpperCase();
    if (!key || seen.has(key)) return false;
    seen.add(key);
    return true;
  });
}

export function appendBoundedText(currentText, lines, maxLines = MAX_OUTPUT_LINES) {
  const receivedAt = new Date();
  const incoming = (lines || [])
    .map((line) => String(line ?? "").replaceAll("\r", ""))
    .flatMap((line) => line.split("\n"))
    .filter(Boolean)
    .map((line) => timestampLogLines(line, receivedAt))
    .map((line) => line.length > MAX_LINE_LENGTH ? `${line.slice(0, MAX_LINE_LENGTH)}…` : line);
  if (!incoming.length) return currentText;
  const initial = ["等待开始测试", "正在启动…"].includes(currentText) ? [] : String(currentText || "").split("\n").filter(Boolean);
  return [...initial, ...incoming].slice(-maxLines).join("\n");
}

function eventFailureLine(event) {
  const operation = event.operation || event.action || event.stage || event.type;
  const sequence = event.sequence == null ? "" : ` #${event.sequence}`;
  const reason = event.error || event.message;
  const errorCode = event.errorCode ?? event.code;
  const code = errorCode == null ? "" : `（code=${errorCode}）`;
  return `[失败] ${operation}${sequence}${reason ? `：${reason}` : ""}${code}`;
}

export function bleEventLines(event) {
  if (!event || typeof event !== "object") return [];
  if (["query-result", "actuator-result"].includes(event.type)) {
    if (event.success === false) return [eventFailureLine(event)];
    // Show the first workload cycle and periodic evidence of continued traffic.
    if (event.type === "query-result" && event.success === true &&
        (event.sequence <= 8 || event.sequence % 100 === 0)) {
      return [`[业务 #${event.sequence}] ${event.operation || "查询"} 成功，RTT ${Number(event.rttMs).toFixed(1)} ms`];
    }
    return [];
  }
  if (event.type === "rssi" || event.type === "tx-power" || event.type === "metric") return [];
  if (event.type === "progress") return [`[进度] ${event.message || event.stage || "测试进行中"}`];
  if (event.type === "sample") {
    const metrics = event.metrics || {};
    const total = Number(metrics.totalMs);
    return [`[样本 ${event.sample ?? "-"}]${Number.isFinite(total) ? ` 总时长 ${total.toFixed(0)} ms，扫描 ${metrics.scanMs ?? "未记录"} ms${event.manufacturerId == null ? "" : `，型号 0x${Number(event.manufacturerId).toString(16).padStart(4, "0")}`}` : " 已完成"}`];
  }
  if (event.type === "result") {
    const summary = event.summary || {};
    const succeeded = summary.querySucceeded ?? summary.succeeded;
    const failed = summary.queryFailed ?? summary.failed;
    const parts = [`状态 ${event.status || "完成"}`];
    if (summary.manufacturerId != null) parts.push(`型号 0x${Number(summary.manufacturerId).toString(16).padStart(4, "0")}`);
    if (summary.workloadMode) parts.push(({ "all-config-read-only": "只读配置查询", "mixed-business": "混合业务" }[summary.workloadMode] || `负载 ${summary.workloadMode}`));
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

function withPort(event, text) {
  return `${event.port ? `[${event.port}] ` : ""}${text}`;
}

export function bleConcurrencyEventLines(event) {
  if (!event || typeof event !== "object") return [];
  if (event.type === "concurrency-stage") {
    if (event.status === "starting") return [`[并发] ${event.concurrency ?? "-"} 个客户端开始测试`];
    const succeeded = event.clientsSucceeded ?? "-";
    const failed = event.clientsFailed ?? "-";
    const stopped = event.clientsStopped ?? 0;
    const querySucceeded = event.querySucceeded ?? "-";
    const queryFailed = event.queryFailed ?? "-";
    const loss = event.lossPercent == null ? "-" : `${event.lossPercent}%`;
    const label = event.status === "completed" ? "并发完成" : event.status === "stopped" ? "并发已停止" : "并发失败";
    return [`[${label}] 客户端成功 ${succeeded}，失败 ${failed}，自动停止 ${stopped}；心跳响应成功 ${querySucceeded}，失败 ${queryFailed}；心跳失败率 ${loss}`];
  }
  if (event.type === "concurrency-abort") return [`[并发] 整轮等待超时，正在停止尚未结束的客户端：${event.error || "测试失败"}`];
  if (event.type === "concurrency-retry") return [`[并发] 本轮全部客户端已结束，保留各自结果后开始第 ${event.attempt ?? "-"} 轮同步重试`];
  if (event.type === "client-serial-retry") return [withPort(event, `串口打开失败，准备第 ${event.attempt ?? "-"} 次尝试：${event.error || "未知错误"}`)];
  if (event.type === "client-ready-retry") return [withPort(event, `ESP32 仍在启动，保持串口连接并进行第 ${event.attempt ?? "-"} 次就绪确认`)];
  if (event.type === "client-close-timeout") return [withPort(event, "USB 串口驱动关闭超时；测试线程已安全退出")];
  if (event.type === "client-connect-delay") return [withPort(event, `保持并行扫描，发现目标后将连接请求错开 ${event.delaySeconds ?? "-"} 秒`)];
  if (event.type === "client-ready") {
    const version = event.firmwareVersion ? `（${event.firmwareVersion}）` : "";
    const compatibility = event.businessWorkloadSupported === false ? "，当前固件不支持并发业务流量和逐条心跳 RTT" : "";
    return [withPort(event, `ESP32 已就绪${version}${compatibility}`)];
  }
  if (event.type === "client-data-ready") return [withPort(event, "连接准备完成，等待其他客户端")];
  if (event.type === "client-data-start") return [withPort(event, "全部可用客户端统一开始数据测试")];
  if (event.type === "client-send") {
    const command = event.command || {};
    const detail = event.attempt
      ? `第 ${event.attempt} 次测试命令`
      : `测试命令（数据持续 ${command.requestedDurationSeconds ?? command.durationSeconds ?? "-"} 秒，心跳/业务间隔 ${command.queryIntervalMs ?? "-"} ms）`;
    return [withPort(event, `已发送${detail}`)];
  }
  if (event.type === "client-retry") {
    return [withPort(event, `准备第 ${event.attempt ?? "-"} 次重试：${event.error || event.message || "首次连接失败"}`)];
  }
  if (["client-error", "client-timeout"].includes(event.type)) {
    return [withPort(event, `[失败] ${event.error || "测试失败"}`)];
  }
  if (event.type === "client-serial-text") {
    return event.text ? [withPort(event, `串口数据帧损坏，已忽略且不计为锁指令失败：${event.text}`)] : [];
  }
  if (event.type !== "client-receive" || !event.event) return [];
  const received = event.event;
  if (["rssi", "metric"].includes(received.type)) return [];
  if (received.type === "progress" && ["stability", "data-ready"].includes(received.stage)) return [];
  if (received.type === "tx-power") {
    const actual = received.success === true && Number.isFinite(Number(received.actualTxPowerDbm))
      ? `${received.actualTxPowerDbm} dBm`
      : "未验证";
    return [withPort(event, `连接功率 ${actual}`)];
  }
  if (received.type === "error") {
    const code = received.code == null ? "" : `（code=${received.code}）`;
    return [withPort(event, `[失败] ${received.message || received.error || "测试失败"}${code}`)];
  }
  if (received.type === "initial-connect-retry") {
    return [withPort(event, `连接超时，等待 ${received.delayMs ?? "-"} ms 后进行第 ${received.attempt ?? "-"} 次尝试`)];
  }
  return bleEventLines(received).map((line) => withPort(event, line));
}

function isNearBottom(output) {
  return output.scrollHeight - output.scrollTop - output.clientHeight <= BOTTOM_THRESHOLD_PX;
}

function hasOutputSelection(output) {
  const selection = output?.ownerDocument?.getSelection?.();
  if (!selection || selection.isCollapsed) return false;
  return [selection.anchorNode, selection.focusNode]
    .some((node) => node && (node === output || output.contains?.(node)));
}

export function bindOutputAutoScroll(output) {
  if (!output || outputFollowState.has(output)) return;
  outputFollowState.set(output, isNearBottom(output));
  output.addEventListener("scroll", () => {
    outputFollowState.set(output, isNearBottom(output));
  }, { passive: true });
  output.ownerDocument?.addEventListener?.("selectionchange", () => {
    if (hasOutputSelection(output) || !outputPendingText.has(output)) return;
    const pending = outputPendingText.get(output);
    outputPendingText.delete(output);
    updateOutput(output, pending);
  });
}

export function updateOutput(output, text) {
  const nextText = text || "";
  if (hasOutputSelection(output)) {
    outputPendingText.set(output, nextText);
    return;
  }
  outputPendingText.delete(output);
  const shouldFollow = outputFollowState.get(output) ?? isNearBottom(output);
  output.textContent = nextText;
  if (!shouldFollow) return;
  output.scrollTop = output.scrollHeight;
  requestAnimationFrame(() => {
    if (outputFollowState.get(output) !== false) output.scrollTop = output.scrollHeight;
  });
}
