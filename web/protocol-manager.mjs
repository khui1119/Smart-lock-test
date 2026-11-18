import { managementQuery, debounceQuery } from "./management-query.mjs";
import { removeModelProtocol } from './protocol-removal.mjs';
import { createClientId } from "./client-id.mjs";
import { renderPublishedProtocol } from "./protocol-detail-view.mjs";
import { catalogFetch } from "./catalog-fetch.mjs";
import { renderProtocolReviewForms, describeReviewIssue, focusReviewField } from "./protocol-review-editor.mjs";
import { recycleButton } from "./catalog-recycle.mjs";
import { modelProtocolRows, isPublishedProfile, protocolTargetForProfile, effectiveProtocolTypes } from "./model-protocol-domain.mjs";
import { buildManualProtocolDraft, manualProtocolComplete, manualFeatureTopicInput } from "./manual-protocol-draft.mjs";
import { addManualFeature as appendManualFeature, renderManualTransportForm as updateManualTransportForm } from "./manual-protocol-form.mjs";
const byId = (id) => document.getElementById(id);
const FIELD_KEYS = ["adapterId", "transport", "displayName", "version", "requestSchema", "responseSchema"];
const FIELD_LABELS = {
  adapterId: "适配器 ID", transport: "传输类型", displayName: "显示名称", version: "协议版本",
  requestSchema: "发送报文字段规则", responseSchema: "回复报文字段规则",
};
const state = { revision: 0, catalog: { drafts: [], published: [], bindings: [], protocolTypes: [] }, builtins: [], models: [], profiles: [], selectedDraftId: "", issues: [], confirmationId: "", hasValidation: false, loaded: false, busy: false, filterTransport: "all", filterName: "all" };
const readOnly = globalThis.SMARTLOCK_CLOUD?.role === "user";
let selectedModelId = "";
let selectedTransport = "";
let sharedMode = false;
let catalogRequestId = 0;
let protocolPage = 1;
let protocolPageSize = 20;
let listRequestId = 0;
let detailRequestId = 0;
let importIntoDraftId = "";
let onlineSession = "";
let onlineGeneration = 0;

function setStatus(target, message, kind = "") {
  target.textContent = message;
  target.dataset.state = kind;
  target.classList.toggle("ok", kind === "ok");
  target.classList.toggle("bad", kind === "error");
  target.classList.toggle("warn", kind === "warn");
}

function apiError(payload, response) {
  const error = new Error(payload?.error || `请求失败（HTTP ${response.status}）`);
  error.status = response.status;
  return error;
}

async function request(path, body) {
  const response = body === undefined ? await catalogFetch(path) : await fetch(path, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  });
  const payload = await response.json().catch(() => ({}));
  if (!response.ok || payload.ok === false) throw apiError(payload, response);
  return payload;
}

function acceptCatalog(payload) {
  state.revision = payload.revision;
  state.catalog = {
    drafts: payload.drafts ?? payload.catalog?.drafts ?? [],
    published: payload.published ?? payload.catalog?.published ?? [],
    bindings: payload.bindings ?? payload.catalog?.bindings ?? [],
    recycleBin: payload.catalog?.recycleBin ?? [],
    protocolTypes: payload.protocolTypes ?? payload.catalog?.protocolTypes ?? [],
    modelIds: state.profiles.map((item) => item.modelId),
  };
  state.builtins = payload.builtins ?? payload.catalog?.builtins ?? state.builtins;
  state.loaded = true;
  renderTree();
  renderTypeOptions();
  renderModelOptions();
  renderLists();
}

function renderModelOptions() {
  const source = byId("protocolSourceModel");
  const sourceValue = source.value || selectedModelId;
  source.replaceChildren(new Option("请选择已发布型号", ""));
  const sourceTransport = byId("protocolSourceTransport").value || selectedTransport;
  const compatible = state.models.filter((item) => !sourceTransport || effectiveProtocolTypes(item, state.catalog).includes(sourceTransport));
  for (const item of compatible) source.add(new Option(`${item.modelId} · ${item.displayName || item.modelId}`, item.modelId));
  if (compatible.some((item) => item.modelId === sourceValue)) source.value = sourceValue;
  const target = byId("protocolTargetModel");
  const targetValue = target.value;
  target.replaceChildren(new Option("请选择已发布型号", ""));
  for (const item of state.models) target.add(new Option(`${item.modelId} · ${item.displayName || item.modelId}`, item.modelId));
  if (state.models.some((item) => item.modelId === targetValue)) target.value = targetValue;
}

function protocolTypes() {
  const types = state.catalog.protocolTypes.length ? state.catalog.protocolTypes : [{ id: "mqtt", displayName: "MQTT" }, { id: "ble", displayName: "BLE" }];
  return types;
}

function renderTypeOptions() {
  for (const id of ["protocolSourceTransport", "protocolTransport"]) {
    const select = byId(id);
    const selected = select.value;
    select.replaceChildren(new Option("请选择协议类型", ""));
    const types = [...protocolTypes()];
    if (id === "protocolTransport") {
      const known = new Set(types.map((type) => type.id));
      for (const draft of state.catalog.drafts) {
        const legacy = String(draft.fields?.transport || "").trim().toLowerCase();
        if (legacy && !known.has(legacy)) {
          types.push({ id: legacy, displayName: `${legacy}（旧草稿值）` });
          known.add(legacy);
        }
      }
    }
    for (const type of types) select.add(new Option(type.displayName, type.id));
    if (types.some((type) => type.id === selected)) select.value = selected;
  }
}

function entryTransport(kind, item) {
  return String(kind === "draft" ? item.fields?.transport : item.transport || item.fields?.transport || "").toLowerCase();
}

function entryName(kind, item) {
  const title = kind === "draft" ? item.fields?.displayName : kind === "published" ? item.metadata?.displayName : item.displayName;
  const transport = entryTransport(kind, item);
  let name = String(title || item.adapterId || item.protocolId || "未命名协议").trim();
  const typedSuffix = `${transport} 协议`;
  if (transport && name.toLowerCase().endsWith(typedSuffix)) name = name.slice(0, -typedSuffix.length).trim();
  return name.replace(/\s*协议\s*$/, "").trim();
}

function renderTree() {
  const selectedProfile = selectedModelProfile();
  const entries = modelProtocolRows(state.catalog, state.builtins, selectedProfile, sharedMode);
  const typeSelect = byId("protocolTypeFilter");
  const types = [...protocolTypes()];
  if (selectedTransport === "__unassigned__") types.push({ id: "__unassigned__", displayName: "待分配" });
  const known = new Set(types.map((item) => item.id));
  entries.forEach(({ kind, item }) => {
    const id = entryTransport(kind, item);
    if (id && !known.has(id)) { known.add(id); types.push({ id, displayName: id.toUpperCase() }); }
  });
  typeSelect.replaceChildren(new Option("全部类型", "all"));
  types.forEach((type) => typeSelect.add(new Option(type.displayName || type.id.toUpperCase(), type.id)));
  if (![...typeSelect.options].some((option) => option.value === state.filterTransport)) state.filterTransport = "all";
  typeSelect.value = state.filterTransport;
  byId("protocolCatalogTitle").textContent = sharedMode ? "未关联型号的协议" : "当前型号的协议";
  const names = [...new Set(entries.filter(({ kind, item }) => state.filterTransport === "all" || entryTransport(kind, item) === state.filterTransport)
    .map(({ kind, item }) => entryName(kind, item)))].sort((a, b) => a.localeCompare(b, "zh-CN"));
  const nameLabel = byId("protocolNameFilterLabel");
  const nameSelect = byId("protocolNameFilter");
  nameLabel.hidden = names.length < 2;
  nameSelect.replaceChildren(new Option("全部名称", "all"));
  names.forEach((name) => nameSelect.add(new Option(name, name)));
  if (!names.includes(state.filterName)) state.filterName = "all";
  nameSelect.value = state.filterName;
  if (byId("protocolDetailDialog").open) byId("protocolDetailDialog").close();
  return entries;
}

