const byId = (id) => document.getElementById(id);

const navButtons = [...document.querySelectorAll("[data-workspace]")];
const protocolWorkspace = byId("protocolWorkspace");
const wifiWorkspace = byId("wifiPerformanceWorkspace");
const bleWorkspace = byId("blePerformanceWorkspace");
const pageTitle = byId("pageTitle");
const subtitle = byId("subtitle");
const wifiOutput = byId("wifiPerformanceOutput");
const bleOutput = byId("blePerformanceOutput");

const wifiSession = { id: "", cursor: 0, record: null, panel: null, stopped: false };
const bleSession = { id: "", cursor: 0, record: null, panel: null, stopped: false };

async function postJson(path, body = {}) {
  const response = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  const payload = await response.json();
  if (!response.ok || payload.ok === false) throw new Error(payload.error || `请求失败：HTTP ${response.status}`);
  return payload;
}

function setWorkspace(workspace) {
  protocolWorkspace.classList.toggle("hidden", !["mqtt", "ble"].includes(workspace));
  wifiWorkspace.classList.toggle("hidden", workspace !== "wifi-performance");
  bleWorkspace.classList.toggle("hidden", workspace !== "ble-performance");
  navButtons.forEach((button) => button.classList.toggle("active", button.dataset.workspace === workspace));
  if (workspace === "wifi-performance") {
    pageTitle.textContent = "WiFi 性能测试";
    subtitle.textContent = "Ping、iperf2 TCP/UDP和组合压测";
  } else if (workspace === "ble-performance") {
    pageTitle.textContent = "蓝牙性能测试";
    subtitle.textContent = "ESP32执行连接计时、稳定性、循环连接和安全压测";
  }
}

function bindWorkspaceNavigation() {
  navButtons.forEach((button) => button.addEventListener("click", () => setWorkspace(button.dataset.workspace)));
}

function bindPerformanceTabs(workspace) {
  const buttons = [...workspace.querySelectorAll("[data-performance-panel]")];
  const pages = [...workspace.querySelectorAll("[data-performance-page]")];
  buttons.forEach((button) => {
    button.addEventListener("click", () => {
      buttons.forEach((item) => item.classList.toggle("active", item === button));
      pages.forEach((page) => page.classList.toggle("hidden", page.id !== button.dataset.performancePanel));
    });
  });
}

function ttlConfig() {
  return {
    enabled: byId("wifiTtlAuto").checked,
    port: byId("wifiTtlPort").value,
    baudrate: byId("wifiTtlBaudrate").value ? Number(byId("wifiTtlBaudrate").value) : null,
  };
}

function wifiCommon() {
  return { iperfPath: byId("wifiIperfPath").value, ttl: ttlConfig() };
}

function pingConfig() {
  return {
    testType: "ping",
    host: byId("wifiPingHost").value,
    size: Number(byId("wifiPingSize").value),
    count: Number(byId("wifiPingCount").value),
    timeoutMs: Number(byId("wifiPingTimeout").value),
    scenario: byId("wifiPingScenario").value,
    ttl: { enabled: false },
  };
}

function tcpConfig() {
  return {
    ...wifiCommon(), testType: "tcp", host: byId("wifiTcpHost").value,
    port: Number(byId("wifiTcpPort").value), duration: Number(byId("wifiTcpDuration").value),
    parallel: Number(byId("wifiTcpParallel").value), interval: Number(byId("wifiTcpInterval").value),
    scenario: byId("wifiTcpScenario").value,
  };
}

function udpConfig() {
  return {
    ...wifiCommon(), testType: "udp", host: byId("wifiUdpHost").value,
    port: Number(byId("wifiUdpPort").value), bandwidth: byId("wifiUdpBandwidth").value,
    length: Number(byId("wifiUdpLength").value), duration: Number(byId("wifiUdpDuration").value),
    interval: Number(byId("wifiUdpInterval").value), scenario: byId("wifiUdpScenario").value,
  };
}

function stressConfig() {
  return {
    ...wifiCommon(), testType: "stress", host: byId("wifiStressHost").value,
    port: Number(byId("wifiStressPort").value), duration: Number(byId("wifiStressDuration").value),
    parallel: Number(byId("wifiStressParallel").value), interval: Number(byId("wifiStressInterval").value),
    pingSize: Number(byId("wifiStressPingSize").value), pingCount: Number(byId("wifiStressPingCount").value),
    pingTimeoutMs: Number(byId("wifiStressPingTimeout").value), scenario: byId("wifiStressScenario").value,
  };
}

