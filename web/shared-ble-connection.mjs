const cards = [...document.querySelectorAll("[data-shared-ble-connection]")];
let devices = [];
window.sharedBleSessionId = window.sharedBleSessionId || "";

async function postJson(path, body = {}) {
  const response = await fetch(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  const payload = await response.json();
  if (!response.ok || payload.ok === false) throw new Error(payload.error || `请求失败：HTTP ${response.status}`);
  return payload;
}

function field(card, name) { return card.querySelector(`[data-shared-ble-${name}]`); }
function sourceValues(card) {
  return { keyword: field(card, "keyword").value.trim(), address: field(card, "device").value, authKey: field(card, "auth").value.trim(), timeout: Number(field(card, "timeout").value) || 8 };
}
function setStatus(text, kind = "") {
  cards.forEach((card) => { const status = field(card, "status"); status.textContent = text; status.className = `ble-connection-status ${kind}`.trim(); });
}
function syncInputs(source) {
  const values = sourceValues(source);
  cards.forEach((card) => {
    if (card === source) return;
    field(card, "keyword").value = values.keyword;
    field(card, "auth").value = values.authKey;
    field(card, "timeout").value = values.timeout;
  });
}
function renderDevices(selected = "") {
  cards.forEach((card) => {
    const select = field(card, "device");
    select.replaceChildren(new Option(devices.length ? "请选择设备" : "未扫描", ""));
    devices.forEach((device) => select.add(new Option(`${device.name || "未命名"} · ${device.address}${device.rssi == null ? "" : ` · ${device.rssi} dBm`}`, device.address)));
    if ([...select.options].some((option) => option.value === selected)) select.value = selected;
  });
}
function setConnected(connected, detail = {}) {
  cards.forEach((card) => {
    field(card, "scan").disabled = connected;
    field(card, "connect").disabled = connected;
    field(card, "disconnect").disabled = !connected;
  });
  window.dispatchEvent(new CustomEvent("shared-ble-connection-change", { detail: { connected, sessionId: window.sharedBleSessionId, ...detail } }));
}

async function scan(card) {
  syncInputs(card); setStatus("正在扫描设备", "warn"); field(card, "scan").disabled = true;
  try {
    const values = sourceValues(card);
    const result = await postJson("/api/ble/scan", { sn: values.keyword, timeout: values.timeout });
    devices = result.devices || []; renderDevices();
    setStatus(devices.length ? `已扫描到 ${devices.length} 台设备` : "未扫描到设备", devices.length ? "" : "warn");
  } catch (error) { setStatus(error.message, "bad"); }
  finally { if (!window.sharedBleSessionId) cards.forEach((item) => { field(item, "scan").disabled = false; }); }
}

async function connect(card) {
  syncInputs(card); const values = sourceValues(card);
  if (!values.address && !values.keyword) { setStatus("请先输入 SN/名称，或扫描并选择设备", "warn"); return; }
  setStatus("正在连接并认证", "warn");
  cards.forEach((item) => { field(item, "connect").disabled = true; field(item, "scan").disabled = true; });
  try {
    const result = await postJson("/api/ble/connect", { ble: { address: values.address, scanSn: values.address ? "" : values.keyword, authKey: values.authKey, timeout: values.timeout, scanTimeout: values.timeout, headerMode: "none", writeWithResponse: true } });
    window.sharedBleSessionId = result.sessionId;
    if (result.matchedDevice?.address) {
      const index = devices.findIndex((item) => item.address === result.matchedDevice.address);
      if (index >= 0) devices[index] = result.matchedDevice;
      else devices.unshift(result.matchedDevice);
    }
    const address = result.address || result.matchedDevice?.address || values.address;
    renderDevices(address); setConnected(true, { address, matchedDevice: result.matchedDevice || null, profile: result.profile || null }); setStatus(`已连接：${address}`, "ok");
  } catch (error) { window.sharedBleSessionId = ""; setConnected(false); setStatus(error.message, "bad"); }
}

async function disconnect() {
  const sessionId = window.sharedBleSessionId;
  if (!sessionId) return;
  setStatus("正在断开", "warn");
  try { await postJson("/api/ble/disconnect", { sessionId }); setStatus("已断开"); }
  catch (error) { setStatus(`断开失败：${error.message}`, "bad"); }
  finally { window.sharedBleSessionId = ""; setConnected(false); }
}

cards.forEach((card) => {
  field(card, "scan").addEventListener("click", () => scan(card));
  field(card, "connect").addEventListener("click", () => connect(card));
  field(card, "disconnect").addEventListener("click", disconnect);
  ["keyword", "auth", "timeout"].forEach((name) => field(card, name).addEventListener("change", () => syncInputs(card)));
});
window.addEventListener("ble-automation-connection-change", (event) => {
  const detail = event.detail || {};
  window.sharedBleSessionId = detail.sessionId || "";
  if (detail.matchedDevice?.address) {
    const index = devices.findIndex((item) => item.address === detail.matchedDevice.address);
    if (index >= 0) devices[index] = detail.matchedDevice;
    else devices.unshift(detail.matchedDevice);
    renderDevices(detail.matchedDevice.address);
  }
  setConnected(Boolean(detail.connected));
  setStatus(detail.connected ? `已连接：${detail.address || detail.matchedDevice?.address || "已认证设备"}` : "未连接", detail.connected ? "ok" : "");
});
setConnected(Boolean(window.sharedBleSessionId));
