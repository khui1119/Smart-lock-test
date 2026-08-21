const MAX_DEVICES = 5;
const STORAGE_KEY = "mqtt-protocol-automation.ble-multi-devices.v1";
const TERMINAL = new Set(["completed", "failed", "stopped"]);
const TEST_LABELS = {
  timing: "连接建立时长测试",
  stability: "长时间连接稳定性",
  cycle: "反复连接稳定性测试",
  stress: "BLE 连续业务压力测试",
  parametersweep: "BLE 链路参数组合压力测试",
};

function safeStoredDevices() {
  try {
    const value = JSON.parse(localStorage.getItem(STORAGE_KEY) || "[]");
    if (!Array.isArray(value)) return [];
    return value.slice(0, MAX_DEVICES).map((item) => ({
      port: String(item?.port || ""),
      target: String(item?.target || ""),
    })).filter((item) => item.port || item.target);
  } catch (_) {
    return [];
  }
}

function compactEvent(event) {
  const compact = {};
  ["type", "stage", "status", "operation", "value", "rttMs", "reason", "message", "code"].forEach((key) => {
    if (event?.[key] !== undefined) compact[key] = event[key];
  });
  return Object.keys(compact).length ? compact : { type: event?.type || "event" };
}

export function initBleMultiDevice({ postJson, appendOutput, getDefaultAuthKey, onSerialReleased, onRunningChange, onStateChange, onComplete }) {
  const dialog = document.getElementById("bleMultiDeviceDialog");
  const openButton = document.getElementById("openBleMultiDevice");
  if (!dialog || !openButton) return null;
  const list = dialog.querySelector("[data-ble-multi-devices]");
  const addButton = dialog.querySelector("[data-ble-multi-add]");
  const refreshButton = dialog.querySelector("[data-ble-multi-refresh]");
  const cancelButton = dialog.querySelector("[data-ble-multi-cancel]");
  const saveButton = dialog.querySelector("[data-ble-multi-save]");
  const message = dialog.querySelector("[data-ble-multi-message]");
  const countOutput = openButton.querySelector("[data-ble-multi-count]");
  const session = { id: "", cursor: 0, record: null, running: false };
  let ports = [];
  let savedDevices = safeStoredDevices();

  const rows = () => [...list.querySelectorAll("[data-ble-multi-device]")];
  const currentDevices = () => rows().map((row) => ({
    port: row.querySelector("[data-field=port]").value,
    target: row.querySelector("[data-field=target]").value.trim(),
    authKey: row.querySelector("[data-field=authKey]").value,
  }));
  const configuredDevices = () => currentDevices().filter((device) => device.port || device.target);

  function saveRows() {
    savedDevices = configuredDevices().map(({ port, target }) => ({ port, target }));
    try { localStorage.setItem(STORAGE_KEY, JSON.stringify(savedDevices)); }
    catch (_) { /* Browser storage is optional. */ }
  }

  function updateCount() {
    countOutput.textContent = `${configuredDevices().length}/${MAX_DEVICES}`;
    addButton.disabled = session.running || rows().length >= MAX_DEVICES;
  }

  function fillPortSelect(select, selected = "") {
    select.replaceChildren(new Option("请选择 ESP32 串口", ""));
    ports.forEach((port) => select.add(new Option(`${port.device} — ${port.description || port.hwid || "USB串口"}`, port.device)));
    if (selected && ![...select.options].some((option) => option.value === selected)) select.add(new Option(`${selected} — 当前配置`, selected));
    select.value = selected;
  }

  function addRow(data = {}) {
    if (rows().length >= MAX_DEVICES) return;
    const index = rows().length + 1;
    const row = document.createElement("section");
    row.className = "ble-multi-device-row";
    row.dataset.bleMultiDevice = "";
    const fields = [
      ["ESP32 串口", "port", "select"],
      ["设备 SN", "target", "input"],
      ["认证密钥", "authKey", "input"],
    ];
    fields.forEach(([labelText, fieldName, tag]) => {
      const label = document.createElement("label");
      label.textContent = labelText;
      const field = document.createElement(tag);
      field.dataset.field = fieldName;
      field.autocomplete = "off";
      if (fieldName === "target") field.value = data.target || "";
      if (fieldName === "authKey") field.value = data.authKey || getDefaultAuthKey() || "";
      if (fieldName === "port") fillPortSelect(field, data.port || "");
      field.addEventListener("input", updateCount);
      field.addEventListener("change", updateCount);
      label.append(field);
      row.append(label);
    });
    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "ble-multi-remove";
    remove.title = "删除该设备";
    remove.setAttribute("aria-label", `删除第 ${index} 台设备`);
    remove.textContent = "×";
    remove.addEventListener("click", () => {
      if (session.running) return;
      row.remove();
      rows().forEach((item, rowIndex) => {
        item.querySelector(".ble-multi-remove")?.setAttribute("aria-label", `删除第 ${rowIndex + 1} 台设备`);
      });
      updateCount();
    });
    row.append(remove);
    list.append(row);
    if (session.running) row.querySelectorAll("input,select,button").forEach((field) => { field.disabled = true; });
    updateCount();
  }

  function renderDevices(devices) {
    list.replaceChildren();
    devices.forEach(addRow);
    updateCount();
  }

  function setRunning(running) {
    session.running = running;
    refreshButton.disabled = running;
    saveButton.disabled = running;
    rows().forEach((row) => row.querySelectorAll("input,select,button").forEach((field) => { field.disabled = running; }));
    addButton.disabled = running || rows().length >= MAX_DEVICES;
    onRunningChange(running);
  }

  function renderEvent(event) {
    const prefix = `[${event.name || event.deviceId || "设备"} · ${event.port || "-"}]`;
    if (event.type === "device-transmit") appendOutput(`${prefix} → ESP32 ${JSON.stringify(event.command)}`);
    else if (event.type === "device-receive") appendOutput(`${prefix} ← ESP32 ${JSON.stringify(compactEvent(event.event))}`);
    else appendOutput(`${prefix} ${event.state || "事件"}${event.error ? `：${event.error}` : ""}`);
  }

  async function poll() {
    if (!session.id) return;
    try {
      const payload = await postJson("/api/performance/ble-multi/poll", { sessionId: session.id, cursor: session.cursor });
      session.cursor = payload.cursor;
      (payload.events || []).forEach(renderEvent);
      onStateChange(payload.state, payload.error || "");
      if (TERMINAL.has(payload.state)) {
        session.record = payload.record || null;
        setRunning(false);
        onComplete(session.record, payload);
        return;
      }
      setTimeout(poll, 300);
    } catch (error) {
      setRunning(false);
      onStateChange("failed", error.message);
      onComplete(null, { state: "failed", error: error.message });
    }
  }

  async function refreshPorts({ announce = true } = {}) {
    refreshButton.disabled = true;
    try {
      const payload = await postJson("/api/performance/ports");
      ports = payload.ports || [];
      rows().forEach((row) => {
        const select = row.querySelector("[data-field=port]");
        fillPortSelect(select, select.value);
      });
      if (announce) message.textContent = `已发现 ${ports.length} 个串口。`;
    } catch (error) {
      message.textContent = `刷新串口失败：${error.message}`;
    } finally {
      refreshButton.disabled = session.running;
    }
  }

  async function start(config) {
    const devices = configuredDevices();
    if (!devices.length || devices.some((item) => !item.port || !item.target || !item.authKey)) {
      throw new Error("请完整填写每台设备的 ESP32 串口、设备 SN 和认证密钥。");
    }
    Object.assign(session, { id: "", cursor: 0, record: null });
    setRunning(true);
    onStateChange("starting", "");
    appendOutput(`[多设备并行] 开始准备 ${devices.length} 台锁，测试项：${TEST_LABELS[config.testType] || config.testType}`);
    try {
      const payload = await postJson("/api/performance/ble-multi/start", { ...config, devices });
      session.id = payload.sessionId;
      onSerialReleased();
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
    await postJson("/api/performance/ble-multi/stop", { sessionId: session.id });
  }

  renderDevices(savedDevices);
  openButton.addEventListener("click", () => {
    renderDevices(savedDevices);
    message.textContent = "修改尚未保存。点击“保存并关闭”提交；右上角 × 或 Esc 将放弃本次修改。认证密钥不会保存。";
    dialog.showModal();
    refreshPorts({ announce: false });
    requestAnimationFrame(() => dialog.querySelector("input,select,[data-ble-multi-add]")?.focus());
  });
  addButton.addEventListener("click", () => { addRow(); dialog.querySelector("[data-ble-multi-device]:last-child select")?.focus(); });
  refreshButton.addEventListener("click", () => refreshPorts());
  cancelButton.addEventListener("click", () => dialog.close());
  saveButton.addEventListener("click", () => { saveRows(); dialog.close(); });
  dialog.addEventListener("close", () => { renderDevices(savedDevices); openButton.focus(); });
  updateCount();
  return {
    hasConfiguredDevices: () => configuredDevices().length > 0,
    start,
    stop,
    refreshPorts,
  };
}