async function showProtocolDetail(kind, item) {
  const requestId = ++detailRequestId;
  try {
    if (kind !== 'builtin') {
      const payload = await managementQuery('protocol', { kind, draftId: item.draftId, adapterId: item.adapterId, transport: item.transport, version: item.version });
      if (requestId !== detailRequestId) return;
      item = payload.item;
    }
  } catch (error) { setStatus(byId('protocolCatalogMessage'), error.message, 'error'); return; }
  const title = byId("protocolDetailTitle");
  const metadata = byId("protocolDetailMetadata");
  const body = byId("protocolDetailBody");
  const raw = byId("protocolDetailRaw");
  const advanced = byId("protocolDetailAdvanced");
  body.replaceChildren();
  advanced.open = false;
  if (kind === "builtin") {
    title.textContent = item.displayName || "内置协议";
    metadata.textContent = `${String(item.transport || "未知").toUpperCase()} · 内置协议`;
    const explanation = document.createElement("p");
    explanation.textContent = "这是平台现有内置兼容实现。需要修改或进行版本化管理时，可导入协议文档或手动新增协议。";
    body.append(explanation);
    raw.textContent = JSON.stringify({ protocolId: item.protocolId, transport: item.transport }, null, 2);
  } else {
    const published = kind === "published";
    const fields = item.fields || {};
    title.textContent = published ? item.metadata?.displayName || "已发布协议" : fields.displayName || "协议草稿";
    const transport = published ? item.transport : fields.transport;
    metadata.textContent = `${String(transport || "未知").toUpperCase()} · ${published ? "已发布" : "草稿"}`;
    if (published) {
      renderPublishedProtocol(body, item);
      raw.textContent = JSON.stringify({ adapterId: item.adapterId, protocolId: item.protocolId, version: item.version, transport: item.transport, metadata: item.metadata, sourceReference: item.sourceReference, fieldEvidence: item.fieldEvidence }, null, 2);
    } else {
      const source = document.createElement("p"); source.textContent = `来源：${item.sourceReference || "未填写"}`; body.append(source);
      raw.textContent = JSON.stringify(item, null, 2);
    }
  }
  byId("protocolDetailDialog").showModal();
}

function selectedModelProfile() {
  return state.profiles.find((item) => item.modelId === selectedModelId && isPublishedProfile(item))
    || state.profiles.find((item) => item.modelId === selectedModelId);
}

async function loadCatalog() {
  if (state.busy) return;
  const requestId = ++catalogRequestId;
  state.loaded = false;
  byId("protocolImportButton").disabled = true;
  byId("protocolCreateDraft").disabled = true;
  setStatus(byId("protocolCatalogMessage"), "正在读取协议目录…");
  try {
    const catalogPayload = await managementQuery('navigation');
    const modelPayload = catalogPayload;
    if (requestId !== catalogRequestId) return;
    state.profiles = modelPayload.profiles || [];
    state.models = state.profiles.filter(isPublishedProfile);
    acceptCatalog(catalogPayload);
    state.catalog.modelIds = state.profiles.map((item) => item.modelId);
    renderTree();
    renderLists();
  } catch (error) {
    if (requestId !== catalogRequestId) return;
    setStatus(byId("protocolCatalogMessage"), error.status === 404
      ? "协议管理接口不存在（HTTP 404）。请用当前仓库版本重启本地服务。"
      : error.message, "error");
  }
}

async function renderLists() {
  const requestId = ++listRequestId;
  const list = byId("protocolCatalogList");
  list.replaceChildren();
  const selectedProfile = selectedModelProfile();
  renderTree();
  const query = byId("protocolCatalogSearch")?.value.trim() || "";
  setStatus(byId('protocolCatalogMessage'), '正在读取协议列表…');
  let result;
  try {
    result = await managementQuery('protocols', { modelId: selectedModelId, shared: sharedMode,
      transport: state.filterTransport, name: state.filterName, q: query, page: protocolPage, pageSize: protocolPageSize });
    if (requestId !== listRequestId) return;
  } catch (error) {
    if (requestId === listRequestId) { list.replaceChildren(); setStatus(byId('protocolCatalogMessage'), error.message, 'error'); }
    return;
  }
  const pageCount = result.pages;
  protocolPage = result.page;
  const entries = result.items;
  if (!entries.length) {
    const empty = document.createElement("li");
    empty.className = "management-empty";
      empty.textContent = sharedMode ? "暂无未关联型号的协议。" : "暂无关联协议；可导入文档或手动新增草稿。";
    list.append(empty);
  }
  for (const { kind, item } of entries) {
    const row = document.createElement("li");
    row.className = `management-row protocol-row ${kind}`;
    row.setAttribute("role", "listitem");
    const identity = document.createElement("div");
    identity.className = "management-name";
    const title = document.createElement("strong");
    const detail = document.createElement("small");
    const transport = document.createElement("span");
    const status = document.createElement("span");
    status.className = "management-status";
    const actions = document.createElement("div");
    actions.className = "management-actions";
    const button = document.createElement("button");
    button.type = "button";
    if (kind === "builtin") {
      title.textContent = item.displayName || "内置协议";
      detail.textContent = "系统内置兼容实现";
      transport.textContent = String(item.transport || "未知").toUpperCase();
      status.textContent = "内置协议";
    } else if (kind === "draft") {
      const fields = item.fields || {};
      title.textContent = fields.displayName || "未命名协议";
      detail.textContent = item.sourceReference || "手动创建";
      transport.textContent = fields.transport || "传输未定";
      status.textContent = "待审核";
      button.textContent = readOnly ? "查看草稿" : "编辑草稿";
      button.setAttribute("aria-label", `${button.textContent} ${fields.displayName || "未命名协议"}`);
      button.addEventListener("click", () => {
        if (readOnly) { showProtocolDetail(kind, item); return; }
        openDraft(item.draftId);
      });
    } else {
      title.textContent = item.metadata?.displayName || "已发布协议";
      detail.textContent = item.sourceReference || "已发布协议";
      transport.textContent = String(item.transport || "未知").toUpperCase();
      status.textContent = "已发布";
      button.textContent = "查看详情";
      button.addEventListener("click", () => showProtocolDetail(kind, item));
    }
    identity.append(title, detail);
    if (kind !== "builtin") actions.append(button);
    if (kind === "draft") actions.append(recycleButton({ kind: "draft", itemId: item.draftId,
      label: item.fields?.displayName || "未命名协议草稿" },
      message => setStatus(byId("protocolCatalogMessage"), message, "error")));
    if (kind !== 'draft' && !readOnly) {
      const remove = document.createElement('button');
      remove.type = 'button'; remove.className = 'danger'; remove.textContent = '删除协议';
      remove.addEventListener('click', () => deleteProtocol(remove, item, kind));
      actions.append(remove);
    }
    row.append(identity, transport, status, actions);
    list.append(row);
  }
  byId("protocolCatalogPageSummary").textContent = `共 ${result.total} 条`;
  byId("protocolCatalogPageNumber").textContent = `第 ${protocolPage} / ${pageCount} 页`;
  byId("protocolCatalogPrevious").disabled = protocolPage <= 1;
  byId("protocolCatalogNext").disabled = protocolPage >= pageCount;
  byId("protocolCatalogPagination").hidden = false;
  byId("protocolCatalogMessage").textContent = readOnly
    ? "当前账号仅可查看协议目录；草稿编辑、导入和发布需要管理员权限。"
    : !sharedMode && selectedProfile && !isPublishedProfile(selectedProfile)
      ? `当前型号 ${selectedProfile.modelId} 尚未发布；请先发布型号，再创建或导入协议。`
    : "";
  const canCreate = Boolean(selectedProfile && isPublishedProfile(selectedProfile));
  byId('protocolClearModel').disabled = readOnly || !canCreate || !selectedTransport;
  byId('protocolDeleteCurrent').disabled = readOnly || !canCreate || !currentProtocol();
  for (const id of ["protocolImportButton", "protocolCreateDraft", "protocolSourceFile"]) byId(id).disabled = readOnly || !state.loaded || !canCreate;
  const createReason = !selectedProfile ? "请先选择已发布型号。" : !isPublishedProfile(selectedProfile) ? "当前型号尚未发布，请先发布型号后再创建或导入协议。" : "";
  for (const id of ["protocolImportButton", "protocolCreateDraft"]) byId(id).title = createReason;
  if (globalThis.SMARTLOCK_CLOUD) {
    byId("protocolImportButton").disabled = true;
    byId("protocolSourceFile").disabled = true;
  }
}

