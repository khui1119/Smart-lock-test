const MAX_DEVICES = 5;
const STORAGE_KEY = "mqtt-protocol-automation.wifi-multi-devices.v1";
const TERMINAL = new Set(["completed", "failed", "stopped"]);
const MQTT_TYPES = new Set(["mqtt-blocking", "mqtt-concurrency", "wifi-stability"]);
const TEST_LABELS = {
  ping: "Ping 时延与丢包",
  tcp: "TCP 吞吐量",
  udp: "UDP 吞吐、抖动与丢包",
  stress: "TCP 满载 + 并行 Ping",
  "mqtt-blocking": "MQTT 消息堵塞压测",
  "mqtt-concurrency": "MQTT 业务并发压力测试",
  "wifi-stability": "WiFi 稳定性与 MQTT 长连接",
};

function storedDevices() {
  try {
    const value = JSON.parse(localStorage.getItem(STORAGE_KEY) || "[]");
    if (!Array.isArray(value)) return [];
    return value.slice(0, MAX_DEVICES).map((item) => ({
      sn: String(item?.sn || ""), host: String(item?.host || ""), uuid: String(item?.uuid || ""),
    }));
  } catch (_) { return []; }
}

function stateText(state) {
  return ({ starting: "准备中", ready: "等待同步", running: "测试中", completed: "已完成", failed: "失败", stopped: "已停止" })[state] || state || "未运行";
}

