import { isCaseHidden } from "./case-ownership.mjs";
import { effectiveProtocolTypes } from "./model-protocol-domain.mjs";
import { cleanBuiltinPresetRequest, createProtocolLinkStep, createProtocolLinkedDraft, operationForBuiltinCase, protocolOperations } from "./case-protocol-links.mjs";
const byId = (id) => document.getElementById(id);
let transport = "mqtt";
let rows = [];
let loadVersion = 0;
let page = 1;
let modelId = "";
let profiles = [];
let protocolTypes = ["mqtt", "ble"];
const collapsedProtocolBranches = new Set();
let previousTreeSelection = "";
let protocolLabels = { mqtt: "MQTT", ble: "BLE" };
let protocolCatalog = null;
let overrides = [];
let selectedGeneratedDraft = null;
const PAGE_SIZE = 20;
let pageSize = PAGE_SIZE;
const GENERATED_DRAFT_IDENTITY = ["caseId", "transport", "adapterId", "protocolVersion", "protocolRevisionId", "sourceReference", "caseType", "modelId"];

function stableJson(value) {
  if (Array.isArray(value)) return `[${value.map(stableJson).join(",")}]`;
  if (value && typeof value === "object") return `{${Object.keys(value).sort().map((key) => `${JSON.stringify(key)}:${stableJson(value[key])}`).join(",")}}`;
  return JSON.stringify(value);
}

function draftContent(value) {
  const result = { ...value };
  delete result.reviewRequired;
  delete result.blockedReason;
  return result;
}

async function jsonResponse(response) {
  const body = await response.json();
  if (!response.ok || body?.ok === false) throw new Error(body?.error || `HTTP ${response.status}`);
  return body;
}

const jsonCopy = (value) => JSON.parse(JSON.stringify(value));

function mountWhenDialogOpens(dialog, title, attempts = 40) {
  if (dialog?.open) return mountProtocolLinkEditor(dialog, { title });
  if (attempts > 0) setTimeout(() => mountWhenDialogOpens(dialog, title, attempts - 1), 25);
}

function addTextNode(parent, tag, text, className = "") {
  const node = document.createElement(tag);
  node.textContent = text;
  if (className) node.className = className;
  parent.append(node);
  return node;
}

function renderLinkSteps(editor) {
  const list = editor.querySelector("[data-link-steps]");
  list.replaceChildren();
  editor.state.steps.forEach((step, index) => {
    const card = document.createElement("section");
    card.className = "generated-case-draft-step";
    addTextNode(card, "strong", `${index + 1}. ${step.label} · ${step.phase}${step.role === "readback" ? " · 回查" : ""}`);
    addTextNode(card, "small", `${step.protocolLink.featureId} / ${step.protocolLink.operationId} · ${step.protocolLink.source.kind} ${step.protocolLink.source.adapterId} v${step.protocolLink.source.version || "legacy"}`);
    const editable = document.createElement("textarea"); editable.rows = 8; editable.spellcheck = false;
    editable.dataset.linkStepEditor = "";
    editable.setAttribute("aria-label", `编辑步骤 ${index + 1} 的请求和预期`);
    editable.value = JSON.stringify({ request: step.request, expectedResponse: step.expectedResponse }, null, 2);
    const apply = document.createElement("button"); apply.type = "button"; apply.textContent = "应用参数修改";
    apply.addEventListener("click", () => {
      try { captureLinkStepEditors(editor); editor.querySelector("[data-link-status]").textContent = "参数修改已应用；协议原始快照保留，保存后需要重新审核。"; }
      catch (error) { editor.querySelector("[data-link-status]").textContent = `参数无效：${error.message || error}`; }
    });
    const snapshot = document.createElement("details");
    addTextNode(snapshot, "summary", "查看已发布协议原始收发快照");
    addTextNode(snapshot, "pre", JSON.stringify(step.protocolLink.protocolSnapshot, null, 2));
    card.append(editable, apply, snapshot);
    for (const [direction, delta] of [["上移", -1], ["下移", 1]]) {
      const move = document.createElement("button"); move.type = "button"; move.textContent = direction;
      move.disabled = index + delta < 0 || index + delta >= editor.state.steps.length;
      move.addEventListener("click", () => {
        try { captureLinkStepEditors(editor); }
        catch (error) { editor.querySelector("[data-link-status]").textContent = `请先修正步骤参数：${error.message || error}`; return; }
        const target = index + delta;
        [editor.state.steps[index], editor.state.steps[target]] = [editor.state.steps[target], editor.state.steps[index]];
        renderLinkSteps(editor);
      });
      card.append(move);
    }
    const remove = document.createElement("button");
    remove.type = "button";
    remove.textContent = "移除步骤";
    remove.addEventListener("click", () => {
      try { captureLinkStepEditors(editor); }
      catch (error) { editor.querySelector("[data-link-status]").textContent = `请先修正步骤参数：${error.message || error}`; return; }
      editor.state.steps.splice(index, 1); renderLinkSteps(editor);
    });
    card.append(remove);
    list.append(card);
  });
}