function currentProtocol() {
  const binding = state.catalog.bindings.find(row => row.modelId === selectedModelId && row.reference.transport === selectedTransport);
  if (binding) return { kind: 'published', item: binding.reference };
  return modelProtocolRows(state.catalog, state.builtins, selectedModelProfile(), sharedMode)
    .find(row => row.kind === 'builtin' && row.item.transport === selectedTransport);
}

async function deleteProtocol(button, item, kind, clear = false) {
  if (readOnly || button.disabled) return;
  button.disabled = true;
  try {
    const done = await removeModelProtocol({ modelId: sharedMode ? '' : selectedModelId,
      transport: item.transport || selectedTransport, clear,
      reference: clear ? undefined : { adapterId: item.adapterId || item.protocolId,
        transport: item.transport, version: item.version || 'legacy', kind } });
    if (done) setStatus(byId('modelProtocolFeatureSummary'), '协议已删除，型号保留，可重新导入协议。', 'ok');
  } catch (error) {
    setStatus(byId(sharedMode ? 'protocolCatalogMessage' : 'modelProtocolFeatureSummary'), error.message, 'error');
  } finally {
    button.disabled = readOnly;
  }
}

byId('protocolDeleteCurrent').addEventListener('click', () => {
  const current = currentProtocol();
  if (current) void deleteProtocol(byId('protocolDeleteCurrent'), current.item, current.kind);
});
byId('protocolClearModel').addEventListener('click', () => {
  void deleteProtocol(byId('protocolClearModel'), { transport: selectedTransport }, '', true);
});

function setProtocolFilter(transport, name) {
  state.filterTransport = transport;
  state.filterName = name;
  protocolPage = 1;
  renderLists();
}

window.addEventListener("model-protocol-selection-change", (event) => {
  selectedModelId = event.detail?.modelId || "";
  selectedTransport = event.detail?.transport || "";
  sharedMode = Boolean(event.detail?.sharedMode);
  state.filterTransport = selectedTransport || "all";
  state.filterName = "all";
  protocolPage = 1;
  if (selectedTransport && [...byId("protocolSourceTransport").options].some((option) => option.value === selectedTransport)) {
    byId("protocolSourceTransport").value = selectedTransport;
  }
  renderModelOptions();
  renderTypeOptions();
  renderTree();
  renderLists();
});
window.addEventListener("protocol-open-published", (event) => {
  const reference = event.detail || {};
  const item = state.catalog.published.find((candidate) => candidate.adapterId === reference.adapterId
    && candidate.transport === reference.transport && candidate.version === reference.version);
  if (item) showProtocolDetail("published", item);
});
window.addEventListener("protocol-open-draft", (event) => {
  const draft = state.catalog.drafts.find((candidate) => candidate.draftId === event.detail?.draftId);
  if (!draft) return;
  if (draft.fields?.featureEditBase || String(draft.sourceReference || "").startsWith("feature-edit:")) return;
  if (readOnly) { showProtocolDetail("draft", draft); return; }
  openDraft(draft.draftId);
});
window.addEventListener("model-protocol-refresh", () => void loadCatalog());
window.addEventListener("profile-catalog-changed", () => void loadCatalog());
window.addEventListener("protocol-binding-changed", () => void loadCatalog());

byId("protocolTypeFilter").addEventListener("change", (event) => setProtocolFilter(event.target.value, "all"));
byId("protocolNameFilter").addEventListener("change", (event) => setProtocolFilter(state.filterTransport, event.target.value));
byId("protocolCatalogSearch").addEventListener("input", debounceQuery(() => { protocolPage = 1; renderLists(); }));
byId("protocolCatalogPageSize").addEventListener("change", (event) => { protocolPageSize = Number(event.target.value) || 20; protocolPage = 1; renderLists(); });
byId("protocolCatalogPrevious").addEventListener("click", () => { protocolPage -= 1; renderLists(); });
byId("protocolCatalogNext").addEventListener("click", () => { protocolPage += 1; renderLists(); });

function makeEvidenceRows() {
  const root = byId("protocolEvidenceFields");
  root.replaceChildren();
  for (const key of FIELD_KEYS) {
    const row = document.createElement("fieldset");
    row.hidden = key === "version";
    const legend = document.createElement("legend"); legend.textContent = FIELD_LABELS[key];
    const statusLabel = document.createElement("label"); statusLabel.textContent = "证据状态";
    const select = document.createElement("select"); select.dataset.evidenceStatus = key;
    for (const [value, text] of [["unknown", "待确认"], ["confirmed", "已确认"], ["conflict", "存在冲突"]]) {
      const option = document.createElement("option"); option.value = value; option.textContent = text; select.append(option);
    }
    statusLabel.append(select);
    const sourceLabel = document.createElement("label"); sourceLabel.textContent = "字段来源（页码、章节或其他可核对位置）";
    const source = document.createElement("input"); source.type = "text"; source.maxLength = 240; source.autocomplete = "off"; source.dataset.evidenceSource = key;
    sourceLabel.append(source);
    const conflictLabel = document.createElement("label"); conflictLabel.textContent = "冲突内容（若有，列出不同原文和位置）";
    const conflict = document.createElement("textarea"); conflict.rows = 2; conflict.dataset.evidenceConflict = key;
    conflictLabel.append(conflict);
    row.append(legend, statusLabel, sourceLabel, conflictLabel);
    root.append(row);
  }
}

function renderMqttDetails(details) {
  const preview = byId("protocolMqttDetailsPreview");
  preview.hidden = byId("protocolTransport").value.trim().toLowerCase() !== "mqtt";
  if (preview.hidden) return;
  const topics = details?.topics || {};
  const topicRoot = byId("protocolMqttTopics");
  topicRoot.replaceChildren();
  let topicFeature = "";
  if (details?.topicMode === "per_operation") {
    const label = document.createElement("label"); label.textContent = "协议功能";
    const select = document.createElement("select"); select.setAttribute("aria-label", "选择 Topic 所属协议功能");
    const seen = new Set();
    for (const item of Object.values(topics)) {
      if (seen.has(item.featureId)) continue;
      seen.add(item.featureId);
      const option = document.createElement("option"); option.value = item.featureId;
      option.textContent = item.label?.split(" · ")[0] || item.featureId;
      select.append(option);
    }
    topicFeature = select.value;
    select.addEventListener("change", () => {
      for (const row of topicRoot.querySelectorAll("[data-topic-feature]")) row.hidden = row.dataset.topicFeature !== select.value;
    });
    label.append(select); topicRoot.append(label);
  }
  const topicEntries = details?.topicMode === "per_operation"
    ? Object.entries(topics).map(([key, item]) => [key, item.label || key])
    : [["commandRequest", "指令下发"], ["commandResponse", "指令应答"], ["eventRequest", "事件上报"], ["eventResponse", "事件应答"]];
  for (const [key, label] of topicEntries) {
    const item = topics[key] || {};
    const optional = key === "eventRequest" || key === "eventResponse" || item.direction === "response";
    const status = optional ? item.status || (item.value?.trim() && item.source?.trim() ? "confirmed" : "unknown") : "confirmed";
    const row = document.createElement("div");
    row.className = "protocol-mqtt-topic";
    if (details?.topicMode === "per_operation") {
      row.dataset.topicFeature = item.featureId;
      row.hidden = item.featureId !== topicFeature;
    }
    const name = document.createElement("strong"); name.textContent = label;
    const valueLabel = document.createElement("label");
    valueLabel.textContent = "Topic 值";
    const value = document.createElement("input");
    value.type = "text"; value.value = status === "not_applicable" ? "" : item.value || "";
    value.autocomplete = "off"; value.dataset.topicValue = key;
    value.setAttribute("aria-label", `${label} Topic 值`);
    value.required = !optional;
    value.disabled = status === "not_applicable";
    valueLabel.append(value);
    const sourceLabel = document.createElement("label");
    sourceLabel.textContent = optional && status === "not_applicable" ? "人工依据 / 来源" : "来源";
    const source = document.createElement("input");
    source.type = "text"; source.value = item.source || ""; source.maxLength = 240;
    source.autocomplete = "off"; source.dataset.topicSource = key;
    source.setAttribute("aria-label", `${label} 来源或人工依据`);
    sourceLabel.append(source);
    row.append(name, valueLabel, sourceLabel);
    if (optional) {
      const statusLabel = document.createElement("label"); statusLabel.textContent = "状态";
      const statusSelect = document.createElement("select"); statusSelect.dataset.topicStatus = key;
      for (const [value, text] of [["unknown", "待确认"], ["confirmed", "已核对原文"], ["not_applicable", "无此 Topic / 不适用"]]) {
        const option = document.createElement("option"); option.value = value; option.textContent = text;
        statusSelect.append(option);
      }
      statusSelect.value = status;
      statusSelect.setAttribute("aria-label", `${label} 状态`);
      statusLabel.append(statusSelect);
      row.append(statusLabel);
    }
    topicRoot.append(row);
  }
  if (readOnly) topicRoot.querySelectorAll("input, select, textarea, button").forEach((control) => { control.disabled = true; });
  const tables = [
    ["protocolMqttRequestParameters", details?.requestParameters, ["范围", "参数", "类型", "必填", "说明", "来源"],
      (item) => [item.scope, item.name, item.type, item.required === true ? "是" : item.required === false ? "否" : "待确认", item.description, item.source]],
    ["protocolMqttResponseParameters", details?.responseParameters, ["范围", "参数", "类型", "必填", "说明", "来源"],
      (item) => [item.scope, item.name, item.type, item.required === true ? "是" : item.required === false ? "否" : "待确认", item.description, item.source]],
    ["protocolMqttResultCodes", details?.resultCodes, ["范围", "结果码", "含义", "来源"],
      (item) => [item.scope, item.code, item.meaning, item.source]],
  ];
  for (const [id, rows, headings, values] of tables) {
    const root = byId(id);
    root.replaceChildren();
    if (!Array.isArray(rows) || !rows.length) {
      root.textContent = "文档未明确提取，待人工确认。";
      continue;
    }
    const table = document.createElement("table");
    const head = document.createElement("thead");
    const headRow = document.createElement("tr");
    headings.forEach((label) => { const cell = document.createElement("th"); cell.textContent = label; headRow.append(cell); });
    head.append(headRow);
    const body = document.createElement("tbody");
    rows.forEach((item) => {
      const row = document.createElement("tr");
      values(item || {}).forEach((value) => { const cell = document.createElement("td"); cell.textContent = String(value ?? "待确认"); row.append(cell); });
      body.append(row);
    });
    table.append(head, body);
    root.append(table);
  }
  byId("protocolMqttDetailsStatus").textContent = details?.topics
    ? "Topic 值和来源可直接编辑。事件 Topic 必须核对原文或明确标为不适用并填写人工依据。原文冲突仍需单独核对。"
    : "该草稿尚无 MQTT 明细，请重新导入原文或在下方补充后校验。";
}

