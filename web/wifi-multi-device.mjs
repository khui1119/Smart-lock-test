import { scopedStorageKey } from "./storage-scope.mjs";
const MAX_DEVICES = 50;
const STORAGE_KEY = scopedStorageKey("mqtt-protocol-automation.wifi-multi-devices.v1");
const ENABLED_STORAGE_KEY = `${STORAGE_KEY}.enabled`;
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
    const value = JSON.parse((window.SMARTLOCK_STORAGE || window.localStorage).getItem(STORAGE_KEY) || "[]");
    if (!Array.isArray(value)) return [];
    return value.slice(0, MAX_DEVICES).map((item) => ({
      sn: String(item?.sn || item?.uuid || ""), host: String(item?.host || ""),
    })).filter((item) => item.sn || item.host);
  } catch (_) { return []; }
}

function storedEnabled(hasDevices) {
  try {
    const value = (window.SMARTLOCK_STORAGE || window.localStorage).getItem(ENABLED_STORAGE_KEY);
    return value === null ? hasDevices : value === "true";
  } catch (_) { return hasDevices; }
}

export function initWifiMultiDevice({ postJson, appendOutput, onStateChange, onComplete }) {
  const dialog = document.getElementById("wifiMultiDeviceDialog");
  const control = document.getElementById("wifiMultiDeviceControl");
  const openButton = document.getElementById("openWifiMultiDevice");
  const enabledInput = document.getElementById("wifiMultiDeviceEnabled");
  if (!dialog || !control || !openButton || !enabledInput) return null;
  const list = dialog.querySelector("[data-wifi-multi-devices]");
  const addButton = dialog.querySelector("[data-wifi-multi-add]");
  const cancelButton = dialog.querySelector("[data-wifi-multi-cancel]");
  const saveButton = dialog.querySelector("[data-wifi-multi-save]");
  const message = dialog.querySelector("[data-wifi-multi-message]");
  const countOutput = openButton.querySelector("[data-wifi-multi-count]");
  const session = { id: "", cursor: 0, running: false };
  let savedDevices = storedDevices();
  let enabled = savedDevices.length > 0 && storedEnabled(true);
  let enableAfterSave = false;

  const rows = () => [...list.querySelectorAll("[data-wifi-multi-device]")];
  const currentDevices = () => rows().map((row) => ({
    sn: row.querySelector("[data-field=sn]").value.trim(),
    host: row.querySelector("[data-field=host]").value.trim(),
  }));
  const configuredDevices = () => currentDevices().filter((device) => device.sn || device.host);

  function saveRows() {
    savedDevices = configuredDevices();
    enabled = savedDevices.length > 0 && (enabled || enableAfterSave);
    try { (window.SMARTLOCK_STORAGE || window.localStorage).setItem(STORAGE_KEY, JSON.stringify(savedDevices)); }
    catch (_) { /* Browser storage is optional. */ }
    storeEnabled();
  }

  function storeEnabled() {
    try { (window.SMARTLOCK_STORAGE || window.localStorage).setItem(ENABLED_STORAGE_KEY, String(enabled)); }
    catch (_) { /* Browser storage is optional. */ }
  }

  function renderDevices(devices) {
    list.replaceChildren();
    devices.forEach(addRow);
    updateCount();
  }

  function updateCount() {
    const count = savedDevices.length;
    const active = enabled && count > 0;
    countOutput.textContent = active ? `多设备 · ${count}/${MAX_DEVICES}` : `单设备 · ${count}/${MAX_DEVICES}`;
    control.classList.toggle("is-enabled", active);
    enabledInput.checked = active;
    openButton.disabled = !active || session.running;
    enabledInput.setAttribute("aria-label", `${active ? "关闭" : "启用"} WiFi 多设备模式${count ? `，已配置 ${count} 台设备` : ""}`);
    openButton.setAttribute("aria-label", `打开 WiFi 多设备并行配置，当前为${active ? `多设备模式，共 ${count} 台` : `单设备模式，已配置 ${count} 台`}`);
    addButton.disabled = session.running || rows().length >= MAX_DEVICES;
  }

  function addRow(data = {}) {
    if (rows().length >= MAX_DEVICES) return;
    const index = rows().length + 1;
    const row = document.createElement("section");
    row.className = "wifi-multi-device-row";
    row.dataset.wifiMultiDevice = "";
    [["设备 SN / UUID", "sn", data.sn], ["目标 IP（MQTT 并发/稳定性可留空）", "host", data.host]].forEach(([labelText, name, value]) => {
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
    enabledInput.disabled = running;
    rows().forEach((row) => row.querySelectorAll("input,button").forEach((field) => { field.disabled = running; }));
    addButton.disabled = running || rows().length >= MAX_DEVICES;
    saveButton.disabled = running;
    updateCount();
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
        setRunning(false);
        onComplete(payload.record || null, payload);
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
    const hostRequired = !["mqtt-concurrency", "wifi-stability"].includes(config.testType);
    const missing = devices.some((device) => !device.sn || (hostRequired && !device.host));
    if (!devices.length || missing) {
      throw new Error(!hostRequired
        ? "请填写每台设备的 SN / UUID。"
        : "请完整填写每台设备的 SN / UUID 和目标 IP。");
    }
    Object.assign(session, { id: "", cursor: 0 });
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
  enabledInput.addEventListener("change", () => {
    if (!enabledInput.checked) {
      enabled = false;
      storeEnabled();
      updateCount();
      return;
    }
    if (savedDevices.length) {
      enabled = true;
      storeEnabled();
      updateCount();
      return;
    }
    enabled = false;
    enableAfterSave = true;
    updateCount();
    renderDevices(savedDevices);
    message.textContent = "请至少添加并保存一台设备，保存后将启用多设备模式。";
    dialog.showModal();
    requestAnimationFrame(() => dialog.querySelector("input, [data-wifi-multi-add]")?.focus());
  });
  openButton.addEventListener("click", () => {
    if (!enabled || !savedDevices.length || session.running) return;
    enableAfterSave = false;
    renderDevices(savedDevices);
    message.textContent = "修改尚未保存。点击“保存”提交；右上角 × 或 Esc 将放弃本次修改。";
    dialog.showModal();
    requestAnimationFrame(() => dialog.querySelector("input, [data-wifi-multi-add]")?.focus());
  });
  addButton.addEventListener("click", () => { addRow(); dialog.querySelector("[data-wifi-multi-device]:last-child input")?.focus(); });
  cancelButton.addEventListener("click", () => dialog.close());
  saveButton.addEventListener("click", () => { saveRows(); dialog.close(); });
  dialog.addEventListener("close", () => { enableAfterSave = false; renderDevices(savedDevices); (openButton.disabled ? enabledInput : openButton).focus(); });
  updateCount();
  return {
    hasConfiguredDevices: () => enabled && savedDevices.length > 0,
    start,
    stop,
  };
}