function captureLinkStepEditors(editor) {
  const fields = [...editor.querySelectorAll("[data-link-step-editor]")];
  if (fields.length !== editor.state.steps.length) throw new Error("步骤列表已变化，请重新检查");
  editor.state.steps.forEach((step, index) => {
    const value = JSON.parse(fields[index].value);
    if (!value.request || Array.isArray(value.request) || typeof value.request !== "object"
        || !value.expectedResponse || Array.isArray(value.expectedResponse) || typeof value.expectedResponse !== "object") {
      throw new Error(`步骤 ${index + 1} 的 request 和 expectedResponse 都必须是 JSON 对象`);
    }
    const expectedStatus = value.expectedResponse[transport === "ble" ? "statusHex" : "code"];
    const validStatus = transport === "ble" ? /^0x[\da-f]{2}$/i.test(String(expectedStatus || "")) : /^\d{6}$/.test(String(expectedStatus || ""));
    if (!validStatus) throw new Error(`步骤 ${index + 1} 必须有明确格式的预期 code（六位）或 statusHex（0xNN）`);
    step.request = value.request;
    step.expectedResponse = value.expectedResponse;
    step.expectedStatus = expectedStatus;
  });
}

async function loadLinkFeatures(editor) {
  const featureSelect = editor.querySelector("[data-link-feature]");
  featureSelect.replaceChildren(new Option("正在读取已生效协议…", ""));
  try {
    const payload = await fetch("/api/protocol-catalog/operations", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ modelId, transport }) }).then(jsonResponse);
    editor.state.features = (payload.features || []).filter((feature) => feature.definition?.supportStatus === "supported")
      .map((feature) => ({ ...feature, transport }));
    featureSelect.replaceChildren(new Option(editor.state.features.length ? "选择已发布协议功能" : "没有已确认支持的操作", ""));
    for (const feature of editor.state.features) featureSelect.add(new Option(feature.label || feature.id, feature.id));
    populateLinkOperations(editor);
    editor.querySelector("[data-link-status]").textContent = `仅加载型号 ${modelId} 当前已生效的 ${transport.toUpperCase()} 操作；不读取待审核协议。`;
  } catch (error) {
    featureSelect.replaceChildren(new Option("读取已生效协议失败", ""));
    editor.querySelector("[data-link-status]").textContent = `协议操作加载失败：${error.message || error}`;
  }
}

function renderSelectedLinkOperation(editor) {
  const operationSelect = editor.querySelector("[data-link-operation]");
  const preview = editor.querySelector("[data-link-operation-preview]");
  const operation = editor.state.operations.find((item) => item.id === operationSelect.value);
  preview.textContent = operation ? JSON.stringify({ request: operation.request, expectedResponse: operation.expectedResponse }, null, 2)
    : "选择操作后显示完整原始请求与预期回复。查询配置字段以具体操作 request 为准。";
}

function populateLinkOperations(editor) {
  const feature = editor.state.features.find((item) => item.id === editor.querySelector("[data-link-feature]").value);
  const operationSelect = editor.querySelector("[data-link-operation]");
  operationSelect.replaceChildren(new Option(feature ? "选择具体操作" : "先选择协议功能", ""));
  editor.state.operations = feature ? protocolOperations(feature) : [];
  for (const operation of editor.state.operations) operationSelect.add(new Option(operation.label || operation.id, operation.id));
  renderSelectedLinkOperation(editor);
}