function syncMqttTopicEditor(event) {
  const target = event.target;
  const key = target.dataset.topicValue || target.dataset.topicSource || target.dataset.topicStatus;
  if (!key) return;
  let details;
  try { details = JSON.parse(byId("protocolMqttDetails").value || "{}"); }
  catch { return; }
  details.topics ||= {};
  const item = { ...(details.topics[key] || {}) };
  const value = byId("protocolMqttTopics").querySelector(`[data-topic-value="${key}"]`);
  const source = byId("protocolMqttTopics").querySelector(`[data-topic-source="${key}"]`);
  const status = byId("protocolMqttTopics").querySelector(`[data-topic-status="${key}"]`);
  if (value) value.disabled = status?.value === "not_applicable";
  item.source = source?.value.trim() || "";
  item.value = status?.value === "not_applicable" ? "" : value?.value || "";
  if (status) item.status = status.value;
  if (value?.disabled) value.value = "";
  details.topics[key] = item;
  byId("protocolMqttDetails").value = JSON.stringify(details, null, 2);
  const sourceLabel = source?.closest("label");
  if (sourceLabel && status) sourceLabel.firstChild.textContent = status.value === "not_applicable" ? "人工依据 / 来源" : "来源";
}

byId("protocolMqttTopics").addEventListener("input", syncMqttTopicEditor);
byId("protocolMqttTopics").addEventListener("change", syncMqttTopicEditor);

function selectDraft(draftId) {
  const draft = state.catalog.drafts.find((item) => item.draftId === draftId);
  if (!draft) return;
  state.selectedDraftId = draftId;
  byId("protocolImportIntoDraft").hidden = readOnly || Boolean(globalThis.SMARTLOCK_CLOUD);
  state.issues = [];
  state.confirmationId = draft.confirmationId || "";
  state.hasValidation = false;
  byId("protocolEditorHint").textContent = `来源：${draft.sourceReference}${draft.fields.documentSourceReference ? ` · 导入文档：${draft.fields.documentSourceReference}` : ""} · 草稿 ID：${draftId}`;
  byId("protocolTargetModel").value = draft.targetModelId || "";
  byId("protocolAdapterId").value = draft.fields.adapterId || "";
  byId("protocolTransport").value = draft.fields.transport || "";
  byId("protocolDisplayName").value = draft.fields.displayName || "";
  byId("protocolVersion").value = draft.fields.version && draft.fields.version !== "unknown" ? draft.fields.version : "1";
  byId("protocolMqttDetails").value = JSON.stringify(draft.fields.mqttDetails ?? {}, null, 2);
  byId("protocolMqttTopics").replaceChildren();
  byId("protocolRequestSchema").value = JSON.stringify(draft.fields.requestSchema ?? {}, null, 2);
  byId("protocolResponseSchema").value = JSON.stringify(draft.fields.responseSchema ?? {}, null, 2);
  byId("protocolFeatures").value = JSON.stringify(draft.fields.features ?? [], null, 2);
  byId("protocolAdditionalEvidence").value = JSON.stringify(Object.fromEntries(
    Object.entries(draft.fieldEvidence || {}).filter(([key]) => !FIELD_KEYS.includes(key))), null, 2);
  byId("protocolExamples").value = JSON.stringify(draft.examples || [], null, 2);
  const candidates = draft.fields.testCandidates || [];
  const candidateList = byId("protocolCandidateList");
  candidateList.replaceChildren();
  for (const candidate of candidates) {
    const examples = (draft.examples || []).filter((item) => item.request?.cmd === candidate.command).length;
    const source = candidate.source || draft.fields.features?.find((item) => item.command === candidate.command)?.source;
    const row = document.createElement("li");
    row.textContent = `${candidate.title || candidate.command} · ${examples ? `${examples} 组明确示例` : "预期待确认"} · ${source || "来源待确认"}`;
    candidateList.append(row);
  }
  byId("protocolCandidatePreview").hidden = !candidates.length;
  for (const key of FIELD_KEYS) {
    byId("protocolEvidenceFields").querySelector(`[data-evidence-status="${key}"]`).value = draft.fieldEvidence?.[key]?.status || "unknown";
    byId("protocolEvidenceFields").querySelector(`[data-evidence-source="${key}"]`).value = draft.fieldEvidence?.[key]?.source || "";
    byId("protocolEvidenceFields").querySelector(`[data-evidence-conflict="${key}"]`).value = draft.fieldEvidence?.[key]?.conflictDetails || "";
  }
  refreshReviewForms();
  byId("protocolFields").disabled = readOnly;
  byId("protocolImportIntoDraft").hidden = readOnly || Boolean(globalThis.SMARTLOCK_CLOUD);
  byId("protocolImportIntoDraft").disabled = state.busy;
  byId("protocolSaveDraft").disabled = readOnly;
  byId("protocolValidateDraft").disabled = readOnly;
  byId("protocolReviewDraft").disabled = readOnly;
  byId("protocolIssues").hidden = true;
  byId("protocolReviewPanel").hidden = true;
  byId("protocolConfirmCheckbox").checked = false;
  syncActionButtons();
  setStatus(byId("protocolEditorMessage"), state.confirmationId ? "草稿已确认；发布前请重新校验。" : "正在编辑草稿。", "info");
}

async function openDraft(draftId) {
  if (state.busy) return;
  const requestId = ++catalogRequestId;
  try {
    const payload = await managementQuery('protocol', { kind: 'draft', draftId });
    if (requestId !== catalogRequestId) return;
    state.revision = payload.revision;
    state.catalog.drafts = state.catalog.drafts.filter(item => item.draftId !== draftId).concat(payload.item);
  } catch (error) {
    setStatus(byId("protocolCatalogMessage"), `无法读取最新草稿：${error.message}`, "error");
    return;
  }
  const draft = state.catalog.drafts.find((item) => item.draftId === draftId);
  if (!draft) { setStatus(byId("protocolCatalogMessage"), "该草稿已删除，请重新选择。", "warn"); return; }
  if (draft.fields?.manualEntry) {
    loadManualDraft(draft);
    byId("protocolSourceDialog").showModal();
    return;
  }
  selectDraft(draftId);
  byId("protocolEditorDialog").showModal();
}

