const byId = (id) => document.getElementById(id);
let transport = "mqtt";
let rows = [];
let loadVersion = 0;

async function jsonResponse(response) {
  const body = await response.json();
  if (!response.ok || body?.ok === false) throw new Error(body?.error || `HTTP ${response.status}`);
  return body;
}

function openEditor(item) {
  const selectedTransport = transport;
  const tab = byId(selectedTransport === "ble" ? "bleTab" : "mqttTab");
  tab.click();
  if (byId("protocolWorkspace").classList.contains("hidden")) {
    byId("caseManagementStatus").textContent = "请先停止当前测试任务，再切换协议管理用例。";
    return;
  }
  const dialog = byId(selectedTransport === "ble" ? "bleCustomCaseDialog" : "mqttCustomCaseDialog");
  const openButton = byId(selectedTransport === "ble" ? "bleOpenCustomCaseDialog" : "mqttOpenCustomCaseDialog");
  if (openButton.disabled) {
    byId("caseManagementStatus").textContent = "前往管理：请先停止当前任务，再打开对应协议的用例管理。";
    return;
  }
  if (item.kind === "generated") {
    const onDraftsLoaded = (event) => {
      if (event.detail?.transport !== selectedTransport) return;
      window.removeEventListener("platform-generated-case-drafts-loaded", onDraftsLoaded);
      if (event.detail.error) {
        byId("caseManagementStatus").textContent = `前往管理：协议草稿加载失败（${event.detail.error}），已打开对应管理弹窗。`;
        return;
      }
      const panel = dialog.querySelector(`[data-generated-case-draft-panel="${selectedTransport}"]`);
      const card = [...(panel?.querySelectorAll("[data-case-id]") || [])]
        .find((candidate) => candidate.dataset.caseId === item.id);
      if (card) {
        card.scrollIntoView?.({ block: "center" });
        card.querySelector("button, textarea, input, select")?.focus();
        byId("caseManagementStatus").textContent = `已定位到${selectedTransport.toUpperCase()}协议草稿：${item.title}`;
      } else {
        byId("caseManagementStatus").textContent = `前往管理：已打开${selectedTransport.toUpperCase()}用例管理，但当前列表未找到草稿 ${item.id}。`;
      }
    };
    window.addEventListener("platform-generated-case-drafts-loaded", onDraftsLoaded);
  }
  openButton.click();
  if (!item.id) return;
  if (item.kind === "custom") {
    window.dispatchEvent(new CustomEvent("platform-case-management-edit", {
      detail: { transport: selectedTransport, caseId: item.id },
    }));
    byId("caseManagementStatus").textContent = `正在加载${selectedTransport.toUpperCase()}手动用例：${item.title}`;
    return;
  }
  if (item.kind === "generated") {
    byId("caseManagementStatus").textContent = `前往管理：正在加载${selectedTransport.toUpperCase()}协议草稿并定位 ${item.title}。`;
    return;
  }

  const hidden = item.status === "已隐藏";
  const select = byId(`${selectedTransport}${hidden ? "Restore" : "Delete"}CaseSelect`);
  const details = [...dialog.querySelectorAll("details")].find((entry) =>
    entry.querySelector("summary")?.textContent.includes("删除或恢复"));
  if (details) details.open = true;
  if ([...select.options].some((option) => option.value === item.id)) {
    select.value = item.id;
    byId(`${selectedTransport}${hidden ? "Restore" : "Delete"}Case`).focus();
    byId("caseManagementStatus").textContent = `已在${selectedTransport.toUpperCase()}用例管理中选中：${item.title}；请核对后执行${hidden ? "恢复" : "删除"}。`;
  } else {
    byId("caseManagementStatus").textContent = `前往管理：已打开${selectedTransport.toUpperCase()}用例管理，但当前选择列表未找到 ${item.id}。`;
  }
}

function render() {
  const root = byId("caseManagementList");
  const kind = byId("caseManagementKind").value;
  const query = byId("caseManagementSearch").value.trim().toLocaleLowerCase();
  const visible = rows.filter((row) => (kind === "all" || row.kind === kind)
    && (!query || `${row.title} ${row.detail} ${row.id}`.toLocaleLowerCase().includes(query)));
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
    action.textContent = "管理";
    action.setAttribute("aria-label", `管理 ${item.title}`);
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
  }
  load();
}

byId("caseManagementMqtt").addEventListener("click", () => setTransport("mqtt"));
byId("caseManagementBle").addEventListener("click", () => setTransport("ble"));
byId("caseManagementOpenMqtt").addEventListener("click", () => {
  setTransport("mqtt");
  openEditor({ kind: "custom", status: "", title: "MQTT 用例" });
});
byId("caseManagementOpenBle").addEventListener("click", () => {
  setTransport("ble");
  openEditor({ kind: "custom", status: "", title: "BLE 用例" });
});
byId("caseManagementRefresh").addEventListener("click", load);
byId("caseManagementKind").addEventListener("change", render);
byId("caseManagementSearch").addEventListener("input", render);
window.addEventListener("platform-workspace-change", (event) => {
  if (event.detail?.workspace === "case-management") load();
});
