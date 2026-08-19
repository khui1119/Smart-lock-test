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
    return value.slice(0, MAX_DEVICES).map((item, index) => ({
      name: String(item?.name || `设备 ${index + 1}`),
      port: String(item?.port || ""),
      target: String(item?.target || ""),
    }));
  } catch (_) {
    return [];
  }
}

function stateText(state) {
  return ({ starting: "准备中", preparing: "连接 ESP32", ready: "ESP32 已就绪", running: "测试中", completed: "已完成", failed: "失败", stopped: "已停止" })[state] || state || "未运行";
}

function compactEvent(event) {
  const compact = {};
  ["type", "stage", "status", "operation", "value", "rttMs", "reason", "message", "code"].forEach((key) => {
    if (event?.[key] !== undefined) compact[key] = event[key];
  });
  return Object.keys(compact).length ? compact : { type: event?.type || "event" };
}

export function initBleMultiDevice({ postJson, getActiveConfig, appendOutput, getDefaultAuthKey, onSerialReleased }) {
  const dialog = document.getElementById("bleMultiDeviceDialog");
  const openButton = document.getElementById("openBleMultiDevice");
  if (!dialog || !openButton) return null;
  const list = dialog.querySelector("[data-ble-multi-devices]");
  const addButton = dialog.querySelector("[data-ble-multi-add]");
  const refreshButton = dialog.querySelector("[data-ble-multi-refresh]");
  const runButton = dialog.querySelector("[data-ble-multi-run]");
  const stopButton = dialog.querySelector("[data-ble-multi-stop]");
  const exportButton = dialog.querySelector("[data-ble-multi-export]");
  const message = dialog.querySelector("[data-ble-multi-message]");
  const stateOutput = dialog.querySelector("[data-ble-multi-state]");
  const testOutput = dialog.querySelector("[data-ble-multi-test]");
  const countOutput = openButton.querySelector("[data-ble-multi-count]");
  const session = { id: "", cursor: 0, record: null, running: false };
  let ports = [];

  function rows() {
    return [...list.querySelectorAll("[data-ble-multi-device]")];
  }

  function saveRows() {
    try {
      const safe = rows().map((row) => ({
        name: row.querySelector("[data-field=name]").value,
        port: row.querySelector("[data-field=port]").value,
        target: row.querySelector("[data-field=target]").value,
      }));
      localStorage.setItem(STORAGE_KEY, JSON.stringify(safe));
    } catch (_) { /* Browser storage is optional. */ }
  }

  function updateCount() {
    countOutput.textContent = `${rows().length}/${MAX_DEVICES}`;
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
    row.dataset.deviceId = `device-${index}`;

    const fields = [
      ["设备名称", "name", "input"],
      ["ESP32 串口", "port", "select"],
      ["目标 SN/名称", "target", "input"],
      ["认证密钥", "authKey", "input"],
    ];
    fields.forEach(([labelText, fieldName, tag]) => {
      const label = document.createElement("label");
      label.textContent = labelText;
      const field = document.createElement(tag);
      field.dataset.field = fieldName;
      field.autocomplete = "off";
      if (fieldName === "name") field.value = data.name || `设备 ${index}`;
      if (fieldName === "target") field.value = data.target || "";
      if (fieldName === "authKey") field.value = getDefaultAuthKey() || "";
      if (fieldName === "port") fillPortSelect(field, data.port || "");
      field.addEventListener("input", saveRows);
      field.addEventListener("change", saveRows);
      label.append(field);
      row.append(label);
    });
    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "ble-multi-remove";
    remove.title = "删除该设备";
    remove.textContent = "×";
    remove.addEventListener("click", () => {
      if (session.running) return;
      row.remove();
      rows().forEach((item, rowIndex) => { item.dataset.deviceId = `device-${rowIndex + 1}`; });
      saveRows();
      updateCount();
    });
    row.append(remove);
    const status = document.createElement("output");
    status.className = "ble-multi-device-status";
    status.dataset.bleMultiDeviceStatus = "";
    status.textContent = "待启动";
    row.append(status);
    list.append(row);
    updateCount();
  }

  function setRunning(running) {
    session.running = running;
    runButton.disabled = running;
    stopButton.disabled = !running;
    exportButton.disabled = running || !session.record;
    refreshButton.disabled = running;
    rows().forEach((row) => {
      row.querySelectorAll("input,select,.ble-multi-remove").forEach((field) => { field.disabled = running; });
    });
    updateCount();
  }

  function currentDevices() {
    return rows().map((row) => ({
      name: row.querySelector("[data-field=name]").value.trim(),
      port: row.querySelector("[data-field=port]").value,
      target: row.querySelector("[data-field=target]").value.trim(),
      authKey: row.querySelector("[data-field=authKey]").value,
    }));
  }

  function updateDeviceState(event) {
    const row = rows().find((item) => item.dataset.deviceId === event.deviceId);
    if (!row) return;
    let state = event.state;
    let detail = event.error || "";
    if (event.type === "device-transmit" && event.command?.command === "run") state = "running";
    if (event.type === "device-receive") {
      const received = event.event || {};
      if (received.type === "result") state = received.status || "completed";
      else if (received.type === "error") { state = "failed"; detail = received.message || "ESP32 返回错误"; }
      else if (received.stage) { state = "running"; detail = received.stage; }
    }
    if (state) row.dataset.state = state;
    row.querySelector("[data-ble-multi-device-status]").textContent = `${stateText(state || row.dataset.state)}${detail ? ` · ${detail}` : ""}`;
  }

  function renderEvent(event) {
    updateDeviceState(event);
    const prefix = `[${event.name || event.deviceId || "设备"} · ${event.port || "-"}]`;
    if (event.type === "device-transmit") appendOutput(`${prefix} → ESP32 ${JSON.stringify(event.command)}`);
    else if (event.type === "device-receive") appendOutput(`${prefix} ← ESP32 ${JSON.stringify(compactEvent(event.event))}`);
    else appendOutput(`${prefix} ${stateText(event.state)}${event.error ? `：${event.error}` : ""}`);
  }

  function applyFinalRecord(record) {
    const deviceResults = record?.summary?.devices || [];
    deviceResults.forEach((result) => updateDeviceState({
      type: "device-state",
      deviceId: result.id,
      state: result.status === "completed" && result.passed ? "completed" : result.status || "failed",
      error: result.error || (!result.passed ? result.message : ""),
    }));
  }

  async function poll() {
    if (!session.id) return;
    try {
      const payload = await postJson("/api/performance/ble-multi/poll", { sessionId: session.id, cursor: session.cursor });
      session.cursor = payload.cursor;
      payload.events.forEach(renderEvent);
      stateOutput.textContent = stateText(payload.state);
      if (TERMINAL.has(payload.state)) {
        session.record = payload.record || null;
        setRunning(false);
        applyFinalRecord(session.record);
        const verdict = session.record?.evaluation?.message || stateText(payload.state);
        stateOutput.textContent = payload.error || verdict;
        message.textContent = payload.error ? `执行失败：${payload.error}` : `执行完成：${verdict}`;
        return;
      }
      setTimeout(poll, 300);
    } catch (error) {
      setRunning(false);
      stateOutput.textContent = "轮询失败";
      message.textContent = error.message;
    }
  }

  async function refreshPorts() {
    refreshButton.disabled = true;
    try {
      const payload = await postJson("/api/performance/ports");
      ports = payload.ports || [];
      rows().forEach((row) => {
        const select = row.querySelector("[data-field=port]");
        fillPortSelect(select, select.value);
      });
      message.textContent = `已发现 ${ports.length} 个串口。`;
    } catch (error) {
      message.textContent = `刷新串口失败：${error.message}`;
    } finally {
      refreshButton.disabled = session.running;
    }
  }

  async function start() {
    let config;
    try {
      config = getActiveConfig();
    } catch (error) {
      message.textContent = error.message;
      return;
    }
    const devices = currentDevices();
    if (!devices.length || devices.some((item) => !item.name || !item.port || !item.target || !item.authKey)) {
      message.textContent = "请完整填写每台设备的名称、ESP32 串口、目标 SN/名称和认证密钥。";
      return;
    }
    Object.assign(session, { id: "", cursor: 0, record: null });
    rows().forEach((row) => {
      row.dataset.state = "starting";
      row.querySelector("[data-ble-multi-device-status]").textContent = "准备中";
    });
    setRunning(true);
    stateOutput.textContent = "准备中";
    message.textContent = "正在逐台确认 ESP32；全部就绪后同步开始。";
    appendOutput(`[多设备并行] 开始准备 ${devices.length} 台锁，测试项：${TEST_LABELS[config.testType] || config.testType}`);
    try {
      const payload = await postJson("/api/performance/ble-multi/start", { ...config, devices });
      session.id = payload.sessionId;
      onSerialReleased();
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
    try {
      await postJson("/api/performance/ble-multi/stop", { sessionId: session.id });
    } catch (error) {
      message.textContent = `停止失败：${error.message}`;
    }
  }

  async function exportReport() {
    if (!session.record) return;
    exportButton.disabled = true;
    try {
      const payload = await postJson("/api/performance/report", { record: session.record });
      message.textContent = `汇总报告已导出；另生成 ${payload.deviceReports?.length || 0} 份设备独立报告。`;
      window.open(payload.viewUrl, "_blank", "noopener");
    } catch (error) {
      message.textContent = `导出失败：${error.message}`;
    } finally {
      exportButton.disabled = false;
    }
  }

  function refreshCurrentTest() {
    try {
      const config = getActiveConfig();
      testOutput.textContent = TEST_LABELS[config.testType] || config.testType;
      return true;
    } catch (error) {
      testOutput.textContent = "请切换到单锁性能测试项";
      message.textContent = error.message;
      return false;
    }
  }

  const stored = safeStoredDevices();
  (stored.length ? stored : [{ name: "设备 1" }, { name: "设备 2" }]).forEach(addRow);
  openButton.addEventListener("click", () => {
    refreshCurrentTest();
    dialog.showModal();
    refreshPorts();
  });
  addButton.addEventListener("click", () => { addRow(); saveRows(); });
  refreshButton.addEventListener("click", refreshPorts);
  runButton.addEventListener("click", start);
  stopButton.addEventListener("click", stop);
  exportButton.addEventListener("click", exportReport);
  setRunning(false);
  return { refreshPorts };
}