function loadManualDraft(draft) {
  importIntoDraftId = draft.draftId;
  byId("protocolSourceTitle").textContent = "编辑手工协议草稿";
  byId("protocolSourceFileLabel").hidden = true;
  byId("protocolOnlineSource").hidden = true;
  byId("protocolManualSourceFields").hidden = false;
  byId("protocolManualSaveDraft").hidden = false;
  byId("protocolManualEnterReview").hidden = false;
  byId("protocolCreateDraftSubmit").hidden = true;
  byId("protocolSourcePrivacy").hidden = true;
  byId("protocolSourceStatus").hidden = true;
  byId("protocolSourceModel").value = draft.targetModelId || "";
  byId("protocolSourceTransport").value = draft.fields.transport || "";
  byId("protocolManualAdapterId").value = draft.fields.adapterId || "";
  byId("protocolManualDisplayName").value = draft.fields.displayName || "";
  byId("protocolManualVersion").value = draft.fields.version || "";
  const topics = draft.fields.mqttDetails?.topics || {};
  for (const key of ["commandRequest", "commandResponse"]) byId(`protocolManual${key[0].toUpperCase()}${key.slice(1)}Topic`).value = topics[key]?.value || "";
  for (const key of ["eventRequest", "eventResponse"]) {
    byId(`protocolManual${key[0].toUpperCase()}${key.slice(1)}Status`).value = topics[key]?.status || "unknown";
    byId(`protocolManual${key[0].toUpperCase()}${key.slice(1)}Topic`).value = topics[key]?.value || "";
  }
  byId("protocolManualFeatures").replaceChildren();
  for (const feature of draft.fields.features || []) {
    const operation = feature.operationVariants?.[0] || feature;
    const row = addManualFeature();
    row.dataset.manualFeatureId = feature.id || "";
    row.dataset.manualOperationId = operation.id || "";
    row.querySelector("[data-manual-label]").value = operation.label || feature.label || "";
    row.querySelector("[data-manual-request]").value = operation.request && typeof operation.request === "object" ? JSON.stringify(operation.request, null, 2) : "";
    row.querySelector("[data-manual-response]").value = operation.expectedResponse && typeof operation.expectedResponse === "object" ? JSON.stringify(operation.expectedResponse, null, 2) : "";
    const topicInputs = manualFeatureTopicInput(feature, operation);
    row.querySelector("[data-manual-request-topic]").value = topicInputs.requestTopic;
    row.querySelector("[data-manual-response-topic]").value = topicInputs.responseTopic;
    row.querySelector("[data-manual-result-meaning]").value = operation.resultCodes?.[0]?.meaning || feature.resultCodes?.[0]?.meaning || draft.fields.mqttDetails?.resultCodes?.find((item) => item.scope === feature.id)?.meaning || "";
  }
  if (!draft.fields.features?.length) addManualFeature();
  byId("protocolManualConfirmed").checked = draft.fieldEvidence?.displayName?.status === "confirmed";
  byId("protocolManualStatus").textContent = "正在编辑手工草稿；保存不会更改草稿 ID。";
  renderManualTransportForm();
}

function editorValue() {
  const form = byId("protocolEditorForm");
  if (form.checkValidity && !form.checkValidity()) {
    const invalid = form.querySelector(":invalid");
    for (let parent = invalid?.parentElement; parent; parent = parent.parentElement) if (parent.tagName === "DETAILS") parent.open = true;
    form.reportValidity(); throw new Error("请先修正表单中标出的无效输入。");
  }
  let fields;
  try {
    fields = {
      ...(state.catalog.drafts.find((item) => item.draftId === state.selectedDraftId)?.fields || {}),
      adapterId: byId("protocolAdapterId").value.trim(),
      transport: byId("protocolTransport").value.trim(),
      displayName: byId("protocolDisplayName").value.trim(),
      version: byId("protocolVersion").value.trim(),
      requestSchema: JSON.parse(byId("protocolRequestSchema").value),
      responseSchema: JSON.parse(byId("protocolResponseSchema").value),
      features: JSON.parse(byId("protocolFeatures").value || "[]"),
    };
    if (fields.transport.toLowerCase() === "mqtt") fields.mqttDetails = JSON.parse(byId("protocolMqttDetails").value || "{}");
    if (!fields.requestSchema || Array.isArray(fields.requestSchema) || typeof fields.requestSchema !== "object"
      || !fields.responseSchema || Array.isArray(fields.responseSchema) || typeof fields.responseSchema !== "object") {
      throw new Error("请求和响应 Schema 必须是 JSON 对象");
    }
    if (!Array.isArray(fields.features)) throw new Error("协议功能必须是 JSON 数组");
    if (Array.isArray(fields.commands)) fields.commands = fields.features.map((feature) => feature.command || feature.id);
    fields.testCandidates = fields.features.map((feature) => ({
      title: feature.label, command: feature.command || feature.id, source: feature.source,
      status: "review_required", executable: false,
    }));
  } catch (error) {
    throw new Error(`协议元数据 JSON 无效：${error.message}`);
  }
  let examples;
  try {
    examples = JSON.parse(byId("protocolExamples").value || "[]");
    if (!Array.isArray(examples)) throw new Error("示例必须是 JSON 数组");
  } catch (error) {
    throw new Error(`声明示例 JSON 无效：${error.message}`);
  }
  if (fields.mqttDetails?.topicMode === "per_operation") {
    const topics = fields.mqttDetails.topics || {};
    for (const feature of fields.features) {
      const requestTopic = topics[`${feature.id}.request`]?.value ?? "";
      const responseTopic = topics[`${feature.id}.response`]?.value ?? "";
      for (const operation of feature.operationVariants || []) {
        operation.requestTopic = feature.interfaceType === "主动上报" ? "" : requestTopic;
        operation.responseTopic = feature.interfaceType === "主动上报" ? requestTopic : responseTopic;
      }
      for (const example of examples.filter((item) => item.featureId === feature.id)) {
        example.requestTopic = requestTopic;
        example.responseTopic = responseTopic;
      }
    }
  }
  const fieldEvidence = {};
  const additionalEvidence = JSON.parse(byId("protocolAdditionalEvidence").value || "{}");
  if (!additionalEvidence || typeof additionalEvidence !== "object" || Array.isArray(additionalEvidence)) {
    throw new Error("其他字段证据必须是 JSON 对象");
  }
  for (const key of FIELD_KEYS) {
    fieldEvidence[key] = {
      status: byId("protocolEvidenceFields").querySelector(`[data-evidence-status="${key}"]`).value,
      source: byId("protocolEvidenceFields").querySelector(`[data-evidence-source="${key}"]`).value.trim(),
      conflictDetails: byId("protocolEvidenceFields").querySelector(`[data-evidence-conflict="${key}"]`).value.trim(),
    };
  }
  fieldEvidence.version = { status: "confirmed", source: "平台内部修订标识" };
  const targetModelId = byId("protocolTargetModel").value;
  if (!targetModelId) throw new Error("请选择所属型号；如尚无型号，请先在型号管理中新增并发布。");
  return { targetModelId, fields, fieldEvidence: { ...additionalEvidence, ...fieldEvidence }, examples };
}

function syncActionButtons() {
  const selected = Boolean(state.selectedDraftId);
  byId("protocolImportIntoDraft").hidden = !selected || readOnly || Boolean(globalThis.SMARTLOCK_CLOUD);
  byId("protocolImportIntoDraft").disabled = state.busy;
  byId("protocolPublishDraft").hidden = !state.confirmationId;
  byId("protocolPublishDraft").disabled = readOnly || !selected || !state.confirmationId || !state.hasValidation || state.issues.length > 0 || state.busy;
  for (const id of ["protocolSaveDraft", "protocolValidateDraft", "protocolReviewDraft", "protocolConfirmPublish"]) {
    const button = byId(id);
    if (button) button.disabled = readOnly || state.busy || (id !== "protocolConfirmPublish" && !selected);
  }
  if (byId("protocolConfirmPublish")) byId("protocolConfirmPublish").disabled = readOnly || state.busy || !byId("protocolConfirmCheckbox").checked;
}

