import { bindBleAuthKeyHistory } from "./ble-auth-key-history.mjs";
import { readSharedBleConnection, writeSharedBleConnection } from "./persistence.mjs";

const cards = [...document.querySelectorAll("[data-shared-ble-connection]")];
const SHARED_BLE_SESSION_STORAGE_KEY = "protocolAutomationSharedBleSessionV1";
let devices = [];
window.sharedBleSessionId = window.sharedBleSessionId || "";

function rememberSession(sessionId) {
  window.sharedBleSessionId = String(sessionId || "");
  try {
    if (window.sharedBleSessionId) sessionStorage.setItem(SHARED_BLE_SESSION_STORAGE_KEY, window.sharedBleSessionId);
    else sessionStorage.removeItem(SHARED_BLE_SESSION_STORAGE_KEY);
  } catch (_) { /* Ignore unavailable browser storage. */ }
}

function storedSessionId() {
  try { return sessionStorage.getItem(SHARED_BLE_SESSION_STORAGE_KEY) || ""; }
  catch (_) { return ""; }
}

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
  cards.forEach((card) => { const status = field(card, "status"); status.textContent = text; status.title = text; status.className = `ble-connection-status ${kind}`.trim(); });
}
function syncInputs(source) {
  const values = sourceValues(source);
  cards.forEach((card) => {
    if (card === source) return;
    field(card, "keyword").value = values.keyword;
    field(card, "auth").value = values.authKey;
    field(card, "timeout").value = values.timeout;
    field(card, "device").value = values.address;
  });
  writeSharedBleConnection(values);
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
    rememberSession(result.sessionId);
    if (result.matchedDevice?.address) {
      const index = devices.findIndex((item) => item.address === result.matchedDevice.address);
      if (index >= 0) devices[index] = result.matchedDevice;
      else devices.unshift(result.matchedDevice);
    }
    const address = result.address || result.matchedDevice?.address || values.address;
    renderDevices(address); syncInputs(card); setConnected(true, { address, matchedDevice: result.matchedDevice || null, profile: result.profile || null }); setStatus(`已连接：${address}`, "ok");
  } catch (error) { rememberSession(""); setConnected(false); setStatus(error.message, "bad"); }
}

async function disconnect() {
  const sessionId = window.sharedBleSessionId;
  if (!sessionId) return;
  setStatus("正在断开", "warn");
  try { await postJson("/api/ble/disconnect", { sessionId }); setStatus("已断开"); }
  catch (error) { setStatus(`断开失败：${error.message}`, "bad"); }
  finally { rememberSession(""); setConnected(false); }
}

cards.forEach((card) => {
  bindBleAuthKeyHistory({ input: field(card, "auth"), history: field(card, "auth-history"), toggle: field(card, "auth-history-toggle") }).render();
  field(card, "scan").addEventListener("click", () => scan(card));
  field(card, "connect").addEventListener("click", () => connect(card));
  field(card, "disconnect").addEventListener("click", disconnect);
  ["keyword", "device", "auth", "timeout"].forEach((name) => {
    field(card, name).addEventListener("input", () => syncInputs(card));
    field(card, name).addEventListener("change", () => syncInputs(card));
  });
});
window.addEventListener("ble-automation-connection-change", (event) => {
  const detail = event.detail || {};
  rememberSession(detail.sessionId || "");
  if (detail.matchedDevice?.address) {
    const index = devices.findIndex((item) => item.address === detail.matchedDevice.address);
    if (index >= 0) devices[index] = detail.matchedDevice;
    else devices.unshift(detail.matchedDevice);
    renderDevices(detail.matchedDevice.address);
  }
  setConnected(Boolean(detail.connected));
  setStatus(detail.connected ? `已连接：${detail.address || detail.matchedDevice?.address || "已认证设备"}` : "未连接", detail.connected ? "ok" : "");
});
const restored = readSharedBleConnection();
if (restored.address) devices = [{ address: restored.address, name: "上次选择的设备" }];
renderDevices(restored.address || "");
cards.forEach((card) => {
  field(card, "keyword").value = restored.keyword || "";
  field(card, "auth").value = restored.authKey || "";
  field(card, "timeout").value = restored.timeout || 8;
  field(card, "device").value = restored.address || "";
});

async function restoreSession() {
  const sessionId = storedSessionId();
  if (!sessionId) { setConnected(false); return; }
  try {
    const status = await postJson("/api/ble/status", { sessionId });
    if (!status.connected || !status.authenticated) throw new Error("BLE 会话已失效");
    rememberSession(sessionId);
    if (status.address) {
      const index = devices.findIndex((item) => item.address === status.address);
      const restoredDevice = { address: status.address, name: "已连接设备" };
      if (index >= 0) devices[index] = { ...devices[index], ...restoredDevice };
      else devices.unshift(restoredDevice);
      renderDevices(status.address);
      writeSharedBleConnection({ ...readSharedBleConnection(), address: status.address });
    }
    setConnected(true, { address: status.address || "" });
    setStatus(`已连接：${status.address || "已认证设备"}`, "ok");
  } catch (_) {
    rememberSession("");
    setConnected(false);
    setStatus("未连接");
  }
}

restoreSession();
