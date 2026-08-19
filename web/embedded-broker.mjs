const byId = (id) => document.getElementById(id);
const state = {
  running: false,
  cursor: 0,
  events: [],
  links: [],
  appliedBrokerRestored: false,
  active: !byId("embeddedBrokerWorkspace").classList.contains("hidden"),
  polling: false,
  lastStatusAt: 0,
};
const APPLIED_BROKER_STORAGE_KEY = "smartLockTestPlatform.appliedEmbeddedBroker.v1";
const MQTT_CONNECTION_GROUPS = [
  ["MQTT 协议自动化", "host", "port", "username", "password"],
  ["BLE 设备入网参数", "bleMqttHost", "bleMqttPort", "bleMqttUsername", "bleMqttPassword"],
  ["BLE/MQTT 一致性", "consistencyBroker", "consistencyBrokerPort", "consistencyUsername", "consistencyPassword"],
  ["MQTT 消息堵塞", "wifiBlockingBroker", "wifiBlockingBrokerPort", "wifiBlockingUsername", "wifiBlockingPassword"],
  ["MQTT 业务并发", "wifiMqttBroker", "wifiMqttBrokerPort", "wifiMqttUsername", "wifiMqttPassword"],
  ["WiFi 稳定性", "wifiStabilityBroker", "wifiStabilityBrokerPort", "wifiStabilityUsername", "wifiStabilityPassword"],
];