function showIssues(issues) {
  state.issues = issues;
  const section = byId("protocolIssues");
  const list = byId("protocolIssueList");
  list.replaceChildren();
  for (const issue of issues) {
    const li = document.createElement("li");
    const draft = state.catalog.drafts.find(item => item.draftId === state.selectedDraftId);
    const detail = describeReviewIssue(issue, draft?.fieldEvidence || {}, draft?.fields?.features || []);
    li.textContent = detail.text;
    if (detail.key) {
      const link = document.createElement("button"); link.type = "button"; link.textContent = "前往处理";
      link.addEventListener("click", () => focusReviewField(byId, detail.key)); li.append(link);
    }
    list.append(li);
  }
  section.hidden = issues.length === 0;
  if (issues.length) section.focus();
  syncActionButtons();
}

async function mutate(action, body) {
  state.busy = true; syncActionButtons();
  try {
    const result = await request(`/api/protocol-catalog/${action}`, { ...body, revision: state.revision, responseMode: 'compact' });
    acceptCatalog(result);
    window.dispatchEvent(new CustomEvent("protocol-catalog-changed"));
    return result;
  } catch (error) {
    setStatus(byId("protocolEditorMessage"), error.message, "error");
    if (error.message.includes("其他页面修改")) window.setTimeout(loadCatalog, 0);
    throw error;
  } finally {
    state.busy = false; syncActionButtons();
  }
}

const randomStableId = createClientId;

function manualJson(text, label) {
  if (!text.trim()) return null;
  let value;
  try { value = JSON.parse(text); }
  catch (error) { throw new Error(`${label} JSON 无效：${error.message}`); }
  if (!value || Array.isArray(value) || typeof value !== "object") throw new Error(`${label} 必须是 JSON 对象`);
  return value;
}

function renderManualTransportForm() {
  const transport = byId("protocolSourceTransport").value;
  byId("protocolManualMqttFields").hidden = transport !== "mqtt";
  updateManualTransportForm(byId("protocolManualFeatures"), transport);
}

function addManualFeature() {
  const row = appendManualFeature(byId("protocolManualFeatureTemplate"), byId("protocolManualFeatures"), byId("protocolSourceTransport").value, randomStableId,
    (feature) => { feature.remove(); byId("protocolManualConfirmed").checked = false; });
  byId("protocolManualConfirmed").checked = false;
  return row;
}

function resetManualProtocolForm() {
  byId("protocolManualAdapterId").value = randomStableId();
  byId("protocolManualDisplayName").value = "";
  byId("protocolManualVersion").value = "1";
  byId("protocolManualCommandRequestTopic").value = "";
  byId("protocolManualCommandResponseTopic").value = "";
  byId("protocolManualEventRequestTopic").value = "";
  byId("protocolManualEventResponseTopic").value = "";
  byId("protocolManualEventRequestStatus").value = "unknown";
  byId("protocolManualEventResponseStatus").value = "unknown";
  byId("protocolManualConfirmed").checked = false;
  byId("protocolManualFeatures").replaceChildren();
  byId("protocolManualStatus").textContent = "";
  addManualFeature();
}

function manualDraftInput() {
  const transport = byId("protocolSourceTransport").value;
  const functions = [...byId("protocolManualFeatures").children].map((row, index) => ({
    featureId: row.dataset.manualFeatureId,
    operationId: row.dataset.manualOperationId,
    label: row.querySelector("[data-manual-label]").value.trim(),
    request: manualJson(row.querySelector("[data-manual-request]").value, `功能 ${index + 1} 发送`),
    expectedResponse: manualJson(row.querySelector("[data-manual-response]").value, `功能 ${index + 1} 预期响应`),
    ...(transport === "mqtt" ? {
      requestTopic: row.querySelector("[data-manual-request-topic]").value.trim(),
      responseTopic: row.querySelector("[data-manual-response-topic]").value.trim(),
    } : {}),
    resultCodeMeaning: row.querySelector("[data-manual-result-meaning]").value.trim(),
  }));
  return {
    modelId: byId("protocolSourceModel").value,
    transport,
    displayName: byId("protocolManualDisplayName").value.trim(),
    version: byId("protocolManualVersion").value.trim(),
    adapterId: byId("protocolManualAdapterId").value,
    confirmed: byId("protocolManualConfirmed").checked,
    topics: transport === "mqtt" ? {
      commandRequest: byId("protocolManualCommandRequestTopic").value.trim(),
      commandResponse: byId("protocolManualCommandResponseTopic").value.trim(),
      eventRequest: { status: byId("protocolManualEventRequestStatus").value, value: byId("protocolManualEventRequestTopic").value.trim() },
      eventResponse: { status: byId("protocolManualEventResponseStatus").value, value: byId("protocolManualEventResponseTopic").value.trim() },
    } : {},
    functions,
  };
}

async function createDraft(input) {
  if (!input.modelId) throw new Error("请先选择已发布型号；没有型号时，请先到型号管理新增并发布。");
  if (!input.transport) throw new Error("请选择协议类型");
  const payload = buildManualProtocolDraft(input);
  const result = await mutate("import", payload);
  state.selectedDraftId = result.draftId;
  renderLists();
  loadManualDraft(state.catalog.drafts.find((item) => item.draftId === result.draftId));
  byId("protocolManualStatus").textContent = input.confirmed && manualProtocolComplete(input)
    ? "手工填写内容已标记为已确认；仍需进入审核、离线校验并发布。"
    : "手工协议草稿已创建；未明确确认或内容不完整的字段仍待核对。";
}

async function saveManualDraft() {
  if (!importIntoDraftId) return false;
  try {
    const input = manualDraftInput();
    if (!input.modelId) throw new Error("请选择所属型号");
    if (!input.transport) throw new Error("请选择协议类型");
    const payload = buildManualProtocolDraft(input);
    await mutate("edit", { draftId: importIntoDraftId, ...payload });
    renderLists();
    loadManualDraft(state.catalog.drafts.find((item) => item.draftId === importIntoDraftId));
    byId("protocolManualStatus").textContent = "草稿已保存；草稿 ID 保持不变。可以继续编辑或进入审核。";
    return true;
  } catch (error) { setStatus(byId("protocolManualStatus"), error.message, "error"); return false; }
}

function enterManualDraftReview() {
  if (!importIntoDraftId) return;
  const draftId = importIntoDraftId;
  void (async () => {
    if (!await saveManualDraft()) return;
    const draft = state.catalog.drafts.find((item) => item.draftId === draftId);
    if (!draft) return;
    byId("protocolSourceDialog").close();
    selectDraft(draftId);
    byId("protocolEditorDialog").showModal();
  })();
}

function importErrorMessage(error) {
  return error.status === 404
    ? "协议导入接口不存在（HTTP 404）。前后端版本可能不匹配，请部署匹配版本并重启服务后重试。"
    : error.message;
}

async function saveDraft(event) {
  event?.preventDefault();
  if (!state.selectedDraftId) return;
  try {
    const data = editorValue();
    await mutate("edit", { draftId: state.selectedDraftId, ...data });
    state.confirmationId = ""; state.issues = [];
    selectDraft(state.selectedDraftId);
    setStatus(byId("protocolEditorMessage"), "草稿已保存。请运行离线校验。", "info");
  } catch (error) {
    setStatus(byId("protocolEditorMessage"), error.message, "error");
  }
}

async function validateSelected() {
  if (!state.selectedDraftId) return false;
  try {
    const data = editorValue();
    await mutate("edit", { draftId: state.selectedDraftId, ...data });
    state.confirmationId = "";
    const result = await request("/api/protocol-catalog/validate", { draftId: state.selectedDraftId });
    showIssues(result.issues || []);
    state.hasValidation = true;
    setStatus(byId("protocolEditorMessage"), result.issues?.length ? "校验发现问题，请按列表修正。" : "离线校验通过。接下来可单独审核并确认发布。", result.issues?.length ? "error" : "ok");
    return !result.issues?.length;
  } catch (error) {
    showIssues([error.message]);
    setStatus(byId("protocolEditorMessage"), error.message, "error");
    return false;
  }
}

