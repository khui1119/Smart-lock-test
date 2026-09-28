import { isCaseHidden } from "./case-ownership.mjs";
const byId = (id) => document.getElementById(id);
let transport = "mqtt";
let rows = [];
let loadVersion = 0;
let activeKind = "all";
let page = 1;
let modelId = "";
let profiles = [];
let overrides = [];
const PAGE_SIZE = 20;

async function jsonResponse(response) {
  const body = await response.json();
  if (!response.ok || body?.ok === false) throw new Error(body?.error || `HTTP ${response.status}`);
  return body;
}

function openEditor(item) {
  const selectedTransport = transport;
  if (item.kind === "builtin") {
    const draft = overrides.find((entry) => entry.transport === transport && entry.modelId === modelId && entry.caseId === item.id);
    const source = item.preset || item.raw || {};
    const request = { ...source };
    const expected = {};
    for (const key of ["expectedCode", "expectedData", "expectedStatus", "expectedDataHex", "customExpectedData"]) {
      if (Object.hasOwn(request, key)) { expected[key] = request[key]; delete request[key]; }
    }
    byId("builtinCaseDialogTitle").textContent = item.title;
    byId("builtinCaseIdentity").textContent = `${transport.toUpperCase()} · 型号 ${modelId} · ${item.id} · ${item.category}`;
    byId("builtinCaseRequest").value = JSON.stringify(draft?.request || request, null, 2);
    byId("builtinCaseExpected").value = JSON.stringify(draft?.expected || expected, null, 2);
    byId("builtinCaseForm").dataset.caseId = item.id;
    byId("builtinCaseForm").dataset.modelId = modelId;
    byId("builtinCaseForm").dataset.transport = transport;
    byId("builtinCaseStatus").textContent = draft ? "已有待审核覆盖草稿；当前内置执行配置未改变。" : "当前显示内置配置；保存后生成待审核覆盖草稿。";
    byId("builtinCaseDialog").showModal();
    return;
  }
  const dialog = byId(selectedTransport === "ble" ? "bleCustomCaseDialog" : "mqttCustomCaseDialog");
  if (item.kind === "generated") {
    const modelField = dialog.querySelector("[data-generated-model-select]");
    if (modelField && modelId !== "__unassigned__") modelField.value = modelId;
    dialog.querySelector("[data-generated-case-draft-panel]").open = true;
    dialog.showModal();
    const onDraftsLoaded = (event) => {
      if (event.detail?.transport !== selectedTransport) return;
      window.removeEventListener("platform-generated-case-drafts-loaded", onDraftsLoaded);
      if (event.detail.error) {
        byId("caseManagementStatus").textContent = `协议草稿加载失败：${event.detail.error}`;
        return;
      }
      const panel = dialog.querySelector(`[data-generated-case-draft-panel="${selectedTransport}"]`);
      const card = [...(panel?.querySelectorAll("[data-case-id]") || [])]
        .find((candidate) => candidate.dataset.caseId === item.id && candidate.dataset.modelId === (modelId === "__unassigned__" ? "" : modelId));
      if (card) {
        card.scrollIntoView?.({ block: "center" });
        card.querySelector("button, textarea, input, select")?.focus();
        byId("caseManagementStatus").textContent = `已定位到${selectedTransport.toUpperCase()}协议草稿：${item.title}；草稿仍须审核且不可执行。`;
      } else {
        byId("caseManagementStatus").textContent = `未找到协议草稿 ${item.id}。`;
      }
    };
    window.addEventListener("platform-generated-case-drafts-loaded", onDraftsLoaded);
    window.dispatchEvent(new CustomEvent("platform-generated-case-drafts-load", { detail: { transport: selectedTransport } }));
  }
  if (item.kind === "custom") {
    window.dispatchEvent(new CustomEvent("platform-case-management-edit", {
      detail: { transport: selectedTransport, caseId: item.id, modelId },
    }));
    byId("caseManagementStatus").textContent = `正在加载${selectedTransport.toUpperCase()}手动用例：${item.title}`;
    return;
  }
  if (item.kind === "generated") {
    byId("caseManagementStatus").textContent = `正在定位${selectedTransport.toUpperCase()}协议草稿：${item.title}。`;
    return;
  }
}