function wifiConfig(testType) {
  return ({ ping: pingConfig, tcp: tcpConfig, udp: udpConfig, stress: stressConfig })[testType]();
}

function previewCommands() {
  const ping = pingConfig();
  byId("wifiPingCommand").textContent = `ping ${ping.host} -l ${ping.size} -n ${ping.count} -w ${ping.timeoutMs}`;
  const tcp = tcpConfig();
  byId("wifiTcpCommand").textContent = `iperf -c ${tcp.host} -p ${tcp.port} -P ${tcp.parallel} -t ${tcp.duration} -i ${tcp.interval}`;
  const udp = udpConfig();
  byId("wifiUdpCommand").textContent = `iperf -c ${udp.host} -u -p ${udp.port} -b ${udp.bandwidth} -l ${udp.length} -t ${udp.duration} -i ${udp.interval}`;
  const stress = stressConfig();
  byId("wifiStressCommand").textContent = `iperf -c ${stress.host} -p ${stress.port} -P ${stress.parallel} -t ${stress.duration} -i ${stress.interval}\nping ${stress.host} -l ${stress.pingSize} -n ${stress.pingCount} -w ${stress.pingTimeoutMs}`;
}

function wifiControls(panel) {
  return {
    state: panel.querySelector("[data-performance-state]"), run: panel.querySelector("[data-performance-run]"),
    stop: panel.querySelector("[data-performance-stop]"), exportButton: panel.querySelector("[data-performance-export]"),
  };
}

function setWifiRunning(panel, running) {
  const controls = wifiControls(panel);
  wifiWorkspace.querySelectorAll("[data-performance-run]").forEach((button) => { button.disabled = running; });
  controls.stop.disabled = !running;
  controls.exportButton.disabled = running || !wifiSession.record;
}

function appendLines(output, lines) {
  if (!lines?.length) return;
  if (output.textContent === "等待开始测试" || output.textContent === "正在启动…") output.textContent = "";
  output.textContent += `${output.textContent ? "\n" : ""}${lines.join("\n")}`;
  output.scrollTop = output.scrollHeight;
}

function wifiResultSummary(record) {
  const summary = record?.summary || {};
  if (record?.testType === "ping") return `完成：接收 ${summary.received}/${summary.sent}，丢包 ${summary.lossPercent}%，平均 ${summary.averageMs ?? "—"} ms，P95 ${summary.p95Ms ?? "—"} ms`;
  if (record?.testType === "stress") return `完成：Ping丢包 ${summary.ping?.lossPercent ?? "—"}%，TCP ${summary.tcp?.lastRate?.value ?? "—"} ${summary.tcp?.lastRate?.unit ?? ""}`;
  const rate = summary.lastRate ? `${summary.lastRate.value} ${summary.lastRate.unit}` : "未解析到吞吐量";
  if (record?.testType === "udp") return `完成：${rate}，抖动 ${summary.jitterMs ?? "—"} ms，丢包 ${summary.lossPercent ?? "—"}%`;
  return `完成：${rate}`;
}

async function pollWifiSession() {
  if (!wifiSession.id || wifiSession.stopped) return;
  try {
    const payload = await postJson("/api/performance/wifi/poll", { sessionId: wifiSession.id, cursor: wifiSession.cursor });
    wifiSession.cursor = payload.cursor;
    appendLines(wifiOutput, payload.lines);
    const controls = wifiControls(wifiSession.panel);
    controls.state.textContent = payload.state === "running" ? "运行中" : payload.state;
    if (["completed", "failed", "stopped"].includes(payload.state)) {
      wifiSession.record = payload.record || null;
      setWifiRunning(wifiSession.panel, false);
      controls.state.textContent = payload.state === "completed" ? wifiResultSummary(wifiSession.record) : (payload.error || payload.state);
      return;
    }
    window.setTimeout(pollWifiSession, 500);
  } catch (error) {
    wifiControls(wifiSession.panel).state.textContent = error.message;
    setWifiRunning(wifiSession.panel, false);
  }
}