async function reviewDraft() {
  if (!await validateSelected()) return;
  byId("protocolReviewSummary").textContent = `${byId("protocolDisplayName").value.trim()} · ${byId("protocolTransport").value.trim().toUpperCase()}`;
  byId("protocolReviewPanel").hidden = false;
  byId("protocolReviewTitle").focus();
}

async function confirmDraft() {
  try {
    const result = await mutate("confirm", { draftId: state.selectedDraftId, confirmed: true });
    state.confirmationId = result.confirmationId;
    byId("protocolReviewPanel").hidden = true;
    setStatus(byId("protocolEditorMessage"), "发布确认已保存。请再次点击“发布版本”完成独立发布步骤。", "ok");
    syncActionButtons();
  } catch (_error) { /* mutate reports the actionable error */ }
}

async function publishDraft() {
  try {
    const result = await mutate("publish", { draftId: state.selectedDraftId, confirmationId: state.confirmationId });
    const ref = result.reference;
    state.selectedDraftId = ""; state.confirmationId = ""; state.issues = [];
    byId("protocolFields").disabled = true;
    byId("protocolImportIntoDraft").hidden = true;
    byId("protocolEditorHint").textContent = "选择一个草稿进行编辑和审核。";
    setStatus(byId("protocolEditorMessage"), `协议已发布并绑定型号：${ref.adapterId} · ${ref.transport} · ${ref.version}。尚未生成用例；请到“用例管理”点击“根据协议生成用例草稿”。`, "ok");
    syncActionButtons();
  } catch (_error) { /* mutate reports the actionable error */ }
}

function onEditorChange() {
  if (state.confirmationId || state.hasValidation) {
    state.confirmationId = "";
    state.hasValidation = false;
    state.issues = ["草稿内容已修改，请保存并重新校验，再次审核确认。"];
    showIssues(state.issues);
    byId("protocolReviewPanel").hidden = true;
    byId("protocolConfirmCheckbox").checked = false;
    setStatus(byId("protocolEditorMessage"), state.issues[0], "error");
  }
  syncActionButtons();
}

async function readSourceFile(file) {
  if (!file) return;
  if (!state.loaded) {
    setStatus(byId("protocolSourceStatus"), "协议目录尚未连接，请刷新目录并确认服务已更新。", "error"); return;
  }
  const extension = file.name.split(".").pop()?.toLowerCase();
  if (!["md", "txt", "docx"].includes(extension)) {
    setStatus(byId("protocolSourceStatus"), extension === "doc"
      ? "旧版 .doc 无法可靠离线解析，请另存为 .docx 后导入。"
      : "只支持 .md、.txt 或 .docx 文档。", "error"); return;
  }
  if (file.size > 2 * 1024 * 1024) {
    setStatus(byId("protocolSourceStatus"), "本地预览文件不能超过 2 MiB。", "error"); return;
  }
  try {
    if (globalThis.SMARTLOCK_CLOUD) throw new Error("云端暂不接收协议文档；请在本机服务导入并审核。");
    const targetModelId = byId("protocolSourceModel").value;
    const transport = byId("protocolSourceTransport").value;
    const targetDraftId = importIntoDraftId;
    if (!targetModelId) throw new Error("请先选择已发布型号；没有型号时，请先到型号管理新增并发布。");
    if (!transport) throw new Error("请选择协议类型");
    const body = { sourceReference: file.name };
    if (extension === "docx") {
      const bytes = new Uint8Array(await file.arrayBuffer());
      let binary = "";
      for (let offset = 0; offset < bytes.length; offset += 0x8000) {
        binary += String.fromCharCode(...bytes.subarray(offset, offset + 0x8000));
      }
      body.documentBase64 = btoa(binary);
    } else {
      body.documentText = await file.text();
    }
    setStatus(byId("protocolSourceStatus"), "本机服务正在离线提取文档…", "info");
    const preview = await request("/api/protocol-catalog/preview-document", body);
    await importDocumentExtraction(preview.extraction, {
      targetModelId, transport, targetDraftId, source: file.name,
      documentText: body.documentText,
    });
  } catch (error) {
    setStatus(byId("protocolSourceStatus"), importErrorMessage(error), "error");
  } finally {
    byId("protocolSourceFile").value = "";
  }
}

async function importDocumentExtraction(extracted, { targetModelId, transport, targetDraftId, source, documentText }) {
  if (!extracted?.fields || !extracted?.fieldEvidence || !Array.isArray(extracted?.examples)) throw new Error("文档提取响应无效");
  const detectedTransport = String(extracted.fields.transport || "").toLowerCase();
  if (detectedTransport && detectedTransport !== transport) throw new Error(`文档识别为 ${detectedTransport.toUpperCase()}，当前选择 ${transport.toUpperCase()}。请核对类型后重新导入。`);
  const { documentPreview, ...importPayload } = extracted;
  importPayload.fields = { ...importPayload.fields, transport };
  let result;
  if (targetDraftId) {
    if (!window.confirm(`将替换当前草稿的字段、证据和示例，并撤销原发布确认。原来源引用“${state.catalog.drafts.find((item) => item.draftId === targetDraftId)?.sourceReference || ""}”保留；导入文档来源另行记录。确认替换？`)) {
      setStatus(byId("protocolSourceStatus"), "已取消替换，草稿未修改；可重新选择文档。", "info");
      return;
    }
    const draft = state.catalog.drafts.find((item) => item.draftId === targetDraftId);
    if (!draft) throw new Error("目标草稿已不存在，请刷新目录后重试。");
    importPayload.fields.documentSourceReference = source;
    result = await mutate("edit", { ...importPayload, draftId: targetDraftId, targetModelId: draft.targetModelId || targetModelId });
  } else {
    result = await mutate("import", { ...importPayload, targetModelId });
  }
  byId("protocolLocalPreview").value = documentPreview || documentText || "";
  byId("protocolLocalPreviewPanel").hidden = false;
  byId("protocolSourceReference").value = source;
  const selectedDraftId = targetDraftId || result.draftId;
  state.selectedDraftId = selectedDraftId;
  selectDraft(selectedDraftId);
  byId("protocolSourceDialog").close();
  byId("protocolEditorDialog").showModal();
  showIssues(extracted.issues || []);
  setStatus(byId("protocolSourceStatus"), targetDraftId ? "文档内容已写入现有草稿；原来源引用未变，导入来源已记录。" : "草稿已在本机创建，文档冲突待人工核对。", "ok");
  setStatus(byId("protocolEditorMessage"), `已提取 ${extracted.fields.features?.length || 0} 项功能、${extracted.examples.length} 组示例；请核对证据与待确认项。`, "info");
  importIntoDraftId = "";
}

function onlineControls(busy) {
  byId("protocolOnlineStart").disabled = busy || readOnly || Boolean(globalThis.SMARTLOCK_CLOUD) || !state.loaded;
  byId("protocolOnlineCancel").hidden = !busy;
  for (const id of ["protocolDocumentUrl", "protocolSourceFile", "protocolSourceModel", "protocolSourceTransport"]) byId(id).disabled = busy || readOnly || Boolean(globalThis.SMARTLOCK_CLOUD);
}

async function cancelOnlineImport() {
  onlineGeneration++;
  const sessionId = onlineSession; onlineSession = "";
  onlineControls(false);
  if (sessionId) await request("/api/online-protocol/cancel", { sessionId }).catch(() => {});
}

byId("protocolOnlineCancel").addEventListener("click", async () => {
  await cancelOnlineImport();
  setStatus(byId("protocolSourceStatus"), "已取消在线读取，草稿未修改。", "info");
});
byId("protocolOnlineStart").addEventListener("click", async () => {
  const generation = ++onlineGeneration;
  const context = {
    targetModelId: byId("protocolSourceModel").value,
    transport: byId("protocolSourceTransport").value,
    targetDraftId: importIntoDraftId,
  };
  try {
    if (readOnly || globalThis.SMARTLOCK_CLOUD || !state.loaded) throw new Error("请在本机服务加载目录后导入。");
    if (!context.targetModelId || !context.transport) throw new Error("请先选择所属型号和协议类型。");
    onlineControls(true);
    setStatus(byId("protocolSourceStatus"), "请在弹出的文档窗口登录，再从顶部“文档导入”菜单读取正文。", "info");
    const started = await request("/api/online-protocol/start", { url: byId("protocolDocumentUrl").value.trim() });
    if (generation !== onlineGeneration) {
      await request("/api/online-protocol/cancel", { sessionId: started.sessionId }); return;
    }
    onlineSession = started.sessionId;
    while (generation === onlineGeneration) {
      await new Promise(resolve => setTimeout(resolve, 1000));
      if (generation !== onlineGeneration) return;
      const result = await request("/api/online-protocol/poll", { sessionId: onlineSession });
      if (generation !== onlineGeneration) return;
      if (result.state === "pending") continue;
      onlineSession = "";
      if (result.state === "cancelled") { setStatus(byId("protocolSourceStatus"), "文档窗口已关闭，草稿未修改。", "info"); return; }
      await importDocumentExtraction(result.extraction, { ...context, source: result.extraction.sourceReference });
      return;
    }
  } catch (error) {
    if (generation === onlineGeneration) setStatus(byId("protocolSourceStatus"), importErrorMessage(error), "error");
  } finally {
    if (generation === onlineGeneration) await cancelOnlineImport();
  }
});