function render() {
  const root = byId("caseManagementList");
  const query = byId("caseManagementSearch").value.trim().toLocaleLowerCase();
  const filtered = rows.filter((row) => (activeKind === "all" || row.kind === activeKind)
    && (!query || `${row.title} ${row.detail} ${row.id}`.toLocaleLowerCase().includes(query)));
  const pageCount = Math.max(1, Math.ceil(filtered.length / PAGE_SIZE));
  page = Math.min(page, pageCount);
  const visible = filtered.slice((page - 1) * PAGE_SIZE, page * PAGE_SIZE);
  root.replaceChildren();
  for (const item of visible) {
    const row = document.createElement("div");
    row.className = "management-row case-management-row";
    row.setAttribute("role", "listitem");
    const info = document.createElement("div");
    info.className = "management-name";
    const title = document.createElement("strong");
    title.textContent = item.title;
    const detail = document.createElement("small");
    detail.textContent = item.detail;
    info.append(title, detail);
    const kindCell = document.createElement("span");
    kindCell.textContent = item.category === "配置设置" ? "配置修改" : item.category || "待分类";
    const status = document.createElement("span");
    status.className = "management-status";
    status.textContent = item.status;
    const action = document.createElement("button");
    action.type = "button";
    action.textContent = item.kind === "generated" ? "查看 / 编辑" : "查看 / 编辑";
    action.setAttribute("aria-label", `查看或编辑 ${item.title}`);
    action.addEventListener("click", () => openEditor(item));
    row.append(info, kindCell, status, action);
    root.append(row);
  }
  if (!visible.length) {
    const empty = document.createElement("p");
    empty.className = "management-empty";
    empty.textContent = rows.length ? "没有符合筛选条件的用例。" : "暂无用例。";
    root.append(empty);
  }
  byId("caseManagementPageSummary").textContent = `共 ${filtered.length} 条`;
  byId("caseManagementPageNumber").textContent = `第 ${page} / ${pageCount} 页`;
  byId("caseManagementPrevious").disabled = page <= 1;
  byId("caseManagementNext").disabled = page >= pageCount;
}

function manualCommand(item, selected) {
  if (item.caseType === "workflow") return "多步骤";
  if (selected === "ble" && typeof item.command === "number") return `0x${item.command.toString(16).padStart(2, "0").toUpperCase()}`;
  return item.cmd || item.command || "单条";
}

async function load() {
  const version = ++loadVersion;
  const selected = transport;
  const status = byId("caseManagementStatus");
  status.textContent = `正在加载 ${selected.toUpperCase()} 用例…`;
  try {
    const profilePayload = await fetch("/api/device-profiles").then(jsonResponse);
    if (version !== loadVersion) return;
    profiles = (profilePayload.profiles || []).filter((profile) => profile.lifecycleStatus === "published");
    for (const name of ["mqtt", "ble"]) {
      const field = byId(name === "mqtt" ? "mqttCustomModelId" : "bleCustomModelId");
      const old = field.value;
      field.replaceChildren(new Option("请选择已发布型号", ""), ...profiles.map((profile) => new Option(`${profile.displayName || profile.modelId} · ${profile.modelId}`, profile.modelId)));
      if ([...field.options].some((option) => option.value === old)) field.value = old;
    }
    const modelSelect = byId("caseManagementModel");
    const previous = modelId;
    modelSelect.replaceChildren(new Option("选择型号", ""), ...profiles.map((profile) => new Option(`${profile.displayName || profile.modelId} · ${profile.modelId}`, profile.modelId)), new Option("待分配（旧用例）", "__unassigned__"));
    modelId = [...modelSelect.options].some((option) => option.value === previous) && previous ? previous : (profiles.find((profile) => selected === "ble" || ["001", "002"].includes(profile.modelId))?.modelId || "__unassigned__");
    modelSelect.value = modelId;
    const [presets, custom, generated, overridePayload] = await Promise.all([
      fetch(selected === "ble" && modelId !== "__unassigned__" ? `/api/ble/presets?modelId=${encodeURIComponent(modelId)}` : selected === "ble" ? "/api/ble/presets" : "/api/presets").then(jsonResponse),
      fetch("/api/custom-cases/load", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ protocol: selected }),
      }).then(jsonResponse),
      fetch("/api/generated-case-drafts").then(jsonResponse),
      fetch("/api/builtin-case-overrides").then(jsonResponse),
    ]);
    if (version !== loadVersion) return;
    overrides = overridePayload.drafts || [];
    const hidden = custom.catalog?.hiddenCaseIds || [];
    const builtin = (modelId === "__unassigned__" ? [] : presets.cases || []).filter((item) =>
      (!Array.isArray(item.supportedModels) || !item.supportedModels.length || item.supportedModels.includes(modelId))
      && (selected === "ble" || ["001", "002"].includes(modelId))).map((item) => ({
      id: item.id, title: item.title || item.id, category: item.category || "未分类", detail: `${item.cmd || item.command || item.id} · 内置`,
      kind: "builtin", preset: presets.presets?.[item.id], raw: item, status: overrides.some((entry) => entry.transport === selected && entry.modelId === modelId && entry.caseId === item.id)
        ? "有待审核覆盖" : isCaseHidden(hidden, modelId, item.id) ? "已隐藏" : "已收录",
    }));
    const manual = (custom.catalog?.cases || []).filter((item) => modelId === "__unassigned__" ? !item.modelId : item.modelId === modelId).map((item) => ({
      id: item.id, title: item.title || item.id, category: item.category || "自定义", detail: `${manualCommand(item, selected)} · 手动`,
      kind: "custom", status: isCaseHidden(hidden, modelId, item.id) ? "已隐藏" : "已收录",
    }));
    const drafts = (generated.drafts || []).filter((item) => item.transport === selected && (modelId === "__unassigned__" ? !item.modelId : item.modelId === modelId)).map((item) => ({
      id: item.caseId, title: item.title || item.caseId, category: item.category || "待分类", detail: `${item.adapterId || "待确认协议"} · ${item.protocolVersion || "未知版本"}`,
      kind: "generated", status: item.review?.status === "confirmed" ? "已审核 · 不可执行" : "待审核 · 不可执行",
    }));
    rows = [...drafts, ...manual, ...builtin];
    status.textContent = `${selected.toUpperCase()} · ${modelId === "__unassigned__" ? "待分配" : `型号 ${modelId}`}：内置 ${builtin.length}、手动 ${manual.length}、协议草稿 ${drafts.length}。`;
    render();
  } catch (error) {
    if (version === loadVersion) status.textContent = `用例目录加载失败：${error.message || error}`;
  }
}

