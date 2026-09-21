import { scopedStorageKey } from "./storage-scope.mjs";
import { wifiResultSummary } from "./performance-summary.mjs";
import { initBleMultiDevice } from "./ble-multi-device.mjs";
import { initWifiMultiDevice } from "./wifi-multi-device.mjs";
import { initWifiPerformanceDialogs } from "./wifi-performance-dialogs.mjs";
import { appendBoundedText, bindOutputAutoScroll, bleConcurrencyEventLines, bleEventLines, uniqueSerialPorts, updateOutput } from "./performance-log.mjs";
import { isBleTerminal, projectBleTask, restoreBleTask, selectBleTask } from "./ble-parallel-state.mjs";
import {
  hydrateMqttConnectionDefaults,
  readMqttConnection,
} from "./shared-connection-parameters.mjs";

const byId = (id) => document.getElementById(id);
const navButtons = [...document.querySelectorAll("[data-workspace]")];
const protocolWorkspace = byId("protocolWorkspace");
const consistencyWorkspace = byId("consistencyWorkspace");
const wifiWorkspace = byId("wifiPerformanceWorkspace");
const bleWorkspace = byId("blePerformanceWorkspace");
const reportAggregateWorkspace = byId("reportAggregateWorkspace");
const embeddedBrokerWorkspace = byId("embeddedBrokerWorkspace");
const userManagementWorkspace = byId("userManagementWorkspace");
const pageTitle = byId("pageTitle");
const subtitle = byId("subtitle");
const wifiOutput = byId("wifiPerformanceOutput");
const bleOutput = byId("blePerformanceOutput");
const wifiSession = { id: "", cursor: 0, record: null, panel: null, stopped: false };
const wifiRecords = {};
let wifiMultiController = null;
const bleSession = { id: "", cursor: 0, transmittedCursor: 0, record: null, panel: null, stopped: false };
let bleMultiController = null;
const bleConcurrencySession = { key: "", id: "", cursor: 0, record: null };
let bleConnected = false;
const BLE_CLIENT_STORAGE_KEY = scopedStorageKey("mqtt-protocol-automation.ble-client-id.v1");
const bleClientId = (() => {
  try {
    const existing = sessionStorage.getItem(BLE_CLIENT_STORAGE_KEY);
    if (existing) return existing;
    const value = `ble-client-${crypto.randomUUID ? crypto.randomUUID() : `${Date.now()}-${Math.random().toString(16).slice(2)}`}`;
    sessionStorage.setItem(BLE_CLIENT_STORAGE_KEY, value);
    return value;
  } catch (_) { return `ble-client-${Date.now()}`; }
})();
const bleTasks = new Map();
const PERFORMANCE_FORM_STORAGE_KEY = scopedStorageKey("mqtt-protocol-automation.performance-form.v1");
const BLE_SESSION_STORAGE_KEY = scopedStorageKey("mqtt-protocol-automation.ble-session.v1");
const PERFORMANCE_FORM_SENSITIVE_IDS = new Set(["blePerformanceAuthKey", "wifiMqttPassword", "wifiBlockingPassword", "wifiStabilityPassword"]);

function restorePerformanceForm() {
  try {
    const saved = JSON.parse((window.SMARTLOCK_STORAGE || window.localStorage).getItem(PERFORMANCE_FORM_STORAGE_KEY) || "{}");
    Object.entries(saved).forEach(([id, value]) => {
      if (PERFORMANCE_FORM_SENSITIVE_IDS.has(id)) return;
      const field = byId(id);
      if (field && typeof value === "string") field.value = value;
    });
  } catch (_) { /* Ignore unavailable or malformed browser storage. */ }
}

function savedPerformanceForm() {
  try { return JSON.parse((window.SMARTLOCK_STORAGE || window.localStorage).getItem(PERFORMANCE_FORM_STORAGE_KEY) || "{}"); }
  catch (_) { return {}; }
}

function savePerformanceForm() {
  try {
    const values = {};
    document.querySelectorAll("#wifiPerformanceWorkspace input, #wifiPerformanceWorkspace textarea, #wifiPerformanceWorkspace select, #blePerformanceWorkspace input, #blePerformanceWorkspace textarea, #blePerformanceWorkspace select").forEach((field) => {
      if (field.id && !PERFORMANCE_FORM_SENSITIVE_IDS.has(field.id)) values[field.id] = field.value;
    });
    (window.SMARTLOCK_STORAGE || window.localStorage).setItem(PERFORMANCE_FORM_STORAGE_KEY, JSON.stringify(values));
  } catch (_) { /* Ignore unavailable browser storage. */ }
}

function saveBleSessionState() {
  if (!bleSession.id || bleSession.mode === "multi") return;
  try {
    sessionStorage.setItem(BLE_SESSION_STORAGE_KEY, JSON.stringify({
      id: bleSession.id,
      cursor: bleSession.cursor,
      transmittedCursor: bleSession.transmittedCursor,
      panelId: bleSession.panel?.id || "",
      mode: "single",
    }));
  } catch (_) { /* Ignore unavailable browser storage. */ }
}

function restoreBleSessionState() {
  try {
    const saved = JSON.parse(sessionStorage.getItem(BLE_SESSION_STORAGE_KEY) || "null");
    const panel = saved?.panelId ? byId(saved.panelId) : null;
    if (!saved?.id || !panel || saved.mode !== "single") return;
    Object.assign(bleSession, {
      id: saved.id,
      cursor: Math.max(0, Number(saved.cursor) || 0),
      transmittedCursor: Math.max(0, Number(saved.transmittedCursor) || 0),
      record: null,
      panel,
      stopped: false,
      mode: "single",
    });
    updateOutput(bleOutput, "正在恢复测试会话…");
    setBleRunning(panel, true);
    pollBleSession();
  } catch (_) { /* Ignore unavailable or malformed browser storage. */ }
}

