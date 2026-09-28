const byId = (id) => document.getElementById(id);
let transport = "mqtt";
let rows = [];
let loadVersion = 0;
let activeKind = "all";
let page = 1;
const PAGE_SIZE = 20;

async function jsonResponse(response) {
  const body = await response.json();
  if (!response.ok || body?.ok === false) throw new Error(body?.error || `HTTP ${response.status}`);
  return body;
}

function openEditor(item) {
  const selectedTransport = transport;
  if (item.kind === "builtin") {
    byId("caseManagementStatus").textContent = `内置用例（只读）：${item.title}；${item.detail}；状态：${item.status}。当前支持查看、隐藏或恢复，不支持直接修改。`;
    return;
  }
  const dialog = byId(selectedTransport === "ble" ? "bleCustomCaseDialog" : "mqttCustomCaseDialog");
  if (item.kind === "generated") {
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
        .find((candidate) => candidate.dataset.caseId === item.id);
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
      detail: { transport: selectedTransport, caseId: item.id },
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
    kindCell.textContent = { builtin: "内置", custom: "手动", generated: "协议生成" }[item.kind];
    const status = document.createElement("span");
    status.className = "management-status";
    status.textContent = item.status;
    const action = document.createElement("button");
    action.type = "button";
    action.textContent = item.kind === "builtin" ? "查看" : "管理";
    action.setAttribute("aria-label", `${item.kind === "builtin" ? "查看" : "管理"} ${item.title}`);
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
    const [presets, custom, generated] = await Promise.all([
      fetch(selected === "ble" ? "/api/ble/presets" : "/api/presets").then(jsonResponse),
      fetch("/api/custom-cases/load", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ protocol: selected }),
      }).then(jsonResponse),
      fetch("/api/generated-case-drafts").then(jsonResponse),
    ]);
    if (version !== loadVersion) return;
    const hidden = new Set(custom.catalog?.hiddenCaseIds || []);
    const builtin = (presets.cases || []).map((item) => ({
      id: item.id, title: item.title || item.id, detail: `${item.category || "未分类"} · ${item.cmd || item.command || item.id}`,
      kind: "builtin", status: hidden.has(item.id) ? "已隐藏" : "已收录",
    }));
    const manual = (custom.catalog?.cases || []).map((item) => ({
      id: item.id, title: item.title || item.id, detail: `${item.category || "自定义"} · ${manualCommand(item, selected)}`,
      kind: "custom", status: hidden.has(item.id) ? "已隐藏" : "已收录",
    }));
    const drafts = (generated.drafts || []).filter((item) => item.transport === selected).map((item) => ({
      id: item.caseId, title: item.title || item.caseId, detail: `${item.adapterId || "待确认协议"} · ${item.protocolVersion || "未知版本"}`,
      kind: "generated", status: item.review?.status === "confirmed" ? "已审核 · 不可执行" : "待审核 · 不可执行",
    }));
    rows = [...drafts, ...manual, ...builtin];
    status.textContent = `${selected.toUpperCase()}：内置 ${builtin.length}、手动 ${manual.length}、协议草稿 ${drafts.length}。`;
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
byId("caseManagementAdd").addEventListener("click", () => window.dispatchEvent(new CustomEvent("platform-case-management-create", { detail: { transport } })));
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
