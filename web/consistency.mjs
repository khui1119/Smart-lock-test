import { renderProtocolLog } from "./protocol-flow-format.mjs";
import { consistencyRecord, consistencySummary, renderConsistencyDetail, escapeHtml } from "./consistency-results.mjs";
import { hydrateMqttConnectionDefaults, readMqttConnection } from "./shared-connection-parameters.mjs";
import {
  normalizeProfileCatalog,
  evaluateCaseCapabilities,
} from "./device-profile-domain.mjs";

const byId = (id) => document.getElementById(id);
const workspace = byId("consistencyWorkspace");
let sessionId = "";
let cases = [];
let profiles = [];
let records = [];
let activeRecord = -1;
let renderedDetailKey = "";
let renderedRecordCount = -1;
let runContext = {};
let logLines = [];
let clearedLogCount = 0;

async function json(url, options = {}) {
  const response = await fetch(url, options);
  const payload = await response.json();
  if (!response.ok || payload.ok === false) throw new Error(payload.error || `HTTP ${response.status}`);
  return payload;
}

function postJson(url, body) {
  return json(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
}

function selectedCaseIds() {
  return [...workspace.querySelectorAll("[data-consistency-case]:checked")].map((input) => input.dataset.consistencyCase);
}

function config() {
  syncConnectionDefaults();
  const mqtt = readMqttConnection("consistency");
  if (!window.sharedBleConnectionState?.connected || !window.sharedBleSessionId) throw new Error("请先连接并认证 BLE 设备");
  return {
    timeout: mqtt.timeout || 8,
    bleSessionId: window.sharedBleSessionId || "",
    caseIds: selectedCaseIds(),
    broker: mqtt,
  };
}

function syncConnectionDefaults() {
  hydrateMqttConnectionDefaults("consistency");
}

function renderCases() {
  const container = byId("consistencyCaseList");
  const groups = new Map();
  const model = String(window.sharedBleConnectionState?.profile?.modelId || "").replace(/^L(?=00[12]$)/, "");
  const profile = profiles.find(item => item.modelId === model);
  if (window.sharedBleConnectionState?.connected && (!profile || !["001", "002"].includes(model))) {
    container.innerHTML = '<p class="performance-hint">请连接支持 MQTT 的 BLE 设备后选择测试项。</p>';
    renderRecords();
    return;
  }
  cases.filter(item => !evaluateCaseCapabilities(item, profile).resultStatuses.includes("not-supported")).forEach((item) => { if (!groups.has(item.category)) groups.set(item.category, []); groups.get(item.category).push(item); });
  container.innerHTML = [...groups].map(([category, items]) => `<section class="case-group"><div class="case-group-head"><h3>${escapeHtml(category)}</h3><div><button type="button" data-consistency-select-category="${escapeHtml(category)}">选择本类</button><button type="button" data-consistency-clear-category="${escapeHtml(category)}">清空本类</button></div></div>${items.map((item) => `<label class="case-row"><input type="checkbox" data-consistency-case="${escapeHtml(item.id)}"${item.defaultSelected ? " checked" : ""} /><span><strong>${escapeHtml(item.title)}</strong><small>${escapeHtml(item.description || "BLE 与 MQTT 写入、跨协议回查")}</small></span><span class="case-tags"><em class="workflow-tag">双向</em></span></label>`).join("")}</section>`).join("");
  container.querySelectorAll("[data-consistency-select-category],[data-consistency-clear-category]").forEach((button) => button.addEventListener("click", () => {
    const category = button.dataset.consistencySelectCategory || button.dataset.consistencyClearCategory;
    const checked = Boolean(button.dataset.consistencySelectCategory);
    cases.filter((item) => item.category === category).forEach((item) => { const input = container.querySelector(`[data-consistency-case="${item.id}"]`); if (input) input.checked = checked; });
    renderRecords();
  }));
  renderRecords();
}

function renderLog(lines) {
  renderProtocolLog(byId("consistencyLog"), lines.map(entry => typeof entry === "string" ? { message: entry, kind: "info" } : entry));
}

function showDetail(index, selected = false) {
  const item = records[index];
  if (!item) return;
  byId("consistencyDetailTitle").textContent = item.title;
  if (selected) activeRecord = index;
  const key = `${index}:${item.id}`;
  if (renderedDetailKey !== key) {
    byId("consistencyDetail").innerHTML = renderConsistencyDetail(item, runContext);
    renderedDetailKey = key;
  }
  workspace.querySelectorAll(".consistency-result-row").forEach((row, rowIndex) => { row.classList.toggle("active", Number(row.dataset.consistencyResult) === index); row.setAttribute("aria-pressed", String(Number(row.dataset.consistencyResult) === index)); });
}

function setBusy(busy) {
  ["consistencyRun", "consistencyClear", "consistencySelectAll", "consistencySelectNone", "consistencyModelManager"].forEach(id => { byId(id).disabled = busy; });
  workspace.querySelectorAll("[data-consistency-case], [data-consistency-select-category], [data-consistency-clear-category]").forEach(input => { input.disabled = busy; });
}

function renderRecords() {
  const summary = consistencySummary(records);
  byId("consistencySummary").innerHTML = [["总数", runContext.total ?? selectedCaseIds().length], ["已完成", summary.completed], ["通过", summary.passed], ["失败", summary.failed], ["已跳过 / 不支持", summary.skipped + summary.notSupported + summary.blocked]].map(([label, value]) => `<span><strong>${value}</strong>${label}</span>`).join("");
  byId("consistencyExport").disabled = !records.length;
  if (renderedRecordCount === records.length) return;
  renderedRecordCount = records.length;
  const list = byId("consistencyResults");
  const previousScroll = list.scrollTop;
  const previousHeight = list.scrollHeight;
  list.innerHTML = records.length ? records.map((item, index) => {
    const record = consistencyRecord(item);
    return `<button type="button" class="result-row consistency-result-row ${item.passed ? "pass" : record.status !== "失败" ? "skip" : ""}" data-consistency-result="${index}" aria-pressed="${activeRecord === index}"><span>${escapeHtml(item.title)}</span><strong>${escapeHtml(record.status === "成功" ? "通过" : record.status)}</strong></button>`;
  }).reverse().join("") : '<p class="performance-hint">选择左侧测试项后执行，结果将在这里显示。</p>';
  workspace.querySelectorAll("[data-consistency-result]").forEach(button => button.addEventListener("click", () => showDetail(Number(button.dataset.consistencyResult), true)));
  if (activeRecord >= 0) list.scrollTop = previousScroll + list.scrollHeight - previousHeight;
  if (records.length) showDetail(activeRecord >= 0 && activeRecord < records.length ? activeRecord : records.length - 1);
  else { byId("consistencyDetailTitle").textContent = "暂无结果"; byId("consistencyDetail").innerHTML = '<p class="performance-hint">选择结果查看每一步发送、回复和校验结论。</p>'; }
}

async function exportReport() {
  if (!records.length) return;
  const preview = window.open("", "_blank");
  if (preview) preview.document.body.textContent = "正在生成测试报告…";
  byId("consistencyExport").disabled = true;
  try {
    const snapshot = records.map(record => consistencyRecord(record, runContext));
    const result = await postJson("/api/report", { protocol: "consistency", suite: "BLE/MQTT 一致性", records: snapshot });
    if (preview && result.viewUrl) preview.location.replace(result.viewUrl);
    byId("consistencyMessage").textContent = "报告已导出（HTML / Markdown / JSON）";
    byId("consistencyReportLinks").innerHTML = [["HTML", result.html], ["Markdown", result.markdown], ["JSON", result.json]].map(([label,path]) => {
      const name = String(path || "").split(/[\\/]/).at(-1);
      return `<a href="${String(path).startsWith("/reports/") ? path : `/reports/${encodeURIComponent(name)}`}" target="_blank" rel="noopener" ${label === "HTML" ? "" : "download"}>${label} 报告</a>`;
    }).join(" · ");
  } catch (error) { if (preview) preview.close(); byId("consistencyMessage").textContent = `导出失败：${error.message}`; }
  finally { byId("consistencyExport").disabled = !records.length; }
}

async function poll() {
  if (!sessionId) return;
  try {
    const result = await postJson("/api/consistency/poll", { sessionId });
    records = result.records || [];
    renderRecords();
    logLines = result.events || result.lines || [];
    renderLog(logLines.slice(clearedLogCount));
    byId("consistencyState").textContent = result.state === "completed" ? "完成" : result.state === "failed" ? "失败" : "运行中";
    byId("consistencyMessage").textContent = result.error || result.lines?.at(-1) || "运行中";
    if (["completed", "failed"].includes(result.state)) { setBusy(false); sessionId = ""; return; }
    setTimeout(poll, 400);
  } catch (error) {
    byId("consistencyState").textContent = "失败";
    byId("consistencyMessage").textContent = error.message;
    byId("consistencyMessage").textContent += "；点击重试获取当前进度";
    byId("consistencyRetryPoll").hidden = false;
  }
}

async function load() {
  try {
    cases = (await json("/api/consistency/cases")).cases || [];
    renderCases();
    const catalog = normalizeProfileCatalog(await json("/api/device-profiles"));
    profiles = catalog.publishedProfiles;
    syncConnectionDefaults(); renderCases();
  } catch (error) { byId("consistencyMessage").textContent = error.message; }
}

byId("consistencyRun").addEventListener("click", async () => {
  setBusy(true); records = []; activeRecord = -1; renderedDetailKey = ""; renderedRecordCount = -1; clearedLogCount = 0; renderRecords(); renderLog([]); byId("consistencyState").textContent = "启动中";
  byId("consistencyReportLinks").replaceChildren();
  try { const request = config(); runContext = { total: request.caseIds.length, time: new Date().toLocaleString() }; renderRecords(); const result = await postJson("/api/consistency/start", request); runContext = { ...runContext, uuid: result.uuid, modelId: result.modelId, total: result.total }; sessionId = result.sessionId; poll(); }
  catch (error) { byId("consistencyState").textContent = "失败"; byId("consistencyMessage").textContent = error.message; setBusy(false); }
});
byId("consistencySelectAll").addEventListener("click", () => { workspace.querySelectorAll("[data-consistency-case]").forEach((input) => { input.checked = true; }); renderRecords(); });
byId("consistencySelectNone").addEventListener("click", () => { workspace.querySelectorAll("[data-consistency-case]").forEach((input) => { input.checked = false; }); renderRecords(); });
byId("consistencyClear").addEventListener("click", () => { runContext = {}; records = []; activeRecord = -1; renderedDetailKey = ""; renderedRecordCount = -1; renderRecords(); byId("consistencyReportLinks").replaceChildren(); });
byId("consistencyClearLog").addEventListener("click", () => { clearedLogCount = logLines.length; renderLog([]); });
byId("consistencyExport").addEventListener("click", exportReport);
byId("consistencyRetryPoll").addEventListener("click", () => { byId("consistencyRetryPoll").hidden = true; poll(); });
byId("consistencyCaseList").addEventListener("change", renderRecords);
window.addEventListener("shared-ble-connection-change", () => {
  if (!sessionId) renderCases();
});
byId("consistencyTab").addEventListener("click", syncConnectionDefaults);
byId("consistencyModelManager").addEventListener("click", () => {
  document.body.append(byId("deviceProfileDialog"));
  byId("openDeviceProfileDialog").click();
});
renderRecords();
load();