async function startWifiTest(testType, panel) {
  if (wifiSession.id && !wifiSession.record) return;
  Object.assign(wifiSession, { id: "", cursor: 0, record: null, panel, stopped: false });
  wifiOutput.textContent = "正在启动…";
  setWifiRunning(panel, true);
  wifiControls(panel).state.textContent = "正在启动";
  try {
    const payload = await postJson("/api/performance/wifi/start", wifiConfig(testType));
    wifiSession.id = payload.sessionId;
    wifiOutput.textContent = `$ ${payload.command}`;
    pollWifiSession();
  } catch (error) {
    wifiControls(panel).state.textContent = error.message;
    setWifiRunning(panel, false);
  }
}

async function stopWifiTest() {
  if (!wifiSession.id) return;
  wifiSession.stopped = true;
  try {
    await postJson("/api/performance/wifi/stop", { sessionId: wifiSession.id });
    wifiControls(wifiSession.panel).state.textContent = "正在停止";
    wifiSession.stopped = false;
    pollWifiSession();
  } catch (error) {
    wifiControls(wifiSession.panel).state.textContent = error.message;
  }
}

async function exportRecord(record, stateOutput) {
  if (!record) return;
  stateOutput.textContent = "正在导出报告";
  try {
    const payload = await postJson("/api/performance/report", { record });
    stateOutput.textContent = `报告已导出：${payload.html}`;
    window.open(payload.viewUrl, "_blank", "noopener");
  } catch (error) {
    stateOutput.textContent = error.message;
  }
}

function bleCommon(testType, scenario) {
  return {
    testType, port: byId("blePerformancePort").value, baudrate: Number(byId("blePerformanceBaudrate").value),
    target: byId("blePerformanceTarget").value, authKey: byId("blePerformanceAuthKey").value,
    scanTimeoutMs: Number(byId("blePerformanceScanTimeout").value) * 1000,
    stageTimeoutMs: Number(byId("blePerformanceStageTimeout").value) * 1000, scenario,
  };
}

function bleConfig(testType) {
  if (testType === "timing") return { ...bleCommon(testType, byId("bleTimingScenario").value), samples: Number(byId("bleTimingSamples").value) };
  if (testType === "stability") return {
    ...bleCommon(testType, byId("bleStabilityScenario").value), durationSeconds: Number(byId("bleStabilityDuration").value) * 60,
    queryIntervalMs: Number(byId("bleStabilityQueryInterval").value) * 1000,
    rssiIntervalMs: Number(byId("bleStabilityRssiInterval").value) * 1000,
    autoReconnect: byId("bleStabilityAutoReconnect").value === "1",
  };
  if (testType === "cycle") return {
    ...bleCommon(testType, byId("bleCycleScenario").value), cycles: Number(byId("bleCycleCount").value),
    cooldownMs: Number(byId("bleCycleCooldown").value), retries: Number(byId("bleCycleRetries").value),
  };
  return {
    ...bleCommon(testType, byId("bleStressScenario").value), durationSeconds: Number(byId("bleStressDuration").value) * 60,
    startIntervalMs: Number(byId("bleStressStartInterval").value), minIntervalMs: Number(byId("bleStressMinInterval").value),
    stepEvery: Number(byId("bleStressStepEvery").value),
  };
}

function bleControls(panel) {
  return { state: panel.querySelector("[data-ble-state]"), run: panel.querySelector("[data-ble-run]"), stop: panel.querySelector("[data-ble-stop]"), exportButton: panel.querySelector("[data-ble-export]") };
}

function setBleRunning(panel, running) {
  const controls = bleControls(panel);
  bleWorkspace.querySelectorAll("[data-ble-run]").forEach((button) => { button.disabled = running; });
  controls.stop.disabled = !running;
  controls.exportButton.disabled = running || !bleSession.record;
}

function renderBleEvent(event) {
  appendLines(bleOutput, [JSON.stringify(event, null, 0)]);
  const metrics = event.metrics || (event.type === "metric" ? { [event.name]: event.value } : null);
  if (!metrics) return;
  Object.entries(metrics).forEach(([name, value]) => {
    const output = bleWorkspace.querySelector(`[data-ble-metric="${name}"]`);
    if (output) output.textContent = value == null ? "—" : `${value} ms`;
  });
}