export function initWifiMultiDevice({ postJson, getActiveConfig, appendOutput, exportRecord, onRunningChange }) {
  const dialog = document.getElementById("wifiMultiDeviceDialog");
  const openButton = document.getElementById("openWifiMultiDevice");
  if (!dialog || !openButton) return null;
  const list = dialog.querySelector("[data-wifi-multi-devices]");
  const addButton = dialog.querySelector("[data-wifi-multi-add]");
  const runButton = dialog.querySelector("[data-wifi-multi-run]");
  const stopButton = dialog.querySelector("[data-wifi-multi-stop]");
  const exportButton = dialog.querySelector("[data-wifi-multi-export]");
  const message = dialog.querySelector("[data-wifi-multi-message]");
  const stateOutput = dialog.querySelector("[data-wifi-multi-state]");
  const testOutput = dialog.querySelector("[data-wifi-multi-test]");
  const countOutput = openButton.querySelector("[data-wifi-multi-count]");
  const session = { id: "", cursor: 0, record: null, running: false };
  let activeType = "ping";

  const rows = () => [...list.querySelectorAll("[data-wifi-multi-device]")];
  function saveRows() {
    try {
      const safe = rows().map((row) => ({
        sn: row.querySelector("[data-field=sn]").value,
        host: row.querySelector("[data-field=host]").value,
        uuid: row.querySelector("[data-field=uuid]").value,
      }));
      localStorage.setItem(STORAGE_KEY, JSON.stringify(safe));
    } catch (_) { /* Browser storage is optional. */ }
  }

  function updateCount() {
    countOutput.textContent = `${rows().length}/${MAX_DEVICES}`;
    addButton.disabled = session.running || rows().length >= MAX_DEVICES;
  }

  function applyFieldVisibility(row) {
    row.querySelector("[data-field-wrap=host]").classList.toggle("hidden", activeType === "mqtt-concurrency");
    row.querySelector("[data-field-wrap=uuid]").classList.toggle("hidden", !MQTT_TYPES.has(activeType));
  }

  function addRow(data = {}) {
    if (rows().length >= MAX_DEVICES) return;
    const index = rows().length + 1;
    const row = document.createElement("section");
    row.className = "wifi-multi-device-row";
    row.dataset.wifiMultiDevice = "";
    row.dataset.deviceId = `device-${index}`;
    [["设备 SN", "sn", data.sn], ["目标 IP", "host", data.host], ["设备 UUID", "uuid", data.uuid]].forEach(([labelText, name, value]) => {
      const label = document.createElement("label");
      label.dataset.fieldWrap = name;
      label.textContent = labelText;
      const input = document.createElement("input");
      input.dataset.field = name;
      input.value = value || "";
      input.autocomplete = "off";
      input.addEventListener("input", saveRows);
      label.append(input);
      row.append(label);
    });
    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "wifi-multi-remove";
    remove.setAttribute("aria-label", `删除第 ${index} 台设备`);
    remove.textContent = "×";
    remove.addEventListener("click", () => {
      if (session.running) return;
      row.remove();
      rows().forEach((item, rowIndex) => { item.dataset.deviceId = `device-${rowIndex + 1}`; });
      saveRows(); updateCount();
    });
    row.append(remove);
    const status = document.createElement("output");
    status.className = "wifi-multi-device-status";
    status.dataset.wifiMultiDeviceStatus = "";
    status.textContent = "待启动";
    row.append(status);
    list.append(row);
    applyFieldVisibility(row);
    updateCount();
  }

  function setRunning(running) {
    session.running = running;
    runButton.disabled = running;
    stopButton.disabled = !running;
    exportButton.disabled = running || !session.record;
    rows().forEach((row) => row.querySelectorAll("input,button").forEach((field) => { field.disabled = running; }));
    onRunningChange(running);
    updateCount();
  }

  function refreshCurrentTest() {
    try {
      const config = getActiveConfig();
      activeType = config.testType;
      testOutput.textContent = TEST_LABELS[activeType] || activeType;
      rows().forEach(applyFieldVisibility);
      return config;
    } catch (error) {
      message.textContent = error.message;
      return null;
    }
  }

  function currentDevices() {
    return rows().map((row) => ({
      sn: row.querySelector("[data-field=sn]").value.trim(),
      host: row.querySelector("[data-field=host]").value.trim(),
      uuid: row.querySelector("[data-field=uuid]").value.trim(),
    }));
  }

  function renderEvent(event) {
    const row = rows().find((item) => item.dataset.deviceId === event.deviceId);
    if (row && event.type === "device-state") {
      row.dataset.state = event.state;
      row.querySelector("[data-wifi-multi-device-status]").textContent = stateText(event.state);
    }
    if (event.type === "device-output") appendOutput(`[${event.sn}] ${event.line}`);
  }

  async function poll() {
    if (!session.id) return;
    try {
      const payload = await postJson("/api/performance/wifi-multi/poll", { sessionId: session.id, cursor: session.cursor });
      session.cursor = payload.cursor;
      (payload.events || []).forEach(renderEvent);
      stateOutput.textContent = stateText(payload.state);
      if (TERMINAL.has(payload.state)) {
        session.record = payload.record || null;
        setRunning(false);
        const devices = session.record?.summary?.devices || [];
        devices.forEach((device) => {
          const row = rows().find((item) => item.dataset.deviceId === device.id);
          if (!row) return;
          row.dataset.state = device.passed ? "completed" : device.status || "failed";
          row.querySelector("[data-wifi-multi-device-status]").textContent = `${device.passed ? "通过" : "失败"}${device.error ? ` · ${device.error}` : ""}`;
        });
        const verdict = session.record?.evaluation?.message || stateText(payload.state);
        stateOutput.textContent = payload.error || verdict;
        message.textContent = payload.error ? `执行失败：${payload.error}` : `执行完成：${verdict}`;
        return;
      }
      setTimeout(poll, 400);
    } catch (error) {
      setRunning(false);
      stateOutput.textContent = "轮询失败";
      message.textContent = error.message;
    }
  }

  async function start() {
    const config = refreshCurrentTest();
    if (!config) return;
    const devices = currentDevices();
    const missing = devices.some((device) => !device.sn || (activeType !== "mqtt-concurrency" && !device.host) || (MQTT_TYPES.has(activeType) && !device.uuid));
    if (!devices.length || missing) {
      message.textContent = MQTT_TYPES.has(activeType)
        ? "请完整填写每台设备的 SN、目标 IP（MQTT 并发除外）和设备 UUID。"
        : "请完整填写每台设备的 SN 和目标 IP。";
      return;
    }
    Object.assign(session, { id: "", cursor: 0, record: null });
    rows().forEach((row) => {
      row.dataset.state = "starting";
      row.querySelector("[data-wifi-multi-device-status]").textContent = "准备中";
    });
    setRunning(true);
    stateOutput.textContent = "准备中";
    message.textContent = "正在创建独立测试会话；全部就绪后同步开始。";
    appendOutput(`[多设备并行] ${devices.length} 台锁准备同步执行：${TEST_LABELS[activeType] || activeType}`);
    try {
      const payload = await postJson("/api/performance/wifi-multi/start", { ...config, devices });
      session.id = payload.sessionId;
      poll();
    } catch (error) {
      setRunning(false);
      stateOutput.textContent = "启动失败";
      message.textContent = `启动失败：${error.message}`;
    }
  }

  async function stop() {
    if (!session.id) return;
    stopButton.disabled = true;
    message.textContent = "正在停止全部设备…";
    try { await postJson("/api/performance/wifi-multi/stop", { sessionId: session.id }); }
    catch (error) { message.textContent = `停止失败：${error.message}`; }
  }

  const saved = storedDevices();
  (saved.length ? saved : [{}, {}]).forEach(addRow);
  openButton.addEventListener("click", () => {
    refreshCurrentTest();
    dialog.showModal();
    requestAnimationFrame(() => dialog.querySelector("input")?.focus());
  });
  addButton.addEventListener("click", () => { addRow(); saveRows(); });
  runButton.addEventListener("click", start);
  stopButton.addEventListener("click", stop);
  exportButton.addEventListener("click", () => exportRecord(session.record, message));
  dialog.addEventListener("close", () => openButton.focus());
  setRunning(false);
  return { refreshCurrentTest };
}