makeEvidenceRows();
byId("protocolCatalogRefresh").addEventListener("click", () => window.dispatchEvent(new CustomEvent("model-protocol-refresh")));
byId("protocolDetailX").addEventListener("click", () => byId("protocolDetailDialog").close());
byId("protocolDetailClose").addEventListener("click", () => byId("protocolDetailDialog").close());
byId("protocolEditorClose").addEventListener("click", () => byId("protocolEditorDialog").close());
byId("protocolEditorCancel").addEventListener("click", () => byId("protocolEditorDialog").close());
byId("protocolSourceClose").addEventListener("click", () => { importIntoDraftId = ""; byId("protocolSourceDialog").close(); });
byId("protocolSourceDialog").addEventListener("close", () => { importIntoDraftId = ""; cancelOnlineImport(); });
byId("protocolImportButton").disabled = true;
byId("protocolCreateDraft").disabled = true;
byId("protocolSourceFile").disabled = true;
byId("protocolSourceReference").disabled = readOnly;
byId("protocolSourceTransport").addEventListener("change", () => { renderModelOptions(); renderManualTransportForm(); });
byId("protocolGoToModels").addEventListener("click", () => {
  byId("protocolSourceDialog").close();
  window.DEVICE_TEST_SET_WORKSPACE?.("model-management");
});
if (readOnly || globalThis.SMARTLOCK_CLOUD) byId("protocolSourceStatus").textContent = globalThis.SMARTLOCK_CLOUD
  ? "协议文件只允许在本机服务离线导入。" : "当前账号仅可查看协议目录；导入、编辑和发布需要管理员权限。";
byId("protocolImportButton").addEventListener("click", () => {
  importIntoDraftId = "";
  const selected = state.models.find((item) => item.modelId === selectedModelId);
  if (!isPublishedProfile(selected)) return;
  byId("protocolSourceFile").value = "";
  byId("protocolSourceTitle").textContent = "导入协议文档";
  byId("protocolSourceFileLabel").hidden = false;
  byId("protocolOnlineSource").hidden = Boolean(globalThis.SMARTLOCK_CLOUD) || readOnly;
  onlineControls(false);
  byId("protocolManualSourceFields").hidden = true;
  byId("protocolSourcePrivacy").hidden = false;
  byId("protocolSourceStatus").hidden = false;
  byId("protocolSourceDialog").showModal();
  byId("protocolSourceModel").value = protocolTargetForProfile(selected, sharedMode);
  if (selectedTransport && [...byId("protocolSourceTransport").options].some((option) => option.value === selectedTransport)) byId("protocolSourceTransport").value = selectedTransport;
  renderModelOptions();
  byId("protocolSourceFile").focus();
});
byId("protocolImportIntoDraft").addEventListener("click", () => {
  const draft = state.catalog.drafts.find((item) => item.draftId === state.selectedDraftId);
  if (!draft || readOnly || globalThis.SMARTLOCK_CLOUD) return;
  importIntoDraftId = draft.draftId;
  byId("protocolSourceFile").value = "";
  byId("protocolSourceTitle").textContent = "导入文档到当前草稿";
  byId("protocolSourceFileLabel").hidden = false;
  byId("protocolOnlineSource").hidden = Boolean(globalThis.SMARTLOCK_CLOUD) || readOnly;
  onlineControls(false);
  byId("protocolManualSourceFields").hidden = true;
  byId("protocolSourcePrivacy").hidden = false;
  byId("protocolSourceStatus").hidden = false;
  byId("protocolSourceDialog").showModal();
  byId("protocolSourceModel").value = draft.targetModelId || "";
  byId("protocolSourceTransport").value = draft.fields.transport || "";
  renderModelOptions();
  byId("protocolSourceFile").focus();
});
byId("protocolCreateDraft").addEventListener("click", () => {
  importIntoDraftId = "";
  const selected = state.models.find((item) => item.modelId === selectedModelId);
  if (!isPublishedProfile(selected)) return;
  byId("protocolSourceTitle").textContent = "新建协议草稿";
  byId("protocolManualSaveDraft").hidden = true;
  byId("protocolManualEnterReview").hidden = true;
  byId("protocolCreateDraftSubmit").hidden = false;
  byId("protocolSourceFileLabel").hidden = true;
  byId("protocolOnlineSource").hidden = true;
  byId("protocolManualSourceFields").hidden = false;
  byId("protocolSourcePrivacy").hidden = true;
  byId("protocolSourceStatus").hidden = true;
  byId("protocolLocalPreviewPanel").hidden = true;
  byId("protocolSourceDialog").showModal();
  byId("protocolSourceModel").value = protocolTargetForProfile(selected, sharedMode);
  if (selectedTransport && [...byId("protocolSourceTransport").options].some((option) => option.value === selectedTransport)) byId("protocolSourceTransport").value = selectedTransport;
  renderModelOptions();
  resetManualProtocolForm();
  byId("protocolManualDisplayName").focus();
});
window.addEventListener("protocol-create-for-model", async (event) => {
  window.DEVICE_TEST_SET_WORKSPACE?.("protocol-management");
  selectedModelId = event.detail?.modelId || "";
  sharedMode = false;
  await loadCatalog();
  byId("protocolSourceModel").value = event.detail?.modelId || "";
  byId("protocolCreateDraft").click();
});
byId("protocolCreateDraftSubmit").addEventListener("click", async () => {
  try {
    const input = manualDraftInput();
    await createDraft(input);
  } catch (error) { setStatus(byId("protocolManualStatus"), importErrorMessage(error), "error"); }
});
byId("protocolManualSaveDraft").addEventListener("click", saveManualDraft);
byId("protocolManualEnterReview").addEventListener("click", enterManualDraftReview);
for (const type of ["input", "change"]) byId("protocolManualSourceFields").addEventListener(type, (event) => {
  if (event.target.id !== "protocolManualConfirmed") byId("protocolManualConfirmed").checked = false;
});
byId("protocolManualAddFeature").addEventListener("click", addManualFeature);
byId("protocolSourceFile").addEventListener("change", (event) => readSourceFile(event.target.files?.[0]));
byId("protocolEditorForm").addEventListener("submit", saveDraft);
byId("protocolEditorForm").addEventListener("input", onEditorChange);
byId("protocolEditorForm").addEventListener("change", onEditorChange);
byId("protocolMqttDetails").addEventListener("change", refreshReviewForms);
byId("protocolTransport").addEventListener("change", refreshReviewForms);
byId("protocolValidateDraft").addEventListener("click", validateSelected);
byId("protocolReviewDraft").addEventListener("click", reviewDraft);
byId("protocolConfirmCheckbox").addEventListener("change", syncActionButtons);
byId("protocolConfirmPublish").addEventListener("click", confirmDraft);
byId("protocolPublishDraft").addEventListener("click", publishDraft);
window.addEventListener("platform-workspace-change", (event) => {
  if (["protocol-management", "model-management", "model-protocol-management"].includes(event.detail?.workspace)) void loadCatalog();
});

function refreshReviewForms() {
  try { renderProtocolReviewForms({ byId, onChange: onEditorChange }); }
  catch (error) { setStatus(byId("protocolEditorMessage"), `表单暂时无法显示，请检查原始数据：${error.message}`, "error"); }
}
for (const id of ["protocolRequestSchema", "protocolResponseSchema", "protocolFeatures", "protocolExamples", "protocolAdditionalEvidence"]) {
  byId(id).addEventListener("change", refreshReviewForms);
}
