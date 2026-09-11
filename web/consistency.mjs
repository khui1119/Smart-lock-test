import { hydrateMqttConnectionDefaults, readMqttConnection } from "./shared-connection-parameters.mjs";
import {
  normalizeProfileCatalog,
  publishedProfileOptionLabel,
  sortPublishedProfiles,
} from "./device-profile-domain.mjs";

const byId = (id) => document.getElementById(id);
const workspace = byId("consistencyWorkspace");
let sessionId = "";
let cases = [];
let records = [];

async function json(url, options = {}) {
  const response = await fetch(url, options);
  const payload = await response.json();
  if (!response.ok || payload.ok === false) throw new Error(payload.error || `HTTP ${response.status}`);
  return payload;
}

function postJson(url, body) {
  return json(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
}

function escapeHtml(value) {
  return String(value ?? "").replace(/[&<>"']/g, (character) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[character]);
}

function selectedCaseIds() {
  return [...workspace.querySelectorAll("[data-consistency-case]:checked")].map((input) => input.dataset.consistencyCase);
}

function config() {
  syncConnectionDefaults();
  const mqtt = readMqttConnection("consistency");
  return {
    uuid: mqtt.uuid,
    timeout: mqtt.timeout || 8,
    bleSessionId: window.sharedBleSessionId || "",
    openTimeoutSeconds: Number(byId("consistencyOpenTimeoutSeconds").value) || 20,
    caseIds: selectedCaseIds(),
    modelId: mqtt.modelId,
    broker: mqtt,
  };
}

function syncConnectionDefaults() {
  hydrateMqttConnectionDefaults("consistency");
}

function renderCases() {
  const container = byId("consistencyCaseList");
  const groups = new Map();
  cases.forEach((item) => { if (!groups.has(item.category)) groups.set(item.category, []); groups.get(item.category).push(item); });
  container.innerHTML = [...groups].map(([category, items]) => `<section class="case-group"><div class="case-group-head"><h3>${escapeHtml(category)}</h3><div><button type="button" data-consistency-select-category="${escapeHtml(category)}">选择本类</button><button type="button" data-consistency-clear-category="${escapeHtml(category)}">清空本类</button></div></div>${items.map((item) => `<label class="case-row"><input type="checkbox" data-consistency-case="${escapeHtml(item.id)}" checked /><span><strong>${escapeHtml(item.title)}</strong><small>BLE 写入 + 双端回查；MQTT 写入 + 双端回查</small></span><span class="case-tags"><em class="workflow-tag">双向</em></span></label>`).join("")}</section>`).join("");
  container.querySelectorAll("[data-consistency-select-category],[data-consistency-clear-category]").forEach((button) => button.addEventListener("click", () => {
    const category = button.dataset.consistencySelectCategory || button.dataset.consistencyClearCategory;
    const checked = Boolean(button.dataset.consistencySelectCategory);
    cases.filter((item) => item.category === category).forEach((item) => { const input = container.querySelector(`[data-consistency-case="${item.id}"]`); if (input) input.checked = checked; });
  }));
}

function renderLog(lines) {
  byId("consistencyLog").innerHTML = lines.length ? lines.map((line) => `<p>${escapeHtml(line)}</p>`).join("") : '<p class="event-log-empty">等待执行测试</p>';
  byId("consistencyLog").scrollTop = byId("consistencyLog").scrollHeight;
}

function showDetail(index) {
  const item = records[index];
  if (!item) return;
  byId("consistencyDetailTitle").textContent = item.title;
  byId("consistencyDetail").textContent = JSON.stringify(item, null, 2);
  workspace.querySelectorAll(".consistency-result-row").forEach((row, rowIndex) => row.classList.toggle("active", rowIndex === index));
}

function renderRecords() {
  const passed = records.filter((item) => item.passed).length;
  byId("consistencySummary").innerHTML = records.length ? `<div><strong>${records.length}</strong><span>已完成</span></div><div><strong>${passed}</strong><span>通过</span></div><div><strong>${records.length - passed}</strong><span>失败</span></div>` : "";
  byId("consistencyResults").innerHTML = records.map((item, index) => `<button type="button" class="result-row consistency-result-row ${item.passed ? "pass" : ""}" data-consistency-result="${index}"><span>${escapeHtml(item.title)}</span><strong>${item.passed ? "通过" : "失败"}</strong></button>`).join("");
  workspace.querySelectorAll("[data-consistency-result]").forEach((button) => button.addEventListener("click", () => showDetail(Number(button.dataset.consistencyResult))));
  if (records.length) showDetail(records.length - 1);
}

async function poll() {
  if (!sessionId) return;
  try {
    const result = await postJson("/api/consistency/poll", { sessionId });
    records = result.records || [];
    renderRecords();
    renderLog(result.lines || []);
    byId("consistencyState").textContent = result.state === "completed" ? "完成" : result.state === "failed" ? "失败" : "运行中";
    byId("consistencyMessage").textContent = result.error || result.lines?.at(-1) || "运行中";
    if (["completed", "failed"].includes(result.state)) { byId("consistencyRun").disabled = false; sessionId = ""; return; }
    setTimeout(poll, 400);
  } catch (error) {
    byId("consistencyState").textContent = "失败";
    byId("consistencyMessage").textContent = error.message;
    byId("consistencyRun").disabled = false;
  }
}

async function load() {
  try {
    cases = (await json("/api/consistency/cases")).cases || [];
    renderCases();
    const catalog = normalizeProfileCatalog(await json("/api/device-profiles"));
    sortPublishedProfiles(catalog.publishedProfiles)
      .filter((item) => ["001", "002"].includes(item.modelId))
      .forEach((item) => {
      const option = document.createElement("option"); option.value = item.modelId; option.textContent = publishedProfileOptionLabel(item); byId("consistencyDeviceProfile").append(option);
    });
  } catch (error) { byId("consistencyMessage").textContent = error.message; }
}

byId("consistencyRun").addEventListener("click", async () => {
  byId("consistencyRun").disabled = true; records = []; renderRecords(); renderLog([]); byId("consistencyState").textContent = "启动中";
  try { sessionId = (await postJson("/api/consistency/start", config())).sessionId; poll(); }
  catch (error) { byId("consistencyState").textContent = "失败"; byId("consistencyMessage").textContent = error.message; byId("consistencyRun").disabled = false; }
});
byId("consistencySelectAll").addEventListener("click", () => workspace.querySelectorAll("[data-consistency-case]").forEach((input) => { input.checked = true; }));
byId("consistencySelectNone").addEventListener("click", () => workspace.querySelectorAll("[data-consistency-case]").forEach((input) => { input.checked = false; }));
byId("consistencyClear").addEventListener("click", () => { records = []; renderRecords(); byId("consistencyDetailTitle").textContent = "暂无结果"; byId("consistencyDetail").textContent = "{}"; });
byId("consistencyClearLog").addEventListener("click", () => renderLog([]));
byId("consistencyTab").addEventListener("click", syncConnectionDefaults);
load();
