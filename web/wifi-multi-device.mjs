const MAX_DEVICES = 5;
const STORAGE_KEY = "mqtt-protocol-automation.wifi-multi-devices.v1";
const TERMINAL = new Set(["completed", "failed", "stopped"]);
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
      sn: String(item?.sn || item?.uuid || ""), host: String(item?.host || ""),
    })).filter((item) => item.sn || item.host);
  } catch (_) { return []; }
}

export function initWifiMultiDevice({ postJson, appendOutput, onRunningChange, onStateChange, onComplete }) {
  const dialog = document.getElementById("wifiMultiDeviceDialog");
  const openButton = document.getElementById("openWifiMultiDevice");
  if (!dialog || !openButton) return null;
  const list = dialog.querySelector("[data-wifi-multi-devices]");
  const addButton = dialog.querySelector("[data-wifi-multi-add]");
  const cancelButton = dialog.querySelector("[data-wifi-multi-cancel]");
  const saveButton = dialog.querySelector("[data-wifi-multi-save]");
  const message = dialog.querySelector("[data-wifi-multi-message]");
  const countOutput = openButton.querySelector("[data-wifi-multi-count]");
  const session = { id: "", cursor: 0, record: null, running: false };
  let savedDevices = storedDevices();

  const rows = () => [...list.querySelectorAll("[data-wifi-multi-device]")];
  const currentDevices = () => rows().map((row) => ({
    sn: row.querySelector("[data-field=sn]").value.trim(),
    host: row.querySelector("[data-field=host]").value.trim(),
  }));
  const configuredDevices = () => currentDevices().filter((device) => device.sn || device.host);

  function saveRows() {
    savedDevices = configuredDevices();
    try { localStorage.setItem(STORAGE_KEY, JSON.stringify(savedDevices)); }
    catch (_) { /* Browser storage is optional. */ }
  }

  function renderDevices(devices) {
    list.replaceChildren();
    devices.forEach(addRow);
    updateCount();
  }

  function updateCount() {
    countOutput.textContent = `${configuredDevices().length}/${MAX_DEVICES}`;
    addButton.disabled = session.running || rows().length >= MAX_DEVICES;
  }

  function addRow(data = {}) {
    if (rows().length >= MAX_DEVICES) return;
    const index = rows().length + 1;
    const row = document.createElement("section");
    row.className = "wifi-multi-device-row";
    row.dataset.wifiMultiDevice = "";
    [["设备 SN / UUID", "sn", data.sn], ["目标 IP（MQTT 并发可留空）", "host", data.host]].forEach(([labelText, name, value]) => {
      const label = document.createElement("label");
      label.textContent = labelText;
      const input = document.createElement("input");
      input.dataset.field = name;
      input.value = value || "";
      input.autocomplete = "off";
      input.addEventListener("input", updateCount);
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
      rows().forEach((item, rowIndex) => {
        item.querySelector(".wifi-multi-remove")?.setAttribute("aria-label", `删除第 ${rowIndex + 1} 台设备`);
      });
      updateCount();
    });
    row.append(remove);
    list.append(row);
    if (session.running) row.querySelectorAll("input,button").forEach((field) => { field.disabled = true; });
    updateCount();
  }

  function setRunning(running) {
    session.running = running;
    rows().forEach((row) => row.querySelectorAll("input,button").forEach((field) => { field.disabled = running; }));
    addButton.disabled = running || rows().length >= MAX_DEVICES;
    saveButton.disabled = running;
    onRunningChange(running);
  }

  function renderEvent(event) {
    if (event.type === "device-output") appendOutput(`[${event.sn}] ${event.line}`);
  }

  async function poll() {
    if (!session.id) return;
    try {
      const payload = await postJson("/api/performance/wifi-multi/poll", { sessionId: session.id, cursor: session.cursor });
      session.cursor = payload.cursor;
      (payload.events || []).forEach(renderEvent);
      onStateChange(payload.state, payload.error || "");
      if (TERMINAL.has(payload.state)) {
        session.record = payload.record || null;
        setRunning(false);
        onComplete(session.record, payload);
        return;
      }
      setTimeout(poll, 400);
    } catch (error) {
      setRunning(false);
      onStateChange("failed", error.message);
      onComplete(null, { state: "failed", error: error.message });
    }
  }

  async function start(config) {
    const devices = configuredDevices();
    const missing = devices.some((device) => !device.sn || (config.testType !== "mqtt-concurrency" && !device.host));
    if (!devices.length || missing) {
      throw new Error(config.testType === "mqtt-concurrency"
        ? "请填写每台设备的 SN / UUID。"
        : "请完整填写每台设备的 SN / UUID 和目标 IP。");
    }
    Object.assign(session, { id: "", cursor: 0, record: null });
    setRunning(true);
    onStateChange("starting", "");
    appendOutput(`[多设备并行] ${devices.length} 台锁准备同步执行：${TEST_LABELS[config.testType] || config.testType}`);
    try {
      const payload = await postJson("/api/performance/wifi-multi/start", { ...config, devices });
      session.id = payload.sessionId;
      poll();
      return payload;
    } catch (error) {
      setRunning(false);
      onStateChange("failed", error.message);
      throw error;
    }
  }

  async function stop() {
    if (!session.id) return;
    await postJson("/api/performance/wifi-multi/stop", { sessionId: session.id });
  }

  renderDevices(savedDevices);
  openButton.addEventListener("click", () => {
    renderDevices(savedDevices);
    message.textContent = "修改尚未保存。点击“保存并关闭”提交；右上角 × 或 Esc 将放弃本次修改。";
    dialog.showModal();
    requestAnimationFrame(() => dialog.querySelector("input, [data-wifi-multi-add]")?.focus());
  });
  addButton.addEventListener("click", () => { addRow(); dialog.querySelector("[data-wifi-multi-device]:last-child input")?.focus(); });
  cancelButton.addEventListener("click", () => dialog.close());
  saveButton.addEventListener("click", () => { saveRows(); dialog.close(); });
  dialog.addEventListener("close", () => { renderDevices(savedDevices); openButton.focus(); });
  updateCount();
  return {
    hasConfiguredDevices: () => configuredDevices().length > 0,
    start,
    stop,
  };
}