function mountProtocolLinkEditor(dialog, { draft = null, title = "", context } = {}) {
  if (context?.transport) transport = context.transport;
  if (context?.modelId) modelId = context.modelId;
  if (!dialog?.querySelector || typeof document.createElement !== "function"
      || !["mqtt", "ble"].includes(transport) || modelId === "__unassigned__") return null;
  let editor = dialog.querySelector("[data-case-protocol-link-editor]");
  if (!editor) {
    editor = document.createElement("section");
    editor.className = "generated-case-draft-card";
    editor.dataset.caseProtocolLinkEditor = "";
    addTextNode(editor, "h3", "协议操作关联草稿");
    addTextNode(editor, "p", "关联内容保存为此型号的待审核工作流。保存与审核都不会开放真实设备发送。", "generated-case-unknown");
    const feature = document.createElement("select"); feature.dataset.linkFeature = ""; feature.setAttribute("aria-label", "协议功能");
    const operation = document.createElement("select"); operation.dataset.linkOperation = ""; operation.setAttribute("aria-label", "协议操作");
    const phase = document.createElement("select"); phase.dataset.linkPhase = ""; phase.setAttribute("aria-label", "步骤阶段");
    phase.add(new Option("主步骤", "main")); phase.add(new Option("清理", "cleanup"));
    const preview = document.createElement("pre"); preview.dataset.linkOperationPreview = "";
    const add = document.createElement("button"); add.type = "button"; add.textContent = "加入步骤";
    const list = document.createElement("div"); list.dataset.linkSteps = "";
    const actions = document.createElement("div"); actions.className = "generated-case-draft-actions";
    const save = document.createElement("button"); save.type = "button"; save.textContent = "保存关联草稿"; save.dataset.linkSave = "";
    const review = document.createElement("button"); review.type = "button"; review.textContent = "审核通过"; review.dataset.linkReview = "";
    const mockLabel = document.createElement("label"); mockLabel.textContent = "离线模拟回复 JSON（流程按步骤数组填写完整回复）";
    const mockReply = document.createElement("textarea"); mockReply.rows = 5; mockReply.value = "[]"; mockReply.dataset.linkMockReply = ""; mockLabel.append(mockReply);
    const varsLabel = document.createElement("label"); varsLabel.textContent = "离线模拟变量 JSON（可选）";
    const mockVariables = document.createElement("textarea"); mockVariables.rows = 3; mockVariables.value = "{}"; mockVariables.dataset.linkMockVariables = ""; varsLabel.append(mockVariables);
    const simulate = document.createElement("button"); simulate.type = "button"; simulate.textContent = "离线模拟"; simulate.dataset.linkSimulate = "";
    const status = addTextNode(editor, "output", ""); status.dataset.linkStatus = "";
    editor.append(feature, operation, phase, preview, add, list, actions, mockLabel, varsLabel, simulate);
    actions.append(save, review);
    feature.addEventListener("change", () => populateLinkOperations(editor));
    operation.addEventListener("change", () => renderSelectedLinkOperation(editor));
    add.addEventListener("click", () => {
      const selectedFeature = editor.state.features.find((item) => item.id === feature.value);
      const selectedOperation = editor.state.operations.find((item) => item.id === operation.value);
      try {
        if (!selectedFeature || !selectedOperation) throw new Error("请选择协议功能和具体操作");
        captureLinkStepEditors(editor);
        editor.state.steps.push(createProtocolLinkStep({ feature: selectedFeature, operation: selectedOperation, transport, phase: phase.value }));
        renderLinkSteps(editor);
      } catch (error) { status.textContent = error.message || String(error); }
    });
    save.addEventListener("click", () => saveProtocolLinkDraft(editor, title));
    review.addEventListener("click", () => reviewProtocolLinkDraft(editor));
    simulate.addEventListener("click", () => simulateProtocolLinkDraft(editor));
  }
  editor.state = { features: [], operations: [], steps: draft?.workflowSteps ? jsonCopy(draft.workflowSteps) : [], draft };
  renderLinkSteps(editor);
  editor.querySelector("[data-link-review]").hidden = !(draft?.protocolLinks?.length || draft?.reviewRequired);
  editor.querySelector("[data-link-simulate]").hidden = draft?.review?.status !== "confirmed" || Boolean(draft?.reviewRequired);
  if (!editor.parentElement) (dialog.querySelector(".case-dialog-scroll") || dialog).append(editor);
  editor.state.loadPromise = loadLinkFeatures(editor);
  return editor;
}

async function saveProtocolLinkDraft(editor, title) {
  const status = editor.querySelector("[data-link-status]");
  try {
    captureLinkStepEditors(editor);
    if (modelId === "__unassigned__") throw new Error("先选择已发布型号");
    const previous = editor.state.draft;
    let draft = createProtocolLinkedDraft({ modelId, transport, sourceCaseId: previous?.caseId, title: title || previous?.title || "协议关联用例", steps: editor.state.steps });
    if (previous?.protocolLinks?.length) {
      if (["adapterId", "protocolVersion", "protocolRevisionId", "sourceReference"].some((key) => draft[key] !== previous[key])) {
        throw new Error("关联协议版本已变化，请保存为新的草稿并重新审核旧用例");
      }
      draft = { ...previous, caseType: "workflow", workflowSteps: editor.state.steps,
        protocolLinks: editor.state.steps.map((step) => step.protocolLink), review: undefined,
        status: "draft", executable: false, passOnReceipt: false };
      draft.caseId = previous.caseId;
      delete draft.review;
      delete draft.reviewRequired;
      delete draft.blockedReason;
    }
    const current = await fetch("/api/generated-case-drafts").then(jsonResponse);
    const result = await fetch("/api/generated-case-drafts/save", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ revision: current.revision, draft }) }).then(jsonResponse);
    const saved = (result.drafts || []).find((item) => item.caseId === draft.caseId && item.modelId === modelId) || draft;
    editor.state.draft = saved;
    editor.state.steps = jsonCopy(saved.workflowSteps || []);
    editor.querySelector("[data-link-review]").hidden = false;
    status.textContent = "关联工作流草稿已保存，待审核且不可执行。";
    renderLinkSteps(editor);
    await load();
  } catch (error) { status.textContent = `保存失败：${error.message || error}`; }
}

async function reviewProtocolLinkDraft(editor) {
  const draft = editor.state.draft;
  const status = editor.querySelector("[data-link-status]");
  if (!draft) return;
  if (!window.confirm(`审核通过“${draft.title || draft.caseId}”？请确认每步回查和清理参数；审核只允许离线模拟，不会发送设备命令。`)) return;
  try {
    captureLinkStepEditors(editor);
    if (stableJson(editor.state.steps) !== stableJson(draft.workflowSteps || [])) throw new Error("参数已修改，请保存草稿后再审核");
    const current = await fetch("/api/generated-case-drafts").then(jsonResponse);
    const result = await fetch("/api/generated-case-drafts/review", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ revision: current.revision, modelId, caseId: draft.caseId }) }).then(jsonResponse);
    editor.state.draft = (result.drafts || []).find((item) => item.caseId === draft.caseId && item.modelId === modelId) || { ...draft, review: { status: "confirmed" } };
    editor.querySelector("[data-link-simulate]").hidden = false;
    status.textContent = "审核已记录；草稿仍不可执行，只能离线模拟。";
    await load();
  } catch (error) { status.textContent = `审核失败：${error.message || error}`; }
}