async function postJson(path, body = {}) {
  if (path.includes("/api/performance/ble")) body = { clientId: bleClientId, ...body };
  let response;
  try {
    response = await fetch(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  } catch (error) {
    const serviceError = new Error("无法连接本地测试服务，请确认服务已启动后重试", { cause: error });
    serviceError.transient = true;
    throw serviceError;
  }
  let payload;
  try {
    payload = await response.json();
  } catch (error) {
    const serviceError = new Error(`本地测试服务返回了无效响应（HTTP ${response.status}）`, { cause: error });
    serviceError.transient = true;
    throw serviceError;
  }
  if (!response.ok || payload.ok === false) throw new Error(payload.error || `请求失败：HTTP ${response.status}`);
  return payload;
}
function setWorkspace(workspace) {
  protocolWorkspace.classList.toggle("hidden", !["mqtt", "ble"].includes(workspace));
  consistencyWorkspace.classList.toggle("hidden", workspace !== "consistency");
  wifiWorkspace.classList.toggle("hidden", workspace !== "wifi-performance");
  bleWorkspace.classList.toggle("hidden", workspace !== "ble-performance");
  reportAggregateWorkspace.classList.toggle("hidden", workspace !== "report-aggregate");
  embeddedBrokerWorkspace.classList.toggle("hidden", workspace !== "embedded-broker");
  userManagementWorkspace.classList.toggle("hidden", workspace !== "user-management");
  navButtons.forEach((button) => button.classList.toggle("active", button.dataset.workspace === workspace));
  if (workspace === "wifi-performance") {
    ["mqtt-blocking", "mqtt-concurrency", "wifi-stability"].forEach((group) => hydrateMqttConnectionDefaults(group));
    pageTitle.textContent = "WiFi 性能测试";
    subtitle.textContent = "Ping、iperf2 TCP/UDP、WiFi压测、MQTT消息堵塞和业务并发";
  }
  if (workspace === "ble-performance") { pageTitle.textContent = "蓝牙性能测试"; subtitle.textContent = "ESP32执行连接计时、稳定性、循环连接和压测"; }
  if (workspace === "report-aggregate") { pageTitle.textContent = "报告汇总"; subtitle.textContent = "汇总 BLE 与 WiFi 性能报告"; }
  if (workspace === "consistency") { pageTitle.textContent = "BLE/MQTT 一致性验证"; subtitle.textContent = "配置与权限跨协议验证，逐步查看发送、回复和校验结果"; }
  if (workspace === "embedded-broker") { pageTitle.textContent = "MQTT Broker"; subtitle.textContent = "Mosquitto 运行管理、客户端状态与原生链路耗时追踪"; }
  if (workspace === "user-management") { pageTitle.textContent = "用户管理"; subtitle.textContent = "创建账号、调整角色和重置密码"; }
  window.dispatchEvent(new CustomEvent("platform-workspace-change", { detail: { workspace } }));
}
navButtons.forEach((button) => button.addEventListener("click", (event) => {
  if (!event.defaultPrevented) setWorkspace(button.dataset.workspace);
}));
function bindPerformanceTabs(workspace) {
  const buttons = [...workspace.querySelectorAll("[data-performance-panel]")];
  const pages = [...workspace.querySelectorAll("[data-performance-page]")];
  buttons.forEach((button) => button.addEventListener("click", () => { buttons.forEach((item) => item.classList.toggle("active", item === button)); pages.forEach((page) => page.classList.toggle("hidden", page.id !== button.dataset.performancePanel)); }));
}
function wifiCommon() { return { iperfPath: byId("wifiIperfPath").value, lockWifiSsid: byId("wifiLockRssiSsid").value, wifiRssiIntervalSeconds: Number(byId("wifiLockRssiInterval")?.value) || 5, bleSessionId: window.sharedBleSessionId || "" }; }
function pingConfig() { return { ...wifiCommon(), testType: "ping", host: byId("wifiPingHost").value, size: Number(byId("wifiPingSize").value), count: Number(byId("wifiPingCount").value), thresholds: { maxAverageMs: Number(byId("wifiPingMaxAverage").value), maxLossPercent: Number(byId("wifiPingMaxLoss").value) }, scenario: byId("wifiPingScenario").value }; }
function tcpConfig() { return { ...wifiCommon(), testType: "tcp", host: byId("wifiTcpHost").value, port: Number(byId("wifiTcpPort").value), duration: Number(byId("wifiTcpDuration").value), parallel: Number(byId("wifiTcpParallel").value), interval: Number(byId("wifiTcpInterval").value), thresholds: { minThroughput: Number(byId("wifiTcpMinThroughput").value), minPeakThroughput: Number(byId("wifiTcpMinPeakThroughput").value) }, scenario: byId("wifiTcpScenario").value, deviceOutput: byId("wifiTcpDeviceOutput")?.value || "" }; }
function udpConfig() { return { ...wifiCommon(), testType: "udp", host: byId("wifiUdpHost").value, port: Number(byId("wifiUdpPort").value), bandwidth: byId("wifiUdpBandwidth").value, duration: Number(byId("wifiUdpDuration").value), interval: Number(byId("wifiUdpInterval").value), thresholds: { minThroughput: Number(byId("wifiUdpMinThroughput").value), maxJitterMs: Number(byId("wifiUdpMaxJitter").value), maxLossPercent: Number(byId("wifiUdpMaxLoss").value) }, scenario: byId("wifiUdpScenario").value, deviceOutput: byId("wifiUdpDeviceOutput").value }; }
function syncedDuration(durationId, countId) { const duration = Math.max(1, Math.trunc(Number(byId(durationId).value) || 1)); byId(countId).value = String(duration); return duration; }
function stressConfig() { const duration = syncedDuration("wifiStressDuration", "wifiStressPingCount"); return { ...wifiCommon(), testType: "stress", host: byId("wifiStressHost").value, port: Number(byId("wifiStressPort").value), duration, parallel: Number(byId("wifiStressParallel").value), interval: Number(byId("wifiStressInterval").value), pingSize: Number(byId("wifiStressPingSize").value), pingCount: duration, thresholds: { maxAverageMs: Number(byId("wifiStressPingMaxAverage").value), maxLossPercent: Number(byId("wifiStressPingMaxLoss").value), minThroughput: Number(byId("wifiStressMinThroughput").value) }, scenario: byId("wifiStressScenario").value, deviceOutput: byId("wifiStressDeviceOutput")?.value || "" }; }
function mqttBlockingConfig() { const duration = syncedDuration("wifiBlockingDuration", "wifiBlockingPingCount"); return { ...wifiCommon(), testType: "mqtt-blocking", host: byId("wifiBlockingHost").value, port: Number(byId("wifiBlockingPort").value), duration, parallel: Number(byId("wifiBlockingParallel").value), interval: Number(byId("wifiBlockingInterval").value), pingSize: Number(byId("wifiBlockingPingSize").value), pingCount: duration, mqttIntervalMs: Number(byId("wifiBlockingIntervalMs").value), mqttTimeoutMs: Number(byId("wifiBlockingTimeoutMs").value), thresholds: { maxMqttRttMs: Number(byId("wifiBlockingMaxRtt").value), maxMqttLossPercent: Number(byId("wifiBlockingMaxLoss").value), maxAverageMs: Number(byId("wifiBlockingPingMaxAverage").value), maxLossPercent: Number(byId("wifiBlockingPingMaxLoss").value), minThroughput: Number(byId("wifiBlockingMinThroughput").value) }, mqtt: readMqttConnection("mqtt-blocking"), scenario: byId("wifiBlockingScenario").value, deviceOutput: byId("wifiBlockingDeviceOutput")?.value || "" }; }
function mqttConcurrencyConfig() { return { ...wifiCommon(), testType: "mqtt-concurrency", concurrencyStages: byId("wifiMqttStages").value, stageRounds: Number(byId("wifiMqttStageRounds").value), clientIntervalMs: Number(byId("wifiMqttIntervalMs").value), requestTimeoutMs: Number(byId("wifiMqttTimeoutMs").value), thresholds: { maxMqttP95RttMs: Number(byId("wifiMqttMaxRtt").value), maxMqttLossPercent: Number(byId("wifiMqttMaxLoss").value), maxCrossedReplies: Number(byId("wifiMqttMaxCrossed").value) }, mqtt: readMqttConnection("mqtt-concurrency"), scenario: byId("wifiMqttScenario").value }; }
function wifiStabilityConfig() { return { ...wifiCommon(), testType: "wifi-stability", duration: Number(byId("wifiStabilityDuration").value) * 60, businessMinIntervalMinutes: Number(byId("wifiStabilityBusinessMinInterval").value), businessMaxIntervalMinutes: Number(byId("wifiStabilityBusinessMaxInterval").value), mqttProbeTimeoutMs: Number(byId("wifiStabilityProbeTimeoutMs").value), thresholds: { maxMqttRttMs: Number(byId("wifiStabilityMaxMqttRtt").value), maxBusinessFailureRate: Number(byId("wifiStabilityMaxBusinessFailure").value), maxDeviceDisconnects: Number(byId("wifiStabilityMaxDeviceDisconnects").value) }, mqtt: readMqttConnection("wifi-stability"), scenario: byId("wifiStabilityScenario").value }; }
function wifiConfig(type) { return ({ ping: pingConfig, tcp: tcpConfig, udp: udpConfig, stress: stressConfig, "mqtt-blocking": mqttBlockingConfig, "mqtt-concurrency": mqttConcurrencyConfig, "wifi-stability": wifiStabilityConfig })[type](); }
function previewCommands() { const p = pingConfig(); byId("wifiPingCommand").textContent = `ping ${p.host} -l ${p.size} -n ${p.count}`; const t = tcpConfig(); byId("wifiTcpCommand").textContent = `iperf -c ${t.host} -p ${t.port} -P ${t.parallel} -t ${t.duration} -i ${t.interval}`; const u = udpConfig(); byId("wifiUdpCommand").textContent = `iperf -c ${u.host} -u -p ${u.port} -b ${u.bandwidth} -t ${u.duration} -i ${u.interval}`; const s = stressConfig(); byId("wifiStressCommand").textContent = `iperf -c ${s.host} -p ${s.port} -P ${s.parallel} -t ${s.duration} -i ${s.interval}\nping ${s.host} -l ${s.pingSize} -n ${s.pingCount}`; const b = mqttBlockingConfig(); byId("wifiBlockingCommand").textContent = `iperf -c ${b.host} -p ${b.port} -P ${b.parallel} -t ${b.duration} -i ${b.interval}\nping ${b.host} -l ${b.pingSize} -n ${b.pingCount}\nMQTT 持续 ${b.duration} 秒，间隔 ${b.mqttIntervalMs} ms`; byId("wifiMqttCommand").textContent = `MQTT 虚拟客户端同步起跑阶梯：${byId("wifiMqttStages").value.replaceAll(",", " → ")}`; }
function wifiControls(panel) { return { state: panel.querySelector("[data-performance-state]"), message: panel.querySelector("[data-performance-message]"), run: panel.querySelector("[data-performance-run]"), stop: panel.querySelector("[data-performance-stop]"), exportButton: panel.querySelector("[data-performance-export]") }; }
function setWifiRunning(panel, running) { const controls = wifiControls(panel); wifiWorkspace.querySelectorAll("[data-performance-run]").forEach((b) => { b.disabled = running; }); controls.stop.disabled = !running; controls.exportButton.disabled = running || !wifiSession.record; }
function appendLines(output, lines) { if (!lines?.length) return; updateOutput(output, appendBoundedText(output.textContent, lines)); }
function stateLabel(state) { return ({ starting: "准备中", running: "运行中", stopping: "停止中", completed: "已完成", failed: "失败", stopped: "已停止" })[state] || state || "未运行"; }
function formatSeconds(milliseconds) {
  const value = Number(milliseconds);
  return Number.isFinite(value) ? `${(value / 1000).toFixed(2)} s` : "-";
}
function formatMilliseconds(milliseconds) {
  const value = Number(milliseconds);
  return Number.isFinite(value) ? `${value.toFixed(0)} ms` : "-";
}
function msThreshold(id, fallback) {
  const value = Number(byId(id)?.value);
  return Number.isFinite(value) ? value : fallback;
}
async function pollWifiSession() { if (!wifiSession.id || wifiSession.stopped) return; try { const p = await postJson("/api/performance/wifi/poll", { sessionId: wifiSession.id, cursor: wifiSession.cursor }); wifiSession.cursor = p.cursor; appendLines(wifiOutput, p.lines); const c = wifiControls(wifiSession.panel); c.state.textContent = stateLabel(p.state); if (["completed", "failed", "stopped"].includes(p.state)) { wifiSession.record = p.record || null; if (p.error) appendLines(wifiOutput, [`[system] ${p.error}`]); if (wifiSession.record?.testType) { wifiRecords[wifiSession.record.testType] = wifiSession.record; updateWifiSuiteExport(); } setWifiRunning(wifiSession.panel, false); c.state.textContent = p.state === "completed" ? wifiResultSummary(wifiSession.record) : (p.error || stateLabel(p.state)); return; } setTimeout(pollWifiSession, 500); } catch (e) { appendLines(wifiOutput, [`[system] ${e.message}`]); wifiControls(wifiSession.panel).state.textContent = e.message; setWifiRunning(wifiSession.panel, false); } }
function showWifiStartError(panel, error) {
  const message = `启动失败：${error}`;
  const controls = wifiControls(panel);
  controls.state.textContent = "未启动";
  if (controls.message) controls.message.textContent = message;
  wifiOutput.textContent = message;
  setWifiRunning(panel, false);
}
async function startWifiTest(type, panel) {
  if (wifiSession.id && !wifiSession.record) return;
  const config = wifiConfig(type);
  const useMultiDevice = Boolean(wifiMultiController?.hasConfiguredDevices());
  if (!useMultiDevice && config.bleSessionId && !String(config.lockWifiSsid || "").trim()) {
    showWifiStartError(panel, "请填写锁端 WiFi SSID，用于 BLE 扫描采集 RSSI");
    byId("wifiLockRssiSsid")?.focus();
    return;
  }
  Object.assign(wifiSession, { id: "", cursor: 0, record: null, panel, stopped: false, mode: useMultiDevice ? "multi" : "single" });
  const controls = wifiControls(panel);
  if (controls.message) controls.message.textContent = "";
  wifiOutput.textContent = "正在启动…";
  setWifiRunning(panel, true);
  try {
    if (useMultiDevice) {
      const payload = await wifiMultiController.start(config);
      wifiSession.id = payload.sessionId;
      return;
    }
    const payload = await postJson("/api/performance/wifi/start", config);
    wifiSession.id = payload.sessionId;
    const startupMessages = {
      "mqtt-blocking": "正在启动；实时日志将按 MQTT发送、MQTT接收、TCP（电脑端/设备端）、Ping 分类显示",
      "mqtt-concurrency": "正在启动；实时日志将按并发档位、客户端、MQTT发送、MQTT接收分类显示",
    };
    wifiOutput.textContent = startupMessages[type] || `$ ${payload.command}`;
    pollWifiSession();
  } catch (error) {
    showWifiStartError(panel, error.message);
  }
}
async function stopWifiTest() { if (!wifiSession.id) return; if (wifiSession.mode === "multi") { await wifiMultiController.stop(); return; } await postJson("/api/performance/wifi/stop", { sessionId: wifiSession.id }); wifiSession.stopped = false; pollWifiSession(); }
function scenarioFieldId(record) { const testType = ["ble-multi", "wifi-multi"].includes(record?.testType) ? record?.config?.sourceTestType : record?.testType; return ({ ping: "wifiPingScenario", tcp: "wifiTcpScenario", udp: "wifiUdpScenario", stress: record?.kind === "ble-performance" ? "bleStressScenario" : "wifiStressScenario", "mqtt-blocking": "wifiBlockingScenario", "mqtt-concurrency": "wifiMqttScenario", "wifi-stability": "wifiStabilityScenario", timing: "bleTimingScenario", stability: "bleStabilityScenario", cycle: "bleCycleScenario", parametersweep: "bleSweepScenario", "ble-concurrency": "bleConcurrencyScenario" })[testType] || ""; }
async function exportRecord(record, output) { if (!record) return; const field = byId(scenarioFieldId(record)); const scenario = String(field?.value ?? record.config?.scenario ?? "").trim(); if (!scenario) { output.textContent = "导出前必须填写测试场景"; field?.focus(); return; } record.config = { ...(record.config || {}), scenario }; if (record.testType === "tcp") record.config.deviceOutput = byId("wifiTcpDeviceOutput")?.value || record.config.deviceOutput || ""; if (record.testType === "stress") record.config.deviceOutput = byId("wifiStressDeviceOutput")?.value || record.config.deviceOutput || ""; if (record.testType === "mqtt-blocking") record.config.deviceOutput = byId("wifiBlockingDeviceOutput")?.value || record.config.deviceOutput || ""; if (record.testType === "udp") record.config.deviceOutput = byId("wifiUdpDeviceOutput")?.value || record.config.deviceOutput || ""; output.textContent = "正在导出报告"; try { const p = await postJson("/api/performance/report", { record }); output.textContent = `汇总报告已导出：${p.html}`; window.open(p.viewUrl, "_blank", "noopener"); } catch (e) { output.textContent = e.message; } }
function updateWifiSuiteExport() { const button = byId("wifiExportAll"); if (button) button.disabled = !["ping", "tcp", "udp"].every((type) => wifiRecords[type]); }
async function exportWifiSuite() { const output = byId("wifiAggregateMessage"); const types = ["ping", "tcp", "udp"]; const missing = types.filter((type) => !wifiRecords[type]); if (missing.length) { output.textContent = `请先完成：${missing.join("、")}`; return; } const records = types.map((type) => { const original = wifiRecords[type]; const scenarioId = scenarioFieldId(original); const config = { ...(original.config || {}), scenario: String(byId(scenarioId)?.value ?? original.config?.scenario ?? "").trim() }; if (type === "tcp") config.deviceOutput = byId("wifiTcpDeviceOutput")?.value || config.deviceOutput || ""; if (type === "udp") config.deviceOutput = byId("wifiUdpDeviceOutput")?.value || config.deviceOutput || ""; return { ...original, config }; }); const missingScenario = records.filter((record) => !String(record.config?.scenario || "").trim()); if (missingScenario.length) { output.textContent = "导出总报告前，Ping、TCP、UDP的测试场景都必须填写"; return; } const missingDeviceOutput = records.filter((record) => ["tcp", "udp"].includes(record.testType) && !String(record.config?.deviceOutput || "").trim()); if (missingDeviceOutput.length) { output.textContent = "请填写设备端结果"; return; } output.textContent = "正在导出WiFi总报告"; const record = { kind: "wifi-performance-suite", testType: "wifi-suite", config: { scenario: "Ping、TCP、UDP综合测试" }, records }; try { const p = await postJson("/api/performance/report", { record }); output.textContent = `总报告已导出：${p.html}`; window.open(p.viewUrl, "_blank", "noopener"); } catch (e) { output.textContent = e.message; } }
function bleCommon(testType, scenario) { const value = (id, fallback) => Number(byId(id)?.value || fallback); let thresholds; if (testType === "timing") thresholds = { maxTotalMs: msThreshold("bleTimingMaxTotal", 10000), maxFailureRate: value("bleTimingMaxFailure", 0) }; else if (testType === "stability") thresholds = { maxFailureRate: value("bleStabilityMaxFailure", 1), maxBusinessFailureRate: value("bleStabilityMaxBusinessFailure", 1), maxDisconnects: value("bleStabilityMaxDisconnects", 0), maxQueryRttMs: msThreshold("bleStabilityMaxRtt", 1000) }; else if (testType === "cycle") thresholds = { maxFailureRate: value("bleCycleMaxFailure", 1), maxAverageTotalMs: msThreshold("bleCycleMaxAverage", 10000) }; else if (testType === "parametersweep") thresholds = { maxFailureRate: value("bleSweepMaxFailure", 1), maxQueryRttMs: msThreshold("bleSweepMaxRtt", 1000) }; else thresholds = { maxFailureRate: value("bleStressMaxFailure", 1), maxQueryRttMs: msThreshold("bleStressMaxRtt", 1000) }; return { clientId: bleClientId, testType, port: byId("blePerformancePort").value, baudrate: Number(byId("blePerformanceBaudrate").value) || 115200, target: byId("blePerformanceTarget").value, authKey: byId("blePerformanceAuthKey").value, scanTimeoutMs: Number(byId("blePerformanceScanTimeout").value), stageTimeoutMs: Number(byId("blePerformanceStageTimeout").value), rssiIntervalMs: Number(byId("blePerformanceRssiInterval").value) || 5000, txPowerDbm: readBleTxPower(), scenario, thresholds }; }
function bleConfig(type) { if (type === "timing") return { ...bleCommon(type, byId("bleTimingScenario").value), samples: Number(byId("bleTimingSamples").value) }; if (type === "stability") return { ...bleCommon(type, byId("bleStabilityScenario").value), durationSeconds: Number(byId("bleStabilityDuration").value) * 60, queryIntervalMs: Number(byId("bleStabilityQueryInterval").value), businessMinIntervalMinutes: Number(byId("bleStabilityBusinessMinInterval").value), businessMaxIntervalMinutes: Number(byId("bleStabilityBusinessMaxInterval").value), businessTrafficEnabled: true, autoReconnect: byId("bleStabilityAutoReconnect").value === "1" }; if (type === "cycle") return { ...bleCommon(type, byId("bleCycleScenario").value), cycles: Number(byId("bleCycleCount").value), cooldownMs: Number(byId("bleCycleCooldown").value), retries: Number(byId("bleCycleRetries").value) }; if (type === "parametersweep") return { ...bleCommon(type, byId("bleSweepScenario").value), durationSeconds: Number(byId("bleSweepDuration").value) * 60, autoReconnect: true }; return { ...bleCommon(type, byId("bleStressScenario").value), durationSeconds: Number(byId("bleStressDuration").value) * 60, autoReconnect: true }; }
function bleControls(panel) { return { state: panel.querySelector("[data-ble-state]"), message: panel.querySelector("[data-performance-message]"), run: panel.querySelector("[data-ble-run]"), stop: panel.querySelector("[data-ble-stop]"), exportButton: panel.querySelector("[data-ble-export]") }; }
function setBleRunning(panel, running) { const c = bleControls(panel); const hasRecord = [...bleTasks.values()].some((task) => task.panel === panel && task.record) || Boolean(bleSession.panel === panel && bleSession.record); c.run.disabled = running; c.stop.disabled = !running; c.exportButton.disabled = running || !hasRecord; }
function formatBleLine(direction, payload) { return `${direction} ${JSON.stringify(payload)}`; }
async function startBleTask(type, panel) {
  if (bleMultiController?.hasConfiguredDevices()) return startBleTest(type, panel); if (!bleConnected) { bleControls(panel).state.textContent = "请先连接ESP32"; return; }
  bleTasks.forEach((item) => { item.active = false; }); setBleRunning(panel, true); const key = `${type}-${Date.now()}-${Math.random().toString(16).slice(2)}`; const task = { key, active: true, id: "", cursor: 0, transmittedCursor: 0, record: null, panel, mode: "single", state: "starting", log: "正在启动…", label: type, type, port: byId("blePerformancePort").value, target: byId("blePerformanceTarget").value };
  bleTasks.set(key, task); renderBleTasks();
  try { const payload = await postJson("/api/performance/ble/start", bleConfig(type)); task.id = payload.sessionId; task.state = "running"; saveBleTasks(); pollBleTask(key); } catch (error) { task.state = "failed"; task.log = error.message; bleControls(panel).state.textContent = error.message; setBleRunning(panel, false); saveBleTasks(); renderBleTasks(); }
}
async function pollBleTask(key) {
  const task = bleTasks.get(key); if (!task?.id) return;
  if (task.mode === "concurrency") return pollBleConcurrency(key);
  try { const payload = await postJson("/api/performance/ble/poll", { sessionId: task.id, cursor: task.cursor, transmittedCursor: task.transmittedCursor }); if (bleTasks.get(key) !== task) return; task.cursor = payload.cursor; task.transmittedCursor = payload.transmittedCursor; saveBleTasks(); const lines = [...(payload.transmitted || []).map((item) => formatBleLine("→ 发送 ESP32", item)), ...(payload.events || []).flatMap((event) => bleEventLines(event))]; if (lines.length) task.log = appendBoundedText(task.log, lines); task.state = payload.state; if (payload.record) task.record = payload.record; if (task.panel) { bleControls(task.panel).state.textContent = stateLabel(task.state); setBleRunning(task.panel, !["completed", "failed", "stopped"].includes(task.state)); } if (task.active) updateOutput(bleOutput, task.log); renderBleTasks(); saveBleTasks(); if (!["completed", "failed", "stopped"].includes(payload.state)) setTimeout(() => pollBleTask(key), 300); } catch (error) { if (bleTasks.get(key) !== task) return; task.state = "failed"; task.log = appendBoundedText(task.log, [`错误：${error.message}`]); bleControls(task.panel).state.textContent = error.message; setBleRunning(task.panel, false); saveBleTasks(); renderBleTasks(); }
}
function saveBleTasks() { try { sessionStorage.setItem(scopedStorageKey("mqtt-protocol-automation.ble-tasks.v1"), JSON.stringify([...bleTasks.values()].map(projectBleTask))); } catch (_) {} }
function restoreBleTasks() { try { const saved = JSON.parse(sessionStorage.getItem(scopedStorageKey("mqtt-protocol-automation.ble-tasks.v1")) || "[]"); saved.forEach((item) => { if (!item.key || (!item.id && !isBleTerminal(item.state))) return; const panel = byId(item.panel); if (!panel) return; const task = restoreBleTask(item, panel); bleTasks.set(item.key, task); if (task.mode === "concurrency") Object.assign(bleConcurrencySession, { key: task.key, id: task.id, cursor: task.cursor, record: null }); if (item.id) pollBleTask(item.key); }); const latest = [...bleTasks.values()].at(-1); if (latest) { latest.active = true; updateOutput(bleOutput, latest.log || "正在恢复测试会话…"); } renderBleTasks(); } catch (_) {} }
async function stopBleTask(task) { if (!task?.id || isBleTerminal(task.state) || task.state === "stopping") return; task.state = "stopping"; saveBleTasks(); renderBleTasks(); try { await postJson(task.mode === "concurrency" ? "/api/performance/ble-concurrency/stop" : "/api/performance/ble/stop", { sessionId: task.id }); } catch (error) { task.state = "running"; task.log = appendBoundedText(task.log, [`停止失败：${error.message}`]); saveBleTasks(); renderBleTasks(); } }
async function stopBleTaskForPanel(panel) { const task = selectBleTask(bleTasks.values(), panel, (item) => !isBleTerminal(item.state)); if (task) return stopBleTask(task); if (bleSession.mode === "multi" && bleSession.panel === panel) await bleMultiController.stop(); }
function exportBleTaskForPanel(panel) { const task = selectBleTask(bleTasks.values(), panel, (item) => item.record); const record = task?.record || (bleSession.panel === panel ? bleSession.record : null); if (record) exportRecord(record, bleControls(panel).message); }
function deleteBleTask(task) {
  if (!isBleTerminal(task.state) || bleTasks.get(task.key) !== task) return;
  bleTasks.delete(task.key);
  if (task.active) {
    const next = [...bleTasks.values()].at(-1);
    if (next) next.active = true;
    updateOutput(bleOutput, next?.log || "等待开始测试");
  }
  if (task.mode === "concurrency") {
    const next = selectBleTask(bleTasks.values(), task.panel);
    Object.assign(bleConcurrencySession, { key: next?.key || "", id: next?.id || "", cursor: next?.cursor || 0, record: next?.record || null });
    setBleConcurrencyRunning([...bleTasks.values()].some((item) => item.panel === task.panel && !isBleTerminal(item.state)));
    if (!next) task.panel.querySelector("[data-ble-concurrency-state]").textContent = "未运行";
  } else {
    setBleRunning(task.panel, [...bleTasks.values()].some((item) => item.panel === task.panel && !isBleTerminal(item.state)));
    if (![...bleTasks.values()].some((item) => item.panel === task.panel)) bleControls(task.panel).state.textContent = "未运行";
  }
  saveBleTasks(); renderBleTasks();
}
function renderBleTasks() {
  const host = byId("blePerformanceTasks"); if (!host) return;
  host.replaceChildren();
  if (!bleTasks.size) { const empty = document.createElement("p"); empty.className = "performance-hint"; empty.textContent = "暂无运行任务"; host.append(empty); return; }
  bleTasks.forEach((task) => { const row = document.createElement("div"); row.className = `performance-task-item ${task.active ? "is-active" : ""}`; const title = document.createElement("button"); title.type = "button"; title.className = "performance-task-select"; title.textContent = `${({ timing: "连接计时", stability: "长连接稳定性", cycle: "循环连接", stress: "连续压力", parametersweep: "组合压力", "ble-concurrency": "客户端并发" }[task.type] || task.type)} · ${task.port || "未选串口"} · ${task.target || "未填目标"} · ${stateLabel(task.state)}`; title.addEventListener("click", () => { task.active = true; bleTasks.forEach((item) => { if (item !== task) item.active = false; }); updateOutput(bleOutput, task.log || "等待任务日志"); renderBleTasks(); }); row.append(title); if (task.id && !isBleTerminal(task.state)) { const stopButton = document.createElement("button"); stopButton.type = "button"; stopButton.className = "danger"; stopButton.textContent = task.state === "stopping" ? "停止中" : "停止"; stopButton.disabled = task.state === "stopping"; stopButton.addEventListener("click", () => stopBleTask(task)); row.append(stopButton); } if (task.record) { const exportButton = document.createElement("button"); exportButton.type = "button"; exportButton.textContent = "导出"; exportButton.addEventListener("click", () => exportRecord(task.record, task.panel?.querySelector("[data-performance-message]"))); row.append(exportButton); } const deleteButton = document.createElement("button"); deleteButton.type = "button"; deleteButton.textContent = "删除"; deleteButton.disabled = !isBleTerminal(task.state); deleteButton.title = deleteButton.disabled ? "请先停止任务，再删除" : "从任务列表移除，已导出报告保留"; deleteButton.addEventListener("click", () => deleteBleTask(task)); row.append(deleteButton); host.append(row); });
}
function renderBleEvent(event) { showBleTxPower(event); appendLines(bleOutput, bleEventLines(event)); if (event.type === "rssi") appendLines(bleOutput, [`[门锁 → ESP32 RSSI] ${event.value} dBm`]); const finalMetrics = event.type === "result" ? (event.summary?.metrics || event.summary?.averageMetrics || null) : null; const metrics = event.metrics || finalMetrics || (event.type === "metric" ? { [event.name]: event.value } : null); if (metrics) Object.entries(metrics).forEach(([name, value]) => { const out = bleWorkspace.querySelector(`[data-ble-metric="${name}"]`); if (out) out.textContent = formatMilliseconds(value); }); }
function bleMultiDeviceDetail(device) { const summary = device.summary || {}; const metrics = summary.averageMetrics || summary.metrics || {}; if (Number.isFinite(Number(metrics.totalMs))) return `平均总时长 ${formatMilliseconds(metrics.totalMs)}`; const sent = summary.commandSent ?? summary.querySent ?? summary.requested; const succeeded = summary.commandSucceeded ?? summary.querySucceeded ?? summary.succeeded; const failed = summary.commandFailed ?? summary.queryFailed ?? summary.failed; if (sent != null || succeeded != null || failed != null) return `发送 ${sent ?? "-"} · 成功 ${succeeded ?? "-"} · 失败 ${failed ?? "-"}${summary.maxRttMs != null ? ` · 最大 RTT ${formatMilliseconds(summary.maxRttMs)}` : ""}`; return device.message || device.error || "已生成设备测试记录"; }
function renderBleMultiResult(panel, record) {
  let result = panel.querySelector("[data-ble-multi-result]");
  if (!result) {
    result = document.createElement("section");
    result.className = "ble-multi-result hidden";
    result.dataset.bleMultiResult = "";
    result.setAttribute("aria-live", "polite");
    panel.querySelector(".ble-multi-mode-summary")?.after(result);
  }
  if (!record) { result.replaceChildren(); result.classList.add("hidden"); return; }
  const summary = record.summary || {};
  const devices = Array.isArray(summary.devices) && summary.devices.length ? summary.devices : (record.records || []).map((item) => ({ name: item.config?.deviceName || item.config?.target, port: item.config?.port, status: item.status, passed: Boolean(item.evaluation?.passed), message: item.evaluation?.message, error: item.error, summary: item.summary || {} }));
  const total = Number(summary.devicesTotal ?? devices.length);
  const passed = Number(summary.devicesPassed ?? devices.filter((item) => item.passed).length);
  const failed = Number(summary.devicesFailed ?? Math.max(0, total - passed));
  const heading = document.createElement("div");
  heading.className = "ble-multi-result-head";
  const title = document.createElement("strong");
  title.textContent = `${total} 台设备并行测试结果`;
  const verdict = document.createElement("span");
  verdict.className = record.evaluation?.passed ? "is-pass" : "is-fail";
  verdict.textContent = record.evaluation?.message || stateLabel(record.status);
  heading.append(title, verdict);
  const stats = document.createElement("div");
  stats.className = "ble-multi-result-stats";
  [["设备总数", total], ["通过", passed], ["失败", failed], ["同步启动偏差", summary.syncStartSpreadMs == null ? "-" : formatMilliseconds(summary.syncStartSpreadMs)]].forEach(([label, value]) => { const item = document.createElement("div"); const name = document.createElement("span"); const output = document.createElement("strong"); name.textContent = label; output.textContent = String(value); item.append(name, output); stats.append(item); });
  const list = document.createElement("div");
  list.className = "ble-multi-result-devices";
  devices.forEach((device, index) => { const row = document.createElement("div"); row.className = "ble-multi-result-device"; const identity = document.createElement("div"); const name = document.createElement("strong"); const port = document.createElement("span"); name.textContent = device.name || device.target || `设备 ${index + 1}`; port.textContent = device.port || "未记录串口"; identity.append(name, port); const detail = document.createElement("span"); detail.textContent = bleMultiDeviceDetail(device); const status = document.createElement("strong"); status.className = device.passed ? "is-pass" : "is-fail"; status.textContent = device.passed ? "通过" : "失败"; row.append(identity, detail, status); list.append(row); });
  result.replaceChildren(heading, stats, list);
  result.classList.remove("hidden");
}
function bleConcurrencyConfig() { return { testType: "ble-concurrency", ports: [...document.querySelectorAll("[data-ble-concurrency-port]")].map((item) => item.value).filter(Boolean), baudrate: Number(byId("blePerformanceBaudrate").value) || 115200, target: byId("blePerformanceTarget").value, authKey: byId("blePerformanceAuthKey").value, scanTimeoutMs: Number(byId("blePerformanceScanTimeout").value), stageTimeoutMs: Number(byId("blePerformanceStageTimeout").value), rssiIntervalMs: Number(byId("blePerformanceRssiInterval").value) || 5000, txPowerDbm: readBleTxPower(), stageDurationSeconds: Number(byId("bleConcurrencyDuration").value), queryIntervalMs: Number(byId("bleConcurrencyQueryInterval").value), scenario: byId("bleConcurrencyScenario").value, thresholds: { maxClientFailures: Number(byId("bleConcurrencyMaxFailures").value), maxFailureRate: Number(byId("bleConcurrencyMaxLoss").value), maxBusinessFailureRate: Number(byId("bleConcurrencyMaxBusinessLoss").value), maxConnectionTotalMs: Number(byId("bleConcurrencyMaxConnection").value), maxHeartbeatP95RttMs: Number(byId("bleConcurrencyMaxRtt").value), maxDisconnects: Number(byId("bleConcurrencyMaxDisconnects").value) } }; }
function setBleConcurrencyRunning(running) { byId("bleConcurrencyPanel").querySelector("[data-ble-concurrency-run]").disabled = running; byId("bleConcurrencyPanel").querySelector("[data-ble-concurrency-stop]").disabled = !running; byId("bleConcurrencyPanel").querySelector("[data-ble-concurrency-export]").disabled = running || !bleConcurrencySession.record; }
async function pollBleConcurrency(key = bleConcurrencySession.key) {
  const task = bleTasks.get(key); if (!task?.id) return;
  try {
    const payload = await postJson("/api/performance/ble-concurrency/poll", { sessionId: task.id, cursor: task.cursor });
    if (bleTasks.get(key) !== task) return;
    task.cursor = payload.cursor; task.state = payload.state;
    if (task.pollInterrupted) { task.log = appendBoundedText(task.log, ["与本地服务通信已恢复，继续同步测试状态"]); task.pollInterrupted = false; }
    const lines = (payload.events || []).flatMap((event) => { showBleTxPower(event.event, `${event.port || ""}：`, false); return bleConcurrencyEventLines(event); });
    if (lines.length) task.log = appendBoundedText(task.log, lines);
    const state = task.panel.querySelector("[data-ble-concurrency-state]");
    state.textContent = payload.progress ? (payload.progress.preparing ? `并发连接准备中 · ${payload.progress.concurrency} 客户端` : payload.progress.finishing ? "数据阶段已结束 · 正在收集结果" : `并发数据测试 · ${payload.progress.activeClients}/${payload.progress.concurrency} 正在运行${payload.progress.failedClients ? ` · ${payload.progress.failedClients} 已失败` : ""} · 最长剩余 ${payload.progress.remainingSeconds} 秒`) : stateLabel(payload.state);
    if (payload.record) task.record = payload.record;
    Object.assign(bleConcurrencySession, { key: task.key, id: task.id, cursor: task.cursor, record: task.record || null });
    if (task.active) updateOutput(bleOutput, task.log);
    const terminal = isBleTerminal(payload.state);
    if (terminal) { state.textContent = payload.error || task.record?.evaluation?.message || stateLabel(payload.state); setBleConcurrencyRunning(false); }
    else setBleConcurrencyRunning(true);
    saveBleTasks(); renderBleTasks();
    if (!terminal) setTimeout(pollBleConcurrency, 1000, key);
  } catch (error) { if (bleTasks.get(key) !== task) return;
    if (error.transient) {
      if (!task.pollInterrupted) task.log = appendBoundedText(task.log, ["与本地服务通信暂时中断，正在自动重试；测试仍在运行"]);
      task.pollInterrupted = true;
      task.panel.querySelector("[data-ble-concurrency-state]").textContent = "状态同步中断，正在自动重试";
      setBleConcurrencyRunning(true); saveBleTasks(); renderBleTasks(); setTimeout(pollBleConcurrency, 1000, key); return;
    }
    if (error.message.includes("并发测试会话不存在") && task.ports?.length) {
      try {
        await postJson("/api/performance/ble-concurrency/stop", { sessionId: task.id, ports: task.ports, baudrate: task.baudrate || 115200 });
        task.state = "stopped"; task.log = appendBoundedText(task.log, ["服务重启后原会话已丢失，已向全部 ESP32 发送停止命令"]);
        task.panel.querySelector("[data-ble-concurrency-state]").textContent = "原会话已丢失，ESP32 残留任务已停止";
        setBleConcurrencyRunning(false); saveBleTasks(); renderBleTasks(); return;
      } catch (cleanupError) { task.log = appendBoundedText(task.log, [`残留任务停止失败：${cleanupError.message}`]); }
    }
    task.state = "failed"; task.log = appendBoundedText(task.log, [`错误：${error.message}`]);
    task.panel.querySelector("[data-ble-concurrency-state]").textContent = error.message;
    setBleConcurrencyRunning(false); saveBleTasks(); renderBleTasks();
  }
}
async function startBleConcurrency() {
  const config = bleConcurrencyConfig(); const panel = byId("bleConcurrencyPanel");
  bleTasks.forEach((item) => { item.active = false; });
  const key = `ble-concurrency-${Date.now()}-${Math.random().toString(16).slice(2)}`;
  const task = { key, active: true, id: "", cursor: 0, transmittedCursor: 0, record: null, panel, mode: "concurrency", state: "starting", log: "正在启动 BLE 多客户端并发测试…", type: "ble-concurrency", ports: config.ports, port: config.ports.join("、"), baudrate: config.baudrate, target: config.target };
  bleTasks.set(key, task); Object.assign(bleConcurrencySession, { key, id: "", cursor: 0, record: null });
  updateOutput(bleOutput, task.log); setBleConcurrencyRunning(true); savePerformanceForm(); renderBleTasks();
  try { const payload = await postJson("/api/performance/ble-concurrency/start", config); task.id = payload.sessionId; task.state = "running"; Object.assign(bleConcurrencySession, { id: task.id }); saveBleTasks(); pollBleConcurrency(key); }
  catch (error) { const message = `启动失败（BLE 测试未执行）：${error.message}`; task.state = "failed"; task.log = appendBoundedText(task.log, [message]); panel.querySelector("[data-ble-concurrency-state]").textContent = message; setBleConcurrencyRunning(false); saveBleTasks(); renderBleTasks(); }
}
async function stopBleConcurrency() { const task = selectBleTask(bleTasks.values(), byId("bleConcurrencyPanel"), (item) => !isBleTerminal(item.state)); if (task) await stopBleTask(task); }
async function pollBleSession() { if (!bleSession.id || bleSession.stopped) return; try { const p = await postJson("/api/performance/ble/poll", { sessionId: bleSession.id, cursor: bleSession.cursor, transmittedCursor: bleSession.transmittedCursor }); bleSession.cursor = p.cursor; bleSession.transmittedCursor = p.transmittedCursor; saveBleSessionState(); p.transmitted.forEach((command) => appendLines(bleOutput, [formatBleLine("→ 发送 ESP32", command)])); p.events.forEach(renderBleEvent); const c = bleControls(bleSession.panel); c.state.textContent = stateLabel(p.state); if (["completed", "failed", "stopped"].includes(p.state)) { bleSession.record = p.record || null; saveBleSessionState(); setBleRunning(bleSession.panel, false); c.state.textContent = p.state === "completed" ? (bleSession.record?.evaluation?.message || "测试完成") : (p.error || stateLabel(p.state)); if (p.error) appendLines(bleOutput, [`错误：${p.error}`]); return; } setTimeout(pollBleSession, 300); } catch (e) { appendLines(bleOutput, [`错误：${e.message}`]); bleControls(bleSession.panel).state.textContent = e.message; setBleRunning(bleSession.panel, false); } }
async function startBleTest(type, panel) { const useMultiDevice = Boolean(bleMultiController?.hasConfiguredDevices()); if (!useMultiDevice && !bleConnected) { const message = "请先连接ESP32"; bleControls(panel).state.textContent = message; updateOutput(bleOutput, message); return; } if (bleSession.id && !bleSession.record) return; Object.assign(bleSession, { id: "", cursor: 0, transmittedCursor: 0, record: null, panel, stopped: false, mode: useMultiDevice ? "multi" : "single" }); renderBleMultiResult(panel, null); updateOutput(bleOutput, "正在启动…"); setBleRunning(panel, true); try { if (useMultiDevice) { const p = await bleMultiController.start(bleConfig(type)); bleSession.id = p.sessionId; return; } const p = await postJson("/api/performance/ble/start", bleConfig(type)); bleSession.id = p.sessionId; saveBleSessionState(); pollBleSession(); } catch (e) { updateOutput(bleOutput, e.message); bleControls(panel).state.textContent = e.message; setBleRunning(panel, false); } }
async function stopBleTest() { if (!bleSession.id) return; if (bleSession.mode === "multi") { await bleMultiController.stop(); return; } await postJson("/api/performance/ble/stop", { sessionId: bleSession.id }); bleSession.stopped = false; pollBleSession(); }
async function refreshPorts() { const button = byId("refreshBlePorts"); button.disabled = true; try { const p = await postJson("/api/performance/ports"); const saved = savedPerformanceForm(); const ports = uniqueSerialPorts(p.ports); const selects = [byId("blePerformancePort"), ...document.querySelectorAll("[data-ble-concurrency-port]")]; selects.forEach((select) => { const previous = select.value || saved[select.id] || ""; select.replaceChildren(new Option(select.id === "blePerformancePort" ? "请选择串口" : "可选", "")); ports.forEach((port) => select.add(new Option(`${port.device} — ${port.description || port.hwid}`, port.device))); if (previous && ![...select.options].some((o) => o.value === previous)) select.add(new Option(`${previous} — 当前不可用`, previous)); if (previous) select.value = previous; }); } finally { button.disabled = false; } }
async function connectBlePort() { const state = byId("blePerformanceConnectionState"); state.textContent = "正在连接ESP32…"; try { const p = await postJson("/api/performance/ble/connect", { port: byId("blePerformancePort").value, baudrate: Number(byId("blePerformanceBaudrate").value) || 115200 }); bleConnected = true; state.textContent = `ESP32已连接：${p.port} @ ${p.baudrate}`; byId("connectBlePerformance").disabled = true; byId("disconnectBlePerformance").disabled = false; } catch (e) { bleConnected = false; state.textContent = e.message; } }
async function syncBleConnectionStatus() { const port = byId("blePerformancePort").value; const state = byId("blePerformanceConnectionState"); if (!port) { bleConnected = false; state.textContent = "未连接ESP32；请先选择串口并点击连接。"; byId("connectBlePerformance").disabled = false; byId("disconnectBlePerformance").disabled = true; return; } try { const p = await postJson("/api/performance/ble/status", { port }); bleConnected = Boolean(p.connected); state.textContent = p.connected ? `ESP32已连接：${p.port} @ ${p.baudrate}` : `${port} 未连接；点击连接ESP32。`; byId("connectBlePerformance").disabled = bleConnected; byId("disconnectBlePerformance").disabled = !bleConnected; } catch (_) { bleConnected = false; byId("connectBlePerformance").disabled = false; byId("disconnectBlePerformance").disabled = true; } }
async function disconnectBlePort() { const state = byId("blePerformanceConnectionState"); const port = byId("blePerformancePort").value; if (!port) { state.textContent = "请先选择要断开的ESP32串口"; return; } state.textContent = "正在断开ESP32…"; try { await postJson("/api/performance/ble/disconnect", { port }); bleConnected = false; state.textContent = `${port} 已断开`; } catch (e) { state.textContent = `断开失败：${e.message}`; } finally { byId("connectBlePerformance").disabled = false; byId("disconnectBlePerformance").disabled = !bleConnected; } }
function moveActionsToHeaders() { document.querySelectorAll("[data-performance-page]").forEach((panel) => { const actions = panel.querySelector(":scope > .performance-actions"); const header = panel.querySelector(":scope > .performance-panel-head"); if (actions && header) header.append(actions); }); }
function moveStatesToActions() { document.querySelectorAll("[data-performance-page]").forEach((panel) => { const state = panel.querySelector(":scope > .performance-panel-head [data-performance-state], :scope > .performance-panel-head [data-ble-state], :scope > .performance-panel-head [data-ble-concurrency-state]"); const actions = panel.querySelector(":scope > .performance-panel-head .performance-actions"); const message = actions?.querySelector("[data-performance-message]"); if (state && actions) actions.insertBefore(state, message || actions.firstChild); }); }
function initBleMultiDevicePlacement() {
  const control = byId("bleMultiDeviceControl");
  const reservoir = byId("bleMultiDeviceReservoir");
  if (!control || !reservoir) return;
  const slots = new Map();
  bleWorkspace.querySelectorAll("[data-performance-page]").forEach((panel) => {
    if (!panel.querySelector("[data-ble-run]")) return;
    const summary = document.createElement("section");
    summary.className = "performance-config-summary ble-multi-mode-summary";
    summary.innerHTML = '<div><strong>运行模式</strong><span>选择单设备或多设备并行</span></div><div class="performance-config-summary-actions" data-ble-multi-control-slot></div>';
    panel.querySelector(":scope > .performance-panel-head")?.after(summary);
    slots.set(panel.id, summary.querySelector("[data-ble-multi-control-slot]"));
  });
  const placeControl = (panelId) => (slots.get(panelId) || reservoir).append(control);
  bleWorkspace.querySelectorAll("[data-performance-panel]").forEach((button) => button.addEventListener("click", () => placeControl(button.dataset.performancePanel)));
  placeControl(bleWorkspace.querySelector("[data-performance-panel].active")?.dataset.performancePanel);
}
function movePerformanceOutputToTop(workspace) { const output = workspace.querySelector(":scope > .performance-output"); const tabs = workspace.querySelector(":scope > .performance-tabs"); if (output && tabs) workspace.insertBefore(output, tabs); }
function ensureActionMessages() { document.querySelectorAll("[data-performance-page]").forEach((panel) => { const actions = panel.querySelector(":scope > .performance-actions"); const header = panel.querySelector(":scope > .performance-panel-head"); if (!actions || !header) return; let message = panel.querySelector("[data-performance-message]"); if (!message) { message = document.createElement("output"); message.className = "performance-action-message"; message.dataset.performanceMessage = ""; } message.classList.add("performance-panel-message"); header.after(message); }); }
function bindActions() { const wifiFields = wifiWorkspace.querySelectorAll("input,textarea,select"); wifiFields.forEach((i) => { i.addEventListener("input", () => { previewCommands(); savePerformanceForm(); }); i.addEventListener("change", () => { previewCommands(); savePerformanceForm(); }); }); bleWorkspace.querySelectorAll("input,textarea,select").forEach((i) => { i.addEventListener("input", savePerformanceForm); i.addEventListener("change", savePerformanceForm); }); wifiWorkspace.querySelectorAll("[data-performance-run]").forEach((b) => b.addEventListener("click", () => startWifiTest(b.dataset.performanceRun, b.closest("[data-performance-page]")))); wifiWorkspace.querySelectorAll("[data-performance-stop]").forEach((b) => b.addEventListener("click", stopWifiTest)); wifiWorkspace.querySelectorAll("[data-performance-export]").forEach((b) => b.addEventListener("click", () => exportRecord(wifiSession.record, wifiControls(b.closest("[data-performance-page]")).message))); byId("wifiExportAll").addEventListener("click", exportWifiSuite); wifiWorkspace.querySelector("[data-performance-clear]").addEventListener("click", () => { wifiOutput.textContent = "等待开始测试"; }); bleWorkspace.querySelectorAll("[data-ble-run]").forEach((b) => b.addEventListener("click", () => startBleTask(b.dataset.bleRun, b.closest("[data-performance-page]")))); bleWorkspace.querySelectorAll("[data-ble-stop]").forEach((b) => b.addEventListener("click", () => stopBleTaskForPanel(b.closest("[data-performance-page]")))); bleWorkspace.querySelectorAll("[data-ble-export]").forEach((b) => b.addEventListener("click", () => exportBleTaskForPanel(b.closest("[data-performance-page]")))); byId("clearBlePerformanceOutput").addEventListener("click", () => { updateOutput(bleOutput, "等待开始测试"); }); byId("refreshBlePorts").addEventListener("click", refreshPorts); byId("blePerformancePort").addEventListener("change", syncBleConnectionStatus); byId("connectBlePerformance").addEventListener("click", connectBlePort); byId("disconnectBlePerformance").addEventListener("click", disconnectBlePort); document.querySelectorAll("[data-ble-metric=notifyMs]").forEach((o) => o.previousElementSibling.textContent = "订阅通知"); document.querySelectorAll("[data-ble-metric=authMs]").forEach((o) => o.previousElementSibling.textContent = "获取随机数并完成认证"); previewCommands(); }
function ensureBleTxPowerControl() {
  if (byId("blePerformanceTxPower")) return;
  const grid = byId("blePerformancePort")?.closest(".performance-form-grid");
  if (!grid) return;
  const label = document.createElement("label");
  label.textContent = "ESP32 连接发射功率（dBm）";
  const input = document.createElement("input");
  Object.assign(input, { id: "blePerformanceTxPower", type: "number", min: "-24", max: "20", step: "1", value: "9", required: true });
  input.setAttribute("aria-describedby", "bleTxPowerHint bleTxPowerFeedback");
  const hint = document.createElement("small");
  hint.id = "bleTxPowerHint";
  hint.className = "performance-field-hint";
  hint.textContent = "-24～+20 dBm（默认 +9）";
  const feedback = document.createElement("output");
  feedback.id = "bleTxPowerFeedback";
  feedback.setAttribute("aria-live", "polite");
  input.addEventListener("input", () => { feedback.textContent = "已修改，下次开始测试时应用"; });
  input.addEventListener("blur", () => { if (!input.checkValidity()) feedback.textContent = "请输入 -24～+20 的整数"; });
  label.append(input, hint, feedback);
  grid.append(label);
}

function readBleTxPower() {
  const input = byId("blePerformanceTxPower");
  if (!input.reportValidity()) throw new Error("连接发射功率请输入 -24～+20 的整数");
  byId("bleTxPowerFeedback").textContent = `本次请求 ${input.valueAsNumber} dBm，等待连接功率回读`;
  return input.valueAsNumber;
}

function showBleTxPower(event, prefix = "", appendToLog = true) {
  if (event?.type !== "tx-power" || event.scope !== "connection") return;
  const actual = typeof event.actualTxPowerDbm === "number" && Number.isFinite(event.actualTxPowerDbm) && event.actualTxPowerDbm >= -24 && event.actualTxPowerDbm <= 20;
  const text = `${prefix}请求 ${event.requestedTxPowerDbm} dBm；${event.success === true && actual ? `连接功率回读 ${event.actualTxPowerDbm} dBm` : "连接功率未验证"}`;
  byId("bleTxPowerFeedback").textContent = text;
  if (appendToLog) appendLines(bleOutput, [`[连接功率] ${text}`]);
}
function ensureWifiLockRssiControl() { if (byId("wifiLockRssiSsid")) return; const grid = byId("wifiCommonParameterGrid"); if (!grid) return; const label = document.createElement("label"); label.textContent = "锁端 WiFi SSID（RSSI）"; const input = document.createElement("input"); input.id = "wifiLockRssiSsid"; input.autocomplete = "off"; input.placeholder = "BLE 扫描匹配目标 SSID"; label.append(input); grid.append(label); const intervalLabel = document.createElement("label"); intervalLabel.textContent = "WiFi RSSI 采集间隔（秒）"; const intervalInput = document.createElement("input"); intervalInput.id = "wifiLockRssiInterval"; intervalInput.type = "number"; intervalInput.min = "5"; intervalInput.max = "3600"; intervalInput.step = "1"; intervalInput.value = "5"; intervalLabel.append(intervalInput); grid.append(intervalLabel); }
function updateWifiMultiState(state, error = "") { if (!wifiSession.panel) return; const controls = wifiControls(wifiSession.panel); controls.state.textContent = error || stateLabel(state); if (error) appendLines(wifiOutput, [`[system] ${error}`]); }
function completeWifiMulti(record, payload) { if (!wifiSession.panel) return; wifiSession.record = record; if (!record) wifiSession.id = ""; const controls = wifiControls(wifiSession.panel); setWifiRunning(wifiSession.panel, false); controls.state.textContent = payload.state === "completed" ? (record?.evaluation?.message || "测试完成") : (payload.error || stateLabel(payload.state)); if (controls.message) controls.message.textContent = payload.error ? `执行失败：${payload.error}` : "多设备并行测试已完成，可从当前测试项导出汇总报告。"; }
function updateBleMultiState(state, error = "") { if (!bleSession.panel) return; const controls = bleControls(bleSession.panel); controls.state.textContent = error || stateLabel(state); if (error) appendLines(bleOutput, [`[system] ${error}`]); }
function completeBleMulti(record, payload) { if (!bleSession.panel) return; const completedRecord = record || payload.record || null; bleSession.record = completedRecord; if (!completedRecord) bleSession.id = ""; const controls = bleControls(bleSession.panel); renderBleMultiResult(bleSession.panel, completedRecord); setBleRunning(bleSession.panel, false); controls.state.textContent = payload.state === "completed" ? (completedRecord?.evaluation?.message || "测试完成") : (payload.error || completedRecord?.evaluation?.message || stateLabel(payload.state)); if (controls.message) controls.message.textContent = completedRecord ? `${payload.error ? `执行失败：${payload.error}；` : ""}已保存 ${completedRecord.records?.length || completedRecord.summary?.devicesTotal || 0} 台设备结果，可导出包含全部设备的汇总报告。` : `未生成可导出的测试记录：${payload.error || stateLabel(payload.state)}`; }
function markSingleBleSerialReleased() { bleConnected = false; byId("blePerformanceConnectionState").textContent = "多设备测试已接管串口；单设备 ESP32 当前未连接。"; byId("connectBlePerformance").disabled = false; byId("disconnectBlePerformance").disabled = false; }
byId("bleConcurrencyPanel").querySelector("[data-ble-concurrency-run]").addEventListener("click", startBleConcurrency);
byId("bleConcurrencyPanel").querySelector("[data-ble-concurrency-stop]").addEventListener("click", stopBleConcurrency);
byId("bleConcurrencyPanel").querySelector("[data-ble-concurrency-export]").addEventListener("click", () => exportRecord(bleConcurrencySession.record, byId("bleConcurrencyPanel").querySelector("[data-performance-message]")));
bindOutputAutoScroll(wifiOutput); bindOutputAutoScroll(bleOutput); ensureWifiLockRssiControl(); ensureBleTxPowerControl(); restorePerformanceForm(); ["mqtt-blocking", "mqtt-concurrency", "wifi-stability"].forEach((group) => hydrateMqttConnectionDefaults(group)); movePerformanceOutputToTop(wifiWorkspace); movePerformanceOutputToTop(bleWorkspace); ensureActionMessages(); bindPerformanceTabs(wifiWorkspace); bindPerformanceTabs(bleWorkspace); moveActionsToHeaders(); moveStatesToActions(); initBleMultiDevicePlacement(); bindActions(); initWifiPerformanceDialogs({ workspace: wifiWorkspace, saveForm: savePerformanceForm }); wifiMultiController = initWifiMultiDevice({ postJson, appendOutput: (line) => appendLines(wifiOutput, [line]), onStateChange: updateWifiMultiState, onComplete: completeWifiMulti }); bleMultiController = initBleMultiDevice({ postJson, onPowerEvent: showBleTxPower, appendOutput: (line) => appendLines(bleOutput, [line]), getDefaultAuthKey: () => byId("blePerformanceAuthKey").value, onSerialReleased: markSingleBleSerialReleased, onStateChange: updateBleMultiState, onComplete: completeBleMulti }); window.addEventListener("beforeunload", () => { savePerformanceForm(); saveBleSessionState(); }); setWorkspace("mqtt"); refreshPorts().then(syncBleConnectionStatus, syncBleConnectionStatus); restoreBleTasks();
renderBleTasks();