async function pollBleSession() {
  if (!bleSession.id || bleSession.stopped) return;
  try {
    const payload = await postJson("/api/performance/ble/poll", { sessionId: bleSession.id, cursor: bleSession.cursor });
    bleSession.cursor = payload.cursor;
    payload.events.forEach(renderBleEvent);
    const controls = bleControls(bleSession.panel);
    controls.state.textContent = payload.state === "running" ? "运行中" : payload.state;
    if (["completed", "failed", "stopped"].includes(payload.state)) {
      bleSession.record = payload.record || null;
      setBleRunning(bleSession.panel, false);
      controls.state.textContent = payload.state === "completed" ? "测试完成" : (payload.error || payload.state);
      const metrics = bleSession.record?.summary?.metrics;
      if (metrics) renderBleEvent({ type: "summary", metrics });
      return;
    }
    window.setTimeout(pollBleSession, 300);
  } catch (error) {
    bleControls(bleSession.panel).state.textContent = error.message;
    setBleRunning(bleSession.panel, false);
  }
}

async function startBleTest(testType, panel) {
  if (bleSession.id && !bleSession.record) return;
  Object.assign(bleSession, { id: "", cursor: 0, record: null, panel, stopped: false });
  bleOutput.textContent = "正在启动…";
  setBleRunning(panel, true);
  bleControls(panel).state.textContent = "正在打开ESP32串口";
  try {
    const payload = await postJson("/api/performance/ble/start", bleConfig(testType));
    bleSession.id = payload.sessionId;
    pollBleSession();
  } catch (error) {
    bleControls(panel).state.textContent = error.message;
    setBleRunning(panel, false);
  }
}

async function stopBleTest() {
  if (!bleSession.id) return;
  bleSession.stopped = true;
  try {
    await postJson("/api/performance/ble/stop", { sessionId: bleSession.id });
    bleControls(bleSession.panel).state.textContent = "正在停止";
    bleSession.stopped = false;
    pollBleSession();
  } catch (error) {
    bleControls(bleSession.panel).state.textContent = error.message;
  }
}

async function refreshPorts() {
  const buttons = [byId("refreshSerialPorts"), byId("refreshBlePorts")];
  buttons.forEach((button) => { button.disabled = true; });
  try {
    const payload = await postJson("/api/performance/ports");
    for (const select of [byId("wifiTtlPort"), byId("blePerformancePort")]) {
      const previous = select.value;
      select.replaceChildren(new Option("请选择串口", ""));
      payload.ports.forEach((port) => select.add(new Option(`${port.device} — ${port.description || port.hwid}`, port.device)));
      if ([...select.options].some((option) => option.value === previous)) select.value = previous;
    }
  } catch (error) {
    appendLines(wifiOutput, [`串口枚举失败：${error.message}`]);
  } finally {
    buttons.forEach((button) => { button.disabled = false; });
  }
}

function bindActions() {
  wifiWorkspace.querySelectorAll("input").forEach((input) => input.addEventListener("input", previewCommands));
  wifiWorkspace.querySelectorAll("[data-performance-run]").forEach((button) => button.addEventListener("click", () => startWifiTest(button.dataset.performanceRun, button.closest("[data-performance-page]"))));
  wifiWorkspace.querySelectorAll("[data-performance-stop]").forEach((button) => button.addEventListener("click", stopWifiTest));
  wifiWorkspace.querySelectorAll("[data-performance-export]").forEach((button) => button.addEventListener("click", () => exportRecord(wifiSession.record, wifiControls(button.closest("[data-performance-page]")).state)));
  wifiWorkspace.querySelector("[data-performance-clear]").addEventListener("click", () => { wifiOutput.textContent = "等待开始测试"; });
  bleWorkspace.querySelectorAll("[data-ble-run]").forEach((button) => button.addEventListener("click", () => startBleTest(button.dataset.bleRun, button.closest("[data-performance-page]"))));
  bleWorkspace.querySelectorAll("[data-ble-stop]").forEach((button) => button.addEventListener("click", stopBleTest));
  bleWorkspace.querySelectorAll("[data-ble-export]").forEach((button) => button.addEventListener("click", () => exportRecord(bleSession.record, bleControls(button.closest("[data-performance-page]")).state)));
  byId("clearBlePerformanceOutput").addEventListener("click", () => { bleOutput.textContent = "等待开始测试"; });
  byId("refreshSerialPorts").addEventListener("click", refreshPorts);
  byId("refreshBlePorts").addEventListener("click", refreshPorts);
  previewCommands();
}

bindWorkspaceNavigation();
bindPerformanceTabs(wifiWorkspace);
bindPerformanceTabs(bleWorkspace);
bindActions();
setWorkspace("mqtt");
refreshPorts();