async function simulateProtocolLinkDraft(editor) {
  const draft = editor.state.draft;
  const status = editor.querySelector("[data-link-status]");
  if (!draft) return;
  try {
    captureLinkStepEditors(editor);
    if (stableJson(editor.state.steps) !== stableJson(draft.workflowSteps || [])) throw new Error("参数已修改，请保存草稿后再模拟");
    const mockReply = JSON.parse(editor.querySelector("[data-link-mock-reply]").value);
    const mockVariables = JSON.parse(editor.querySelector("[data-link-mock-variables]").value);
    if (!mockVariables || Array.isArray(mockVariables) || typeof mockVariables !== "object") throw new Error("模拟变量必须是 JSON 对象");
    const result = await fetch("/api/generated-case-drafts/simulate", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ modelId, caseId: draft.caseId, mockReply, mockVariables }) }).then(jsonResponse);
    status.textContent = `离线模拟 ${result.status || "完成"}：${result.reason || "结果已返回"}；未发送设备命令。`;
  } catch (error) { status.textContent = `离线模拟失败：${error.message || error}`; }
}

function openGeneratedDraftEditor(draft) {
  if (!draft || typeof draft !== "object") return;
  selectedGeneratedDraft = draft;
  byId("generatedCaseEditorTitle").textContent = draft.title || draft.caseId;
  byId("generatedCaseEditorIdentity").textContent = `${draft.transport.toUpperCase()} · 型号 ${draft.modelId || "待分配"} · ${draft.adapterId} v${draft.protocolVersion}`;
  byId("generatedCaseRawJson").textContent = JSON.stringify(draft, null, 2);
  const { review, reviewRequired, blockedReason, ...editable } = draft;
  byId("generatedCaseEditableJson").value = JSON.stringify(editable, null, 2);
  byId("generatedCaseEditorStatus").textContent = review?.status === "confirmed"
    ? "已审核草稿；保存修改会撤销审核。草稿仍不可执行。" : "可编辑草稿字段；保存后仍不可执行。";
  byId("generatedCaseEditorDialog").showModal();
  mountProtocolLinkEditor(byId("generatedCaseEditorDialog"), { draft, title: draft.title || draft.caseId });
}