function setTransport(value) {
  transport = value;
  for (const name of ["mqtt", "ble"]) {
    const button = byId(name === "mqtt" ? "caseManagementMqtt" : "caseManagementBle");
    button.classList.toggle("active", value === name);
    button.setAttribute("aria-pressed", String(value === name));
    button.setAttribute("aria-expanded", String(value === name));
    button.nextElementSibling.hidden = value !== name;
  }
  document.querySelectorAll("[data-case-kind][data-case-transport]").forEach((button) => button.classList.toggle("active", button.dataset.caseTransport === value && button.dataset.caseKind === activeKind));
  byId("caseManagementAdd").textContent = `新增 ${value.toUpperCase()} 用例`;
  page = 1;
  load();
}

byId("caseManagementMqtt").addEventListener("click", () => { activeKind = "all"; page = 1; setTransport("mqtt"); });
byId("caseManagementBle").addEventListener("click", () => { activeKind = "all"; page = 1; setTransport("ble"); });
document.querySelectorAll("[data-case-kind][data-case-transport]").forEach((button) => button.addEventListener("click", () => {
  const nextTransport = button.dataset.caseTransport;
  activeKind = button.dataset.caseKind;
  page = 1;
  setTransport(nextTransport);
  document.querySelectorAll("[data-case-kind][data-case-transport]").forEach((candidate) => candidate.classList.toggle("active", candidate === button));
}));
byId("caseManagementAdd").addEventListener("click", () => window.dispatchEvent(new CustomEvent("platform-case-management-create", { detail: { transport, modelId: modelId === "__unassigned__" ? "" : modelId } })));
byId("caseManagementModel").addEventListener("change", (event) => { modelId = event.target.value; page = 1; load(); });
byId("caseManagementRefresh").addEventListener("click", load);
byId("caseManagementSearch").addEventListener("input", () => { page = 1; render(); });
byId("caseManagementPrevious").addEventListener("click", () => { page = Math.max(1, page - 1); render(); });
byId("caseManagementNext").addEventListener("click", () => { page += 1; render(); });
["mqttCustomCaseDialog", "bleCustomCaseDialog"].forEach((id) => byId(id).addEventListener("close", () => {
  if (!byId("caseManagementWorkspace").classList.contains("hidden")) load();
}));
window.addEventListener("platform-case-management-select-transport", (event) => {
  if (["mqtt", "ble"].includes(event.detail?.transport)) setTransport(event.detail.transport);
});
window.addEventListener("platform-workspace-change", (event) => {
  if (event.detail?.workspace === "case-management") load();
});
byId("builtinCaseClose").addEventListener("click", () => byId("builtinCaseDialog").close());
byId("builtinCaseCancel").addEventListener("click", () => byId("builtinCaseDialog").close());
byId("builtinCaseForm").addEventListener("submit", async (event) => {
  event.preventDefault();
  const status = byId("builtinCaseStatus");
  try {
    const request = JSON.parse(byId("builtinCaseRequest").value);
    const expected = JSON.parse(byId("builtinCaseExpected").value);
    if (!request || Array.isArray(request) || typeof request !== "object" || !expected || Array.isArray(expected) || typeof expected !== "object") throw new Error("发送参数和预期结果都必须是 JSON 对象");
    await fetch("/api/builtin-case-overrides/save", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ transport: byId("builtinCaseForm").dataset.transport, modelId: byId("builtinCaseForm").dataset.modelId, caseId: byId("builtinCaseForm").dataset.caseId, request, expected }) }).then(jsonResponse);
    status.textContent = "待审核覆盖草稿已保存；当前执行仍使用原内置项。";
    await load();
  } catch (error) { status.textContent = `保存失败：${error.message || error}`; }
});