async function postJson(path, body = {}) {
  const response = await fetch(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  const payload = await response.json();
  if (!response.ok || payload.ok === false) throw new Error(payload.error || `HTTP ${response.status}`);
  return payload;
}

function setText(id, value) { const node = byId(id); if (node) node.textContent = value ?? "-"; }
function timeText(utcUs) { return utcUs ? new Date(Number(utcUs) / 1000).toLocaleTimeString("zh-CN", { hour12: false, fractionalSecondDigits: 3 }) : "-"; }
function ms(value) { return value == null ? "-" : `${Number(value).toFixed(3)} ms`; }

function brokerConfig() {
  return {
    port: Number(byId("embeddedBrokerPort").value) || 1883,
    username: byId("embeddedBrokerUsername").value.trim(),
    password: byId("embeddedBrokerPassword").value,
  };
}

function renderClients(clients) {
  const body = byId("embeddedBrokerClients");
  body.replaceChildren();
  if (!clients.length) {
    const row = body.insertRow(); const cell = row.insertCell(); cell.colSpan = 4; cell.textContent = "暂无客户端"; return;
  }
  clients.forEach((client) => {
    const row = body.insertRow();
    [client.clientId, client.online ? "在线" : "离线", client.lastEvent || "-", client.disconnectReason ?? "-"].forEach((value) => row.insertCell().textContent = String(value));
    row.classList.toggle("broker-client-online", Boolean(client.online));
  });
}

function renderEvents() {
  const body = byId("embeddedBrokerEvents");
  body.replaceChildren();
  const events = state.events.filter((item) => ["message_in", "message_out"].includes(item.event)).slice(-300).reverse();
  if (!events.length) { const row = body.insertRow(); const cell = row.insertCell(); cell.colSpan = 7; cell.textContent = "等待事件"; return; }
  events.forEach((event) => {
    const row = body.insertRow();
    const direction = event.event === "message_in" ? "→ Broker 收到" : "← Broker 转发";
    [timeText(event.utcUs), direction, event.clientId || "-", event.topic || "-", event.cmd || "-", event.serialNo || "-", `${event.payloadBytes || 0} B`].forEach((value) => row.insertCell().textContent = String(value));
  });
}

function renderLinks(links) {
  state.links = links || [];
  const body = byId("embeddedBrokerLinks");
  body.replaceChildren();
  const recent = state.links.slice(-300).reverse();
  if (!recent.length) { const row = body.insertRow(); const cell = row.insertCell(); cell.colSpan = 6; cell.textContent = "等待可关联的请求和回复"; return; }
  recent.forEach((link) => {
    const row = body.insertRow();
    [`${link.cmd || "-"}\n${link.serialNo}`, ms(link.brokerDownstreamMs), ms(link.lockAndNetworkMs), ms(link.brokerUpstreamMs), ms(link.brokerObservedRttMs), link.complete ? "是" : "否"].forEach((value) => row.insertCell().textContent = String(value));
  });
}

function renderStatus(payload, { announce = false } = {}) {
  state.running = Boolean(payload.running);
  setText("embeddedBrokerState", payload.running ? "Broker 已启动" : "Broker 已停止");
  setText("embeddedBrokerPid", payload.running ? `PID ${payload.pid}` : "-");
  setText("embeddedBrokerVersion", payload.version || "-");
  setText("embeddedBrokerOnlineClients", payload.onlineClients || 0);
  setText("embeddedBrokerEventCount", payload.eventCount || 0);
  setText("embeddedBrokerFirewallHint", payload.firewallHint || "");
  byId("embeddedBrokerStart").disabled = payload.running;
  byId("embeddedBrokerStop").disabled = !payload.running;
  byId("embeddedBrokerApplyAll").disabled = !payload.running;
  ["embeddedBrokerPort", "embeddedBrokerUsername", "embeddedBrokerPassword"].forEach((id) => { byId(id).disabled = payload.running; });
  const select = byId("embeddedBrokerLanAddress");
  const previous = select.value;
  select.replaceChildren();
  (payload.lanAddresses || []).forEach((address) => select.add(new Option(`${address}:${payload.port}`, address)));
  if (!select.options.length) select.add(new Option("未检测到局域网 IPv4", ""));
  if ([...select.options].some((option) => option.value === previous)) select.value = previous;
  setText("embeddedBrokerLocalAddress", `${select.value || payload.platformHost || "127.0.0.1"}:${payload.port || 1883}`);
  if (payload.loopbackConflict) {
    setText("embeddedBrokerFirewallHint", `检测到其他 Mosquitto 占用 127.0.0.1:${payload.port}（PID ${payload.loopbackConflictPids.join(", ")}）。平台和锁必须统一使用下方局域网 IP，否则请求会进入不同 Broker。`);
  }
  renderClients(payload.clients || []);
  if (payload.lastError) setText("embeddedBrokerMessage", payload.lastError);
  else if (announce) {
    setText(
      "embeddedBrokerMessage",
      payload.running
        ? "Broker 已启动。选择局域网 IP 后，可一键应用到全部 MQTT 页面。"
        : "Broker 已停止，请点击“启动 Broker”。",
    );
  }
}

async function refreshStatus({ announce = false } = {}) {
  try {
    const payload = await postJson("/api/embedded-broker/status");
    renderStatus(payload, { announce });
    if (!state.appliedBrokerRestored) {
      restoreAppliedBrokerFields(payload);
      state.appliedBrokerRestored = true;
    }
  }
  catch (error) { setText("embeddedBrokerMessage", `状态读取失败：${error.message}`); }
}

async function pollEvents() {
  if (!state.running) return;
  try {
    const payload = await postJson("/api/embedded-broker/events", { cursor: state.cursor, limit: 1000 });
    state.cursor = payload.cursor;
    state.events.push(...(payload.events || []));
    if (state.events.length > 2000) state.events.splice(0, state.events.length - 2000);
    renderEvents(); renderLinks(payload.trace?.links || []);
  } catch (error) { setText("embeddedBrokerMessage", `追踪读取失败：${error.message}`); }
}

async function startBroker() {
  byId("embeddedBrokerStart").disabled = true;
  setText("embeddedBrokerMessage", "正在启动 Mosquitto…");
  try {
    const payload = await postJson("/api/embedded-broker/start", brokerConfig());
    state.cursor = 0; state.events = []; state.links = [];
    renderStatus(payload);
    setText("embeddedBrokerMessage", "Broker 已启动。选择局域网 IP 后，可一键应用到全部 MQTT 页面。");
  } catch (error) {
    setText("embeddedBrokerMessage", `启动失败：${error.message}`);
    await refreshStatus();
  }
}

async function stopBroker() {
  byId("embeddedBrokerStop").disabled = true;
  try { renderStatus(await postJson("/api/embedded-broker/stop")); setText("embeddedBrokerMessage", "Broker 已停止。"); }
  catch (error) { setText("embeddedBrokerMessage", `停止失败：${error.message}`); }
}

function fill(id, value) {
  const input = byId(id);
  if (!input) return false;
  input.value = String(value ?? "");
  input.dispatchEvent(new Event("input", { bubbles: true }));
  input.dispatchEvent(new Event("change", { bubbles: true }));
  return true;
}

function applyBrokerFields(config, { announce = true, persist = true } = {}) {
  const applied = [];
  MQTT_CONNECTION_GROUPS.forEach(([name, host, port, username, password]) => {
    if (fill(host, config.host)) {
      fill(port, config.port);
      fill(username, config.username);
      if (config.password !== undefined) fill(password, config.password);
      applied.push(name);
    }
  });
  if (persist) {
    try {
      localStorage.setItem(APPLIED_BROKER_STORAGE_KEY, JSON.stringify({ host: config.host, port: config.port, username: config.username }));
    } catch (_) { /* Ignore unavailable browser storage. */ }
  }
  setText("embeddedBrokerLocalAddress", `${config.host}:${config.port}`);
  if (announce) setText("embeddedBrokerMessage", `已应用到：${applied.join("、")}。全部 MQTT 连接统一使用 ${config.host}:${config.port}，刷新页面后仍会保留。目标 IP 属于 Ping/iperf 测试对象，不会修改。未自动向锁下发配置。`);
}

function restoreAppliedBrokerFields(payload) {
  try {
    const saved = JSON.parse(localStorage.getItem(APPLIED_BROKER_STORAGE_KEY) || "null");
    if (!saved?.host) return;
    const addresses = payload.lanAddresses || [];
    const currentHost = addresses.includes(saved.host) ? saved.host : (byId("embeddedBrokerLanAddress").value || saved.host);
    applyBrokerFields({ host: currentHost, port: Number(saved.port) || payload.port || 1883, username: saved.username || "" }, { announce: false, persist: currentHost !== saved.host });
  } catch (_) { /* Ignore unavailable or malformed browser storage. */ }
}

function applyAll() {
  const config = brokerConfig();
  const host = byId("embeddedBrokerLanAddress").value || "127.0.0.1";
  applyBrokerFields({ ...config, host });
}

async function clearTrace() {
  try {
    await postJson("/api/embedded-broker/trace/clear");
    state.cursor = 0; state.events = []; state.links = []; renderEvents(); renderLinks([]); await refreshStatus();
    setText("embeddedBrokerMessage", "实时 MQTT 事件与链路耗时已清空；Broker 和客户端连接保持不变。");
  } catch (error) { setText("embeddedBrokerMessage", `清空失败：${error.message}`); }
}

async function copyAddress(kind) {
  const port = Number(byId("embeddedBrokerPort").value) || 1883;
  const selectedLan = byId("embeddedBrokerLanAddress").value;
  const host = kind === "local" ? (selectedLan || "127.0.0.1") : selectedLan;
  if (!host) { setText("embeddedBrokerMessage", "没有可复制的局域网 IP。"); return; }
  await navigator.clipboard.writeText(`${host}:${port}`);
  setText("embeddedBrokerMessage", `已复制 ${host}:${port}`);
}

byId("embeddedBrokerStart").addEventListener("click", startBroker);
byId("embeddedBrokerStop").addEventListener("click", stopBroker);
byId("embeddedBrokerApplyAll").addEventListener("click", applyAll);
byId("embeddedBrokerLanAddress").addEventListener("change", () => {
  const host = byId("embeddedBrokerLanAddress").value || "127.0.0.1";
  setText("embeddedBrokerLocalAddress", `${host}:${Number(byId("embeddedBrokerPort").value) || 1883}`);
});
document.querySelectorAll("[data-clear-broker-trace]").forEach((button) => button.addEventListener("click", clearTrace));
document.querySelectorAll("[data-copy-broker]").forEach((button) => button.addEventListener("click", () => copyAddress(button.dataset.copyBroker)));

await refreshStatus({ announce: true });
window.addEventListener("platform-workspace-change", async (event) => {
  state.active = event.detail?.workspace === "embedded-broker";
  if (!state.active || document.hidden) return;
  state.lastStatusAt = Date.now();
  await refreshStatus();
  await pollEvents();
});
setInterval(async () => {
  if (!state.active || document.hidden || state.polling) return;
  state.polling = true;
  try {
    if (Date.now() - state.lastStatusAt >= 5000) {
      await refreshStatus();
      state.lastStatusAt = Date.now();
    }
    await pollEvents();
  } finally {
    state.polling = false;
  }
}, 1000);