function openEditor(item) {
  const selectedTransport = transport;
  if (item.kind === "builtin") {
    const draft = overrides.find((entry) => entry.transport === transport && entry.modelId === modelId && entry.caseId === item.id);
    const source = item.preset && typeof item.preset === "object" && !Array.isArray(item.preset) ? item.preset : null;
    const request = source ? cleanBuiltinPresetRequest(source) : null;
    const expected = {};
    for (const key of ["expectedCode", "expectedData", "expectedStatus", "expectedDataHex", "customExpectedData"]) {
      if (request && Object.hasOwn(request, key)) { expected[key] = request[key]; delete request[key]; }
    }
    if (selectedTransport === "ble") {
      if (!Object.hasOwn(expected, "expectedStatus")) expected.expectedStatus = "0x00";
      if (!Object.hasOwn(expected, "expectedDataHex")) expected.expectedDataHex = "";
    }
    if (request) for (const key of ["title", "category", "supportedModels", "requiredCapabilities", "dangerous", "internal", "defaultSelected", "offlineOnly"]) delete request[key];
    byId("builtinCaseDialogTitle").textContent = item.title;
    byId("builtinCaseIdentity").textContent = `${transport.toUpperCase()} · 型号 ${modelId} · ${item.id} · ${item.category}`;
    byId("builtinCaseRaw").textContent = JSON.stringify(item.raw, null, 2);
    byId("builtinCasePreset").textContent = JSON.stringify(item.preset, null, 2);
    byId("builtinCaseRaw").closest("details").open = true;
    byId("builtinCasePreset").closest("details").open = true;
    const canEdit = Boolean(source && request && Object.keys(request).length && Object.keys(expected).length);
    byId("builtinCaseRequest").value = canEdit ? JSON.stringify(draft?.request || request, null, 2) : "";
    byId("builtinCaseExpected").value = canEdit ? JSON.stringify(draft?.expected || expected, null, 2) : "";
    byId("builtinCaseRequest").disabled = !canEdit;
    byId("builtinCaseExpected").disabled = !canEdit;
    byId("builtinCaseSave").disabled = !canEdit;
    byId("builtinCaseExpectedLabel").textContent = selectedTransport === "ble"
      ? "预期结果（JSON；未单独定义项沿用 BLE 执行默认值）" : "预期结果（JSON）";
    byId("builtinCaseForm").dataset.caseId = item.id;
    byId("builtinCaseForm").dataset.modelId = modelId;
    byId("builtinCaseForm").dataset.transport = transport;
    byId("builtinCaseStatus").textContent = item.raw?.needsProtocolReview
      ? `协议收发已变更，需重新审核：${item.raw.blockedReason || "请关联并核对新操作"}`
      : !canEdit ? "缺少原始发送配置或预期，无法编辑。" : draft ? "待审核覆盖 · 不执行" : "当前内置配置";
    const linkEditor = mountProtocolLinkEditor(byId("builtinCaseDialog"), { title: item.title });
    linkEditor?.state.loadPromise.then(() => {
      const form = byId("builtinCaseForm");
      if (form.dataset.caseId !== item.id || form.dataset.modelId !== modelId || form.dataset.transport !== transport) return;
      const currentOperation = operationForBuiltinCase(linkEditor.state.features, item.id);
      if (!currentOperation) return;
      byId("builtinCaseDialogTitle").textContent = currentOperation.label || item.title;
      byId("builtinCaseRequest").value = JSON.stringify(currentOperation.request, null, 2);
      byId("builtinCaseExpected").value = JSON.stringify(currentOperation.expectedResponse, null, 2);
      byId("builtinCaseRequest").disabled = false;
      byId("builtinCaseExpected").disabled = false;
      byId("builtinCaseSave").disabled = false;
      byId("builtinCaseStatus").textContent = "已载入当前型号已生效协议的原始收发数据；保存为待审核覆盖草稿。";
    });
    byId("builtinCaseDialog").showModal();
    return;
  }
  const dialog = byId(selectedTransport === "ble" ? "bleCustomCaseDialog" : "mqttCustomCaseDialog");
  if (item.kind === "generated") {
    if (! ["mqtt", "ble"].includes(selectedTransport)) {
      openGeneratedDraftEditor(item.raw);
      return;
    }
    const modelField = dialog.querySelector("[data-generated-model-select]");
    if (modelField && modelId !== "__unassigned__") modelField.value = modelId;
    dialog.querySelector("[data-generated-case-draft-panel]").open = true;
    mountProtocolLinkEditor(dialog, { draft: item.raw, title: item.title });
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
    mountWhenDialogOpens(byId(selectedTransport === "ble" ? "bleCustomCaseDialog" : "mqttCustomCaseDialog"), item.title);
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
  const categoryFor = (item) => {
    const category = String(item.category || "");
    const text = `${category} ${item.title || ""} ${item.id || ""}`;
    if (/配置设置|配置修改/.test(category)) return "配置修改";
    if (/配置查询/.test(category)) return "配置查询";
    if (/权限|密码|白名单|指纹|卡片|permission|credential/i.test(text)) return "权限管理";
    if (category && !["未分类", "待分类", "自定义协议"].includes(category)) return category;
    if (/(配置|getconfig|config)/i.test(text) && /(查询|读取|获取|回查|read|query)/i.test(text)) return "配置查询";
    if (/(配置|setconfig|config)/i.test(text) && /(修改|设置|写入|write|set)/i.test(text)) return "配置修改";
    if (/开锁|关锁|重启|控制|control|unlock|lock/i.test(text)) return "远程控制";
    if (/升级|固件|firmware|upgrade/i.test(text)) return "固件升级";
    return "其他";
  };
  const categoryOrder = ["配置查询", "配置修改", "权限管理"];
  const filtered = rows.filter((row) => !query || `${row.title} ${row.detail} ${row.id}`.toLocaleLowerCase().includes(query))
    .map((row, index) => ({ ...row, displayCategory: categoryFor(row), originalIndex: index }))
    .sort((left, right) => {
      const a = categoryOrder.indexOf(left.displayCategory), b = categoryOrder.indexOf(right.displayCategory);
      return (a < 0 ? categoryOrder.length : a) - (b < 0 ? categoryOrder.length : b) || left.originalIndex - right.originalIndex;
    });
  const pageCount = Math.max(1, Math.ceil(filtered.length / pageSize));
  page = Math.min(page, pageCount);
  const visible = filtered.slice((page - 1) * pageSize, page * pageSize);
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
    kindCell.textContent = item.displayCategory;
    const status = document.createElement("span");
    status.className = "management-status";
    status.textContent = item.status;
    const action = document.createElement("button");
    action.type = "button";
    action.textContent = "查看 / 编辑";
    action.setAttribute("aria-label", `查看或编辑 ${item.title}`);
    action.addEventListener("click", () => openEditor(item));
    row.append(info, kindCell, status, action);
    root.append(row);
  }
  if (!visible.length) {
    const empty = document.createElement("p");
    empty.className = "management-empty";
    empty.textContent = rows.length ? "没有符合筛选条件的用例。"
      : modelId === "__unassigned__" ? "没有待分配的旧用例或协议草稿。请选择型号查看对应用例。" : "暂无用例。";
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

function renderModelTree() {
  const root = byId("caseManagementProtocolTree");
  root.replaceChildren();
  for (const name of protocolTypes) {
    const branch = document.createElement("div");
    branch.className = "case-tree-branch";
    const parent = document.createElement("button");
    parent.type = "button";
    parent.className = "case-tree-parent";
    parent.textContent = protocolLabels[name] || name.toUpperCase();
    parent.classList.toggle("active", transport === name);
    parent.setAttribute("aria-pressed", String(transport === name));
    const expanded = !collapsedProtocolBranches.has(name);
    parent.setAttribute("aria-expanded", String(expanded));
    const models = document.createElement("div");
    models.className = "case-tree-children";
    models.hidden = !expanded;
    parent.addEventListener("click", () => {
      if (collapsedProtocolBranches.has(name)) collapsedProtocolBranches.delete(name);
      else collapsedProtocolBranches.add(name);
      const isExpanded = !collapsedProtocolBranches.has(name);
      parent.setAttribute("aria-expanded", String(isExpanded));
      models.hidden = !isExpanded;
    });
    const scopedProfiles = profiles.filter((profile) => effectiveProtocolTypes(profile, protocolCatalog?.catalog || {}).includes(name));
    if (!scopedProfiles.length) {
      const empty = document.createElement("span");
      empty.className = "case-tree-empty";
      empty.textContent = "暂无已发布型号";
      models.append(empty);
    }
    for (const profile of [...scopedProfiles].sort((a, b) => (a.displayName || a.modelId).localeCompare(b.displayName || b.modelId, "zh-CN", { numeric: true }))) {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "case-model-button";
      button.textContent = profile.displayName || profile.modelId;
      button.setAttribute("aria-label", `型号 ${profile.displayName || profile.modelId}（ID ${profile.modelId}）`);
      button.classList.toggle("active", transport === name && modelId === profile.modelId);
      button.setAttribute("aria-pressed", String(transport === name && modelId === profile.modelId));
      button.addEventListener("click", () => selectModel(name, profile.modelId));
      models.append(button);
    }
    branch.append(parent, models);
    root.append(branch);
  }
  const pending = byId("caseManagementUnassigned");
  pending.classList.toggle("active", modelId === "__unassigned__");
  pending.setAttribute("aria-pressed", String(modelId === "__unassigned__"));
}

function updateModelTreeState() {
  renderModelTree();
  const add = byId("caseManagementAdd");
  const editableProtocol = ["mqtt", "ble"].includes(transport);
  add.disabled = !editableProtocol;
  add.textContent = editableProtocol ? `新增 ${transport.toUpperCase()} 用例` : "仅显示协议草稿";
}

function sameProtocolReference(left, right) {
  return Boolean(left && right && left.kind === right.kind && left.transport === right.transport
    && left.adapterId === right.adapterId && left.version === right.version);
}

function renderBoundProtocolOptions() {
  const select = byId("caseManagementGenerateProtocol");
  const previous = select.value;
  select.replaceChildren();
  const bindings = protocolCatalog?.catalog?.bindings || [];
  const published = protocolCatalog?.catalog?.published || [];
  const choices = bindings.filter((binding) => binding.modelId === modelId && binding.reference?.kind === "published" && binding.reference?.transport === transport)
    .filter((binding) => published.some((item) => sameProtocolReference(binding.reference, {
      kind: "published", transport: item.transport, adapterId: item.adapterId, version: item.version,
    })));
  if (!choices.length) {
    select.add(new Option(modelId === "__unassigned__" ? "先选择已发布型号" : "该型号没有已绑定的已发布协议", ""));
    select.disabled = true;
    byId("caseManagementGenerate").disabled = true;
    byId("caseManagementGenerateStatus").textContent = modelId === "__unassigned__"
      ? "先选择已发布型号，再生成协议用例草稿。" : "该型号尚未绑定已发布协议；不能从其他型号或未绑定协议生成。";
    return;
  }
  select.add(new Option("选择已绑定协议版本", ""));
  for (const binding of choices) {
    const ref = binding.reference;
    const publishedItem = published.find((item) => sameProtocolReference(ref, {
      kind: "published", transport: item.transport, adapterId: item.adapterId, version: item.version,
    }));
    const label = publishedItem?.metadata?.displayName || ref.adapterId;
    select.add(new Option(`${label} · ${ref.transport.toUpperCase()} v${ref.version}`, JSON.stringify(ref)));
  }
  select.disabled = false;
  if ([...select.options].some((option) => option.value === previous)) select.value = previous;
  byId("caseManagementGenerate").disabled = !select.value;
  byId("caseManagementGenerateStatus").textContent = `仅为型号 ${modelId} 使用其已绑定协议生成离线草稿；草稿不可执行。`;
}

function selectModel(protocol, selectedModelId) {
  transport = protocol;
  modelId = selectedModelId;
  collapsedProtocolBranches.delete(protocol);
  page = 1;
  updateModelTreeState();
  load();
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
    const catalogPayload = await fetch("/api/protocol-catalog").then(jsonResponse).catch(() => ({ builtins: [], catalog: { drafts: [], published: [], protocolTypes: [] } }));
    protocolCatalog = catalogPayload;
    protocolLabels = { mqtt: "MQTT", ble: "BLE" };
    const configuredTypes = catalogPayload.catalog?.protocolTypes || [];
    const protocolNames = [
      ...configuredTypes.map((item) => [item.id, item.displayName]),
      ...(catalogPayload.builtins || []).map((item) => [item.transport, item.displayName]),
      ...(catalogPayload.catalog?.drafts || []).map((item) => [item.fields?.transport, item.fields?.transport]),
      ...(catalogPayload.catalog?.published || []).map((item) => [item.transport, item.metadata?.displayName]),
    ];
    for (const [rawName, label] of protocolNames) {
      const name = String(rawName || "").trim().toLowerCase();
      if (!name) continue;
      protocolLabels[name] ||= label || name.toUpperCase();
    }
    protocolTypes = [...new Set(["mqtt", "ble", ...protocolNames.map(([name]) => String(name || "").trim().toLowerCase()).filter(Boolean)])];
    if (modelId !== "__unassigned__" && !profiles.some((profile) => profile.modelId === modelId)) modelId = profiles[0]?.modelId || "__unassigned__";
    const treeSelection = `${transport}:${modelId}`;
    if (treeSelection !== previousTreeSelection && modelId !== "__unassigned__") collapsedProtocolBranches.delete(transport);
    previousTreeSelection = treeSelection;
    updateModelTreeState();
    renderBoundProtocolOptions();
    const [presets, custom, generated, overridePayload] = await Promise.all([
      ["mqtt", "ble"].includes(selected)
        ? fetch(selected === "ble" && modelId !== "__unassigned__" ? `/api/ble/presets?modelId=${encodeURIComponent(modelId)}`
          : selected === "ble" ? "/api/ble/presets"
            : modelId !== "__unassigned__" ? `/api/presets?modelId=${encodeURIComponent(modelId)}` : "/api/presets").then(jsonResponse)
        : Promise.resolve({ cases: [], presets: {} }),
      ["mqtt", "ble"].includes(selected) ? fetch("/api/custom-cases/load", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ protocol: selected }),
      }).then(jsonResponse) : Promise.resolve({ catalog: { cases: [] } }),
      fetch("/api/generated-case-drafts").then(jsonResponse),
      fetch("/api/builtin-case-overrides").then(jsonResponse),
    ]);
    if (version !== loadVersion) return;
    overrides = overridePayload.drafts || [];
    const hidden = custom.catalog?.hiddenCaseIds || [];
    const builtin = (modelId === "__unassigned__" || !["mqtt", "ble"].includes(selected) ? [] : presets.cases || []).filter((item) =>
      (!Array.isArray(item.supportedModels) || !item.supportedModels.length || item.supportedModels.includes(modelId))
      && (selected === "ble" || ["001", "002"].includes(modelId))).map((item) => ({
      id: item.id, title: item.title || item.id, category: item.category || "未分类", detail: `${item.cmd || item.command || item.id} · 内置`,
      kind: "builtin", preset: presets.presets?.[item.id], raw: item, status: item.needsProtocolReview
        ? `需重新审核 · ${item.blockedReason || "协议收发变化"}`
        : overrides.some((entry) => entry.transport === selected && entry.modelId === modelId && entry.caseId === item.id)
          ? "待审核覆盖" : isCaseHidden(hidden, modelId, item.id) ? "已隐藏" : "已收录",
    }));
    const manual = (custom.catalog?.cases || []).filter((item) => modelId === "__unassigned__" ? !item.modelId : item.modelId === modelId).map((item) => ({
      id: item.id, title: item.title || item.id, category: item.category || "自定义", detail: `${manualCommand(item, selected)} · 手动`,
      kind: "custom", status: isCaseHidden(hidden, modelId, item.id) ? "已隐藏" : "已收录",
    }));
    const drafts = (generated.drafts || []).filter((item) => String(item.transport || "").toLowerCase() === selected && (modelId === "__unassigned__" ? !item.modelId : item.modelId === modelId)).map((item) => ({
      id: item.caseId, title: item.title || item.caseId, category: item.category || "待分类", detail: `${item.adapterId || "待确认协议"} · ${item.protocolVersion || "未知版本"}`,
      kind: "generated", raw: item, status: item.reviewRequired ? `需重新审核 · ${item.blockedReason || "协议收发已变更"}`
        : item.review?.status === "confirmed" ? "已审核 · 离线模拟" : "待审核 · 不可执行",
    }));
    rows = [...drafts, ...manual, ...builtin];
    status.textContent = "";
    render();
  } catch (error) {
    if (version === loadVersion) status.textContent = `用例目录加载失败：${error.message || error}`;
  }
}

function setTransport(value) {
  transport = value;
  if (!profiles.some((profile) => profile.modelId === modelId)) modelId = profiles[0]?.modelId || "__unassigned__";
  updateModelTreeState();
  page = 1;
  load();
}

byId("caseManagementUnassigned").addEventListener("click", () => selectModel(transport, "__unassigned__"));
byId("caseManagementAdd").addEventListener("click", () => window.dispatchEvent(new CustomEvent("platform-case-management-create", { detail: { transport, modelId: modelId === "__unassigned__" ? "" : modelId } })));
byId("caseManagementRefresh").addEventListener("click", load);
byId("caseManagementGenerateProtocol").addEventListener("change", (event) => {
  byId("caseManagementGenerate").disabled = !event.target.value || modelId === "__unassigned__";
});
byId("caseManagementGenerate").addEventListener("click", async () => {
  const status = byId("caseManagementGenerateStatus");
  const button = byId("caseManagementGenerate");
  const targetModelId = modelId;
  button.disabled = true;
  try {
    if (targetModelId === "__unassigned__") throw new Error("请先选择已发布型号");
    const reference = JSON.parse(byId("caseManagementGenerateProtocol").value || "null");
    if (!reference) throw new Error("请选择此型号已绑定的协议版本");
    const [profilePayload, catalogPayload, draftsPayload] = await Promise.all([
      fetch("/api/device-profiles").then(jsonResponse),
      fetch("/api/protocol-catalog").then(jsonResponse),
      fetch("/api/generated-case-drafts").then(jsonResponse),
    ]);
    const profile = (profilePayload.profiles || []).find((item) => item.modelId === targetModelId && item.lifecycleStatus === "published");
    const catalog = catalogPayload.catalog || {};
    const stillBound = reference.transport === transport && (catalog.bindings || []).some((item) => item.modelId === targetModelId && sameProtocolReference(item.reference, reference));
    const stillPublished = (catalog.published || []).some((item) => sameProtocolReference(reference, {
      kind: "published", transport: item.transport, adapterId: item.adapterId, version: item.version,
    }));
    if (!profile) throw new Error("型号已不再是已发布状态，请刷新型号目录");
    if (!stillBound || !stillPublished) throw new Error("型号与协议绑定已变化，请刷新后重新选择");
    status.textContent = `正在为型号 ${targetModelId} 生成离线草稿…`;
    const response = await fetch("/api/generated-case-drafts/generate", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ reference, modelId: targetModelId, revision: draftsPayload.revision }),
    }).then(jsonResponse);
    const count = response.generatedCount;
    await load();
    status.textContent = `已为型号 ${targetModelId} 生成待审核草稿${Number.isFinite(count) ? `（新增 ${count} 条）` : ""}；草稿不可执行。`;
  } catch (error) {
    status.textContent = `生成失败：${error.message || error}`;
  } finally {
    button.disabled = !byId("caseManagementGenerateProtocol").value || modelId === "__unassigned__";
  }
});
byId("caseManagementSearch").addEventListener("input", () => { page = 1; render(); });
byId("caseManagementPageSize").addEventListener("change", (event) => {
  const value = Number(event.target.value);
  pageSize = [5, 10, 20, 100].includes(value) ? value : PAGE_SIZE;
  page = 1;
  render();
});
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
byId("generatedCaseEditorClose").addEventListener("click", () => byId("generatedCaseEditorDialog").close());
byId("generatedCaseEditorCancel").addEventListener("click", () => byId("generatedCaseEditorDialog").close());
byId("generatedCaseEditorForm").addEventListener("submit", async (event) => {
  event.preventDefault();
  const status = byId("generatedCaseEditorStatus");
  const button = byId("generatedCaseEditorSave");
  if (!selectedGeneratedDraft) return;
  button.disabled = true;
  try {
    const draft = JSON.parse(byId("generatedCaseEditableJson").value);
    if (!draft || Array.isArray(draft) || typeof draft !== "object") throw new Error("草稿必须是 JSON 对象");
    for (const key of GENERATED_DRAFT_IDENTITY) {
      if (stableJson(draft[key]) !== stableJson(selectedGeneratedDraft[key])) throw new Error(`不可修改草稿身份字段：${key}`);
    }
    for (const key of ["review", "reviewer", "reviewedAt", "reviewedBy", "reviewStatus", "reviewRequired", "blockedReason"]) delete draft[key];
    draft.status = "draft";
    draft.executable = false;
    draft.passOnReceipt = false;
    const current = await fetch("/api/generated-case-drafts").then(jsonResponse);
    const latest = (current.drafts || []).find((item) => item.caseId === selectedGeneratedDraft.caseId
      && item.modelId === selectedGeneratedDraft.modelId);
    if (!latest || stableJson(draftContent(latest)) !== stableJson(draftContent(selectedGeneratedDraft))) {
      throw new Error("草稿已被其他页面修改，请刷新列表后重试");
    }
    const saved = await fetch("/api/generated-case-drafts/save", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ revision: current.revision, draft }),
    }).then(jsonResponse);
    const persisted = (saved.drafts || []).find((item) => item.caseId === draft.caseId && item.modelId === draft.modelId) || { ...draft };
    selectedGeneratedDraft = persisted;
    byId("generatedCaseRawJson").textContent = JSON.stringify(persisted, null, 2);
    const { review, ...editable } = persisted;
    byId("generatedCaseEditableJson").value = JSON.stringify(editable, null, 2);
    status.textContent = "草稿已保存；审核状态已撤销，仍不可执行。";
    await load();
  } catch (error) {
    status.textContent = `保存失败：${error.message || error}`;
  } finally { button.disabled = false; }
});

export { mountProtocolLinkEditor };
