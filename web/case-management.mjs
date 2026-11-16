import { groupManagementRows, protocolCaseCategory, caseFeatureCategory, caseOutcome, compareCases, caseDangerous } from "./management-categories.mjs";
import { catalogFetch } from "./catalog-fetch.mjs";
import { createDangerousSaveQueue } from "./dangerous-save-queue.mjs";
import { isCaseHidden } from "./case-ownership.mjs";
import { isRecycled, recycleButton } from "./catalog-recycle.mjs";
import { effectiveProtocolTypes } from "./model-protocol-domain.mjs";
import { createProtocolLinkStep, createProtocolLinkedDraft, operationForBuiltinCase, protocolOperations } from "./case-protocol-links.mjs";
import { createSearchableSelect } from "./searchable-protocol-select.mjs";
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
let generatedDrafts = [];
let generatedRevision = 0;
let reviewChecks = [];
let dangerousCases = {};
const dangerQueue = createDangerousSaveQueue({
  load: () => fetch('/api/generated-case-drafts').then(jsonResponse),
  save: body => fetch('/api/generated-case-drafts/mark-dangerous', {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
  }).then(jsonResponse),
  changed(flags, pending, revision) {
    dangerousCases = flags;
    generatedRevision = Math.max(generatedRevision, revision);
    for (const input of document.querySelectorAll('[data-danger-key]')) {
      const key = input.getAttribute('data-danger-key');
      input.checked = flags[key] ?? input.getAttribute('data-danger-default') === 'true';
      input.setAttribute('aria-busy', String(pending.has(key)));
      input.title = pending.has(key) ? '正在保存，以最后一次选择为准' : '';
    }
  },
  settled(errors) {
    byId('caseManagementStatus').textContent = errors.length
      ? `部分危险标记未保存，显示上次确认状态：${errors.join('；')}` : '危险标记已保存。';
    window.dispatchEvent(new CustomEvent('generated-cases-changed'));
  },
});
let batchCandidates = [];
let selectedGeneratedDraft = null;
const PAGE_SIZE = 20;
let pageSize = PAGE_SIZE;
const GENERATED_DRAFT_IDENTITY = ["caseId", "sourceCaseId", "transport", "adapterId", "protocolVersion", "protocolRevisionId", "sourceReference", "caseType", "modelId"];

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

function mountWhenDialogOpens(dialog, title, attempts = 40, options = {}) {
  if (dialog?.open) return mountProtocolLinkEditor(dialog, { ...options, title });
  if (attempts > 0) setTimeout(() => mountWhenDialogOpens(dialog, title, attempts - 1, options), 25);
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
    if (!step.protocolLink) {
      addTextNode(card, "strong", `${index + 1}. ${step.label || "未命名步骤"} · ${step.phase || "main"}`);
      addTextNode(card, "small", "待关联：没有显式 protocolLink；未按名称推测协议操作。");
      list.append(card);
      return;
    }
    const phaseLabel = step.phase === "cleanup" ? "清理" : step.role === "readback" ? "回查" : "主步骤";
    addTextNode(card, "strong", `${index + 1}. ${step.label || "未命名步骤"} · ${phaseLabel}`);
    const feature = editor.state.features.find((item) => item.id === step.protocolLink.featureId);
    const source = step.protocolLink.source || {};
    const protocolName = source.kind === "builtin" ? "海外锁内置协议"
      : (protocolCatalog?.catalog?.published || []).find((item) => item.adapterId === source.adapterId
        && item.transport === editor.state.transport && item.version === source.version)?.metadata?.displayName || "已发布协议";
    const originalSnapshot = step.protocolLink.protocolSnapshot || {};
    const topics = [originalSnapshot.requestTopic && `请求 ${originalSnapshot.requestTopic}`, originalSnapshot.responseTopic && `响应 ${originalSnapshot.responseTopic}`].filter(Boolean).join(" · ");
    addTextNode(card, "small", `${protocolName} · ${feature?.label || "已关联功能"} · ${step.label}${topics ? ` · ${topics}` : ""}`);
    const identity = document.createElement("div"); identity.className = "protocol-link-step-identity";
    const operationSelect = document.createElement("select"); operationSelect.dataset.linkStepOperation = "";
    operationSelect.setAttribute("aria-label", `步骤 ${index + 1} 协议操作`);
    const candidates = editor.state.features.flatMap((candidateFeature) => {
      const candidateSource = candidateFeature.source || {};
      const sameProtocol = candidateFeature.transport === step.protocolLink.transport
        && ["kind", "adapterId", "version", "revisionId", "protocolRevisionId", "sourceReference"]
          .every((key) => (candidateSource[key] || "") === (source[key] || ""));
      return sameProtocol ? protocolOperations(candidateFeature).flatMap((candidate) => {
        try {
          createProtocolLinkStep({ feature: candidateFeature, operation: candidate, transport: editor.state.transport });
          return [{ feature: candidateFeature, operation: candidate }];
        } catch { return []; }
      }) : [];
    });
    const matchingCandidate = candidates.find(({ feature: item, operation }) => item.id === step.protocolLink.featureId
      && operation.id === step.protocolLink.operationId);
    if (!matchingCandidate) {
      const unavailable = new Option(`当前关联需重新关联：${feature?.label || step.label || step.protocolLink.operationId}`, "");
      unavailable.disabled = true;
      operationSelect.add(unavailable);
    }
    for (const candidate of candidates) {
      const key = JSON.stringify([candidate.feature.id, candidate.operation.id]);
      operationSelect.add(new Option(`${candidate.feature.label || candidate.feature.id} · ${candidate.operation.label || candidate.operation.id}`, key));
    }
    if (matchingCandidate) operationSelect.value = JSON.stringify([matchingCandidate.feature.id, matchingCandidate.operation.id]);
    else operationSelect.value = "";
    operationSelect.disabled = !editor.state.featuresLoaded;
    const operationPicker = createSearchableSelect(operationSelect, { label: `步骤 ${index + 1} 协议操作`,
      onChange: () => list.children[index]?.querySelector("[data-search-select-toggle]")?.focus() });
    operationSelect.addEventListener("change", () => {
      try {
        captureLinkStepEditors(editor, index);
        const [featureId, operationId] = JSON.parse(operationSelect.value);
        const selectedFeature = editor.state.features.find((item) => item.id === featureId);
        const operation = selectedFeature && protocolOperations(selectedFeature).find((item) => item.id === operationId);
        if (!selectedFeature || !operation) throw new Error("所选操作不在当前型号已生效目录中");
        const phaseValue = phase.value;
        const replacement = createProtocolLinkStep({ feature: selectedFeature, operation, transport: editor.state.transport,
          phase: phaseValue === "cleanup" ? "cleanup" : "main" });
        if (phaseValue === "readback") replacement.role = "readback";
        else if (!operation.role) delete replacement.role;
        editor.state.steps[index] = replacement;
        renderLinkSteps(editor);
      } catch (error) {
        operationSelect.value = matchingCandidate ? JSON.stringify([step.protocolLink.featureId, step.protocolLink.operationId]) : "";
        editor.querySelector("[data-link-status]").textContent = `切换协议操作失败：${error.message || error}`;
      }
    });
    const phase = document.createElement("select"); phase.dataset.linkStepPhase = "";
    phase.setAttribute("aria-label", `步骤 ${index + 1} 阶段`);
    for (const [text, value] of [["主步骤", "main"], ["回查", "readback"], ["清理", "cleanup"]]) phase.add(new Option(text, value));
    phase.value = step.phase === "cleanup" ? "cleanup" : step.role === "readback" ? "readback" : "main";
    const requestLabel = document.createElement("label"); requestLabel.textContent = "实际发送 JSON";
    const request = document.createElement("textarea"); request.rows = 5; request.spellcheck = false;
    request.dataset.linkStepRequest = ""; request.setAttribute("aria-label", `步骤 ${index + 1} 实际发送 JSON`);
    request.value = JSON.stringify(step.request, null, 2); requestLabel.append(request);
    const expectedLabel = document.createElement("label"); expectedLabel.textContent = "预期返回 JSON";
    const expected = document.createElement("textarea"); expected.rows = 5; expected.spellcheck = false;
    expected.dataset.linkStepExpected = ""; expected.setAttribute("aria-label", `步骤 ${index + 1} 预期返回 JSON`);
    expected.value = JSON.stringify(step.expectedResponse, null, 2); expectedLabel.append(expected);
    identity.append(operationPicker.element, phase);
    const snapshot = document.createElement("details");
    addTextNode(snapshot, "summary", "查看已发布协议原始收发快照");
    addTextNode(snapshot, "pre", JSON.stringify({ featureId: step.protocolLink.featureId, operationId: step.protocolLink.operationId,
      revisionId: step.protocolLink.revisionId, source, protocolSnapshot: step.protocolLink.protocolSnapshot }, null, 2));
    card.append(identity, requestLabel, expectedLabel, snapshot);
    const controls = document.createElement("div"); controls.className = "protocol-link-step-controls";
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
      controls.append(move);
    }
    const remove = document.createElement("button");
    remove.type = "button";
    remove.textContent = "移除步骤";
    remove.addEventListener("click", () => {
      try { captureLinkStepEditors(editor); }
      catch (error) { editor.querySelector("[data-link-status]").textContent = `请先修正步骤参数：${error.message || error}`; return; }
      editor.state.steps.splice(index, 1); renderLinkSteps(editor);
    });
    controls.append(remove); card.append(controls);
    list.append(card);
  });
  syncBuiltinSave(editor);
}

function syncBuiltinSave(editor, statusText) {
  const state = editor.state;
  if (!state?.builtinCase) return;
  const form = byId("builtinCaseForm");
  if (form.dataset.caseId !== state.builtinCase.id || form.dataset.modelId !== state.modelId || form.dataset.transport !== state.transport) return;
  if (statusText !== undefined) {
    state.builtinCase.statusText = statusText;
    byId("builtinCaseStatus").textContent = statusText;
    byId("builtinCaseStatus").hidden = !statusText;
  }
  const main = state.steps.some((step) => step.phase === "main" && step.protocolLink && step.request && step.expectedResponse);
  byId("builtinCaseSave").disabled = !main || state.hasUnlinkedSteps;
}

function captureLinkStepEditors(editor, skipIndex = -1) {
  if (editor.state.hasUnlinkedSteps) throw new Error("流程含未关联步骤；保留原步骤并待明确关联，不会按名称猜测");
  const requests = [...editor.querySelectorAll("[data-link-step-request]")];
  const expectedFields = [...editor.querySelectorAll("[data-link-step-expected]")];
  const phases = [...editor.querySelectorAll("[data-link-step-phase]")];
  const operationSelects = [...editor.querySelectorAll("[data-link-step-operation]")];
  if ([requests, expectedFields, operationSelects, phases].some((fields) => fields.length !== editor.state.steps.length)) throw new Error("步骤列表已变化，请重新检查");
  editor.state.steps.forEach((step, index) => {
    if (index === skipIndex) return;
    const request = JSON.parse(requests[index].value);
    const expectedResponse = JSON.parse(expectedFields[index].value);
    if (!request || Array.isArray(request) || typeof request !== "object"
        || !expectedResponse || Array.isArray(expectedResponse) || typeof expectedResponse !== "object") {
      throw new Error(`步骤 ${index + 1} 的实际发送和预期返回都必须是 JSON 对象`);
    }
    const expectedStatus = expectedResponse[editor.state.transport === "ble" ? "statusHex" : "code"];
    const validStatus = editor.state.transport === "ble" ? /^0x[\da-f]{2}$/i.test(String(expectedStatus || "")) : /^\d{6}$/.test(String(expectedStatus || ""));
    if (!validStatus) throw new Error(`步骤 ${index + 1} 必须有明确格式的预期 code（六位）或 statusHex（0xNN）`);
    step.phase = phases[index].value === "cleanup" ? "cleanup" : "main";
    if (phases[index].value === "readback") step.role = "readback";
    else if (step.role === "readback") delete step.role;
    step.request = request;
    step.expectedResponse = expectedResponse;
    step.expectedStatus = expectedStatus;
  });
}

async function loadLinkFeatures(editor) {
  const state = editor.state;
  const { modelId: targetModel, transport: targetTransport } = state;
  const current = () => editor.state === state;
  const featureSelect = editor.querySelector("[data-link-feature]");
  featureSelect.replaceChildren(new Option("正在读取已生效协议…", ""));
  featureSelect.disabled = true;
  editor.state.featurePicker?.sync();
  editor.state.operationPicker?.sync();
  populateLinkOperations(editor);
  editor.querySelector("[data-builtin-link-summary]").textContent = "";
  editor.querySelector("[data-link-receive]").hidden = true;
  editor.querySelector("[data-link-status]").textContent = "正在读取当前型号的已生效协议…";
  try {
    const payload = await fetch("/api/protocol-catalog/operations", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ modelId: targetModel, transport: targetTransport }) }).then(jsonResponse);
    if (!current()) return;
    editor.state.features = (payload.features || []).filter((feature) => feature.definition?.supportStatus === "supported")
      .map((feature) => ({ ...feature, transport: targetTransport }));
    state.featuresLoaded = true;
    featureSelect.disabled = false;
    featureSelect.replaceChildren(new Option(editor.state.features.length ? "选择已发布协议功能" : "没有已确认支持的操作", ""));
    for (const feature of editor.state.features) featureSelect.add(new Option(feature.label || feature.id, feature.id));
    editor.state.featurePicker?.sync();
    populateLinkOperations(editor);
    renderLinkSteps(editor);
    editor.querySelector("[data-link-status]").textContent = "";
    if (state.builtinCase) {
      const status = byId("builtinCaseStatus");
      if (status.dataset.caseId === state.builtinCase.id && status.dataset.modelId === targetModel
          && status.dataset.transport === targetTransport) {
        status.textContent = state.builtinCase.statusText || "";
        status.hidden = !status.textContent;
      }
      const savedOverride = state.draft?.sourceCaseId === state.builtinCase.id ? state.draft : null;
      const caseFlow = payload.caseFlows?.[state.builtinCase.id];
      const match = operationForBuiltinCase(editor.state.features, state.builtinCase.id, state.builtinCase.requiredCapabilities || []);
      state.builtinMatch = match;
      if (savedOverride) {
        editor.querySelector("[data-builtin-link-summary]").textContent = `${targetTransport.toUpperCase()} · 型号 ${targetModel} · 已加载此内置用例的关联草稿，共 ${state.steps.length} 步；保留全部已保存参数与协议快照。`;
        editor.querySelector("[data-link-add-details]").open = false;
        editor.querySelector("[data-link-status]").textContent = savedOverride.reviewRequired
          ? `需重新审核：${savedOverride.blockedReason || "协议收发已变化"}` : "关联草稿已加载；保存后待审核且不可执行。";
      } else if (Array.isArray(caseFlow?.steps) && (caseFlow.steps.length || caseFlow.pendingFields?.length)) {
        const unmatched = [];
        state.steps = [];
        for (const [index, descriptor] of caseFlow.steps.entries()) {
          const operationMatch = operationForBuiltinCase(editor.state.features, descriptor.operationId, descriptor.requiredCapabilities || []);
          if (!operationMatch) { unmatched.push(descriptor.operationId || `第 ${index + 1} 步`); continue; }
          if (!descriptor.request || Array.isArray(descriptor.request) || typeof descriptor.request !== "object"
              || !descriptor.expectedResponse || Array.isArray(descriptor.expectedResponse) || typeof descriptor.expectedResponse !== "object") {
            unmatched.push(descriptor.label || `第 ${index + 1} 步参数待确认`); continue;
          }
          const step = createProtocolLinkStep({ feature: operationMatch.feature, operation: operationMatch.operation,
            transport: targetTransport, phase: descriptor.phase === "cleanup" ? "cleanup" : "main", label: descriptor.label || operationMatch.operation.label });
          step.request = jsonCopy(descriptor.request);
          step.expectedResponse = jsonCopy(descriptor.expectedResponse);
          step.expectedStatus = step.expectedResponse[targetTransport === "ble" ? "statusHex" : "code"];
          if (descriptor.role === "readback") step.role = "readback";
          else if (!descriptor.role) delete step.role;
          state.steps.push(step);
        }
        state.hasUnlinkedSteps = unmatched.length > 0 || caseFlow.pendingFields?.length > 0;
        editor.querySelector("[data-link-add-details]").open = state.hasUnlinkedSteps;
        editor.querySelector("[data-link-status]").textContent = state.hasUnlinkedSteps
          ? `流程模板含待确认内容，不能保存为完整关联：${[...unmatched, ...(caseFlow.pendingFields || [])].join("、") || "存在未完成字段"}`
          : `已加载 ${state.steps.length} 个明确流程步骤；请检查全部发送和预期参数。`;
        renderLinkSteps(editor);
      }
      if (!match) {
        if (!savedOverride && !caseFlow?.steps?.length) {
          editor.querySelector("[data-link-add-details]").open = true;
          editor.querySelector("[data-builtin-link-summary]").textContent = `${targetTransport.toUpperCase()} · 型号 ${targetModel} · 原内置来源：海外锁 ${targetTransport.toUpperCase()} 内置协议；当前协议操作待关联。`;
          editor.querySelector("[data-link-status]").textContent = "没有唯一匹配的稳定操作编号；未猜测功能或收发参数。";
        }
      } else {
        const { feature, operation } = match;
        if (byId("builtinCaseForm").dataset.caseId === state.builtinCase.id
            && byId("builtinCaseForm").dataset.modelId === targetModel
            && byId("builtinCaseForm").dataset.transport === targetTransport) {
          byId("builtinCaseDialogTitle").textContent = operation.label || state.builtinCase.title;
        }
        featureSelect.value = feature.id;
        populateLinkOperations(editor);
        editor.querySelector("[data-link-operation]").value = operation.id;
        renderSelectedLinkOperation(editor);
        const request = operation.request;
        const responseTopic = operation.responseTopic || feature.definition?.responseTopic || "";
        const requestTopic = operation.requestTopic || feature.definition?.requestTopic || "";
        const protocolName = feature.source?.kind === "builtin"
          ? (protocolCatalog?.builtins || []).find((item) => item.protocolId === feature.source.adapterId)?.displayName
          : (protocolCatalog?.catalog?.published || []).find((item) => item.adapterId === feature.source?.adapterId
            && item.transport === targetTransport && item.version === feature.source?.version)?.metadata?.displayName;
        const featureNames = [...new Set((match.features || [feature]).map((item) => item.label || item.id))].join("、");
        editor.querySelector("[data-builtin-link-summary]").textContent = `${protocolName || (feature.source?.kind === "builtin" ? "海外锁内置协议" : feature.source?.adapterId || "当前已发布协议")} · ${targetTransport.toUpperCase()} · ${featureNames} · ${operation.label || operation.id}${requestTopic ? ` · 请求 Topic：${requestTopic}` : ""}${responseTopic ? ` · 响应 Topic：${responseTopic}` : ""}`;
        editor.querySelector("[data-link-add-details]").open = false;
        if (!savedOverride && !caseFlow?.steps?.length && request && operation.expectedResponse && !state.steps.length) {
          const step = createProtocolLinkStep({ feature, operation, transport: targetTransport });
          if (step.role === "readback" && !operation.role) delete step.role;
          state.steps = [step];
          state.title = operation.label || state.title;
          renderLinkSteps(editor);
          if (byId("builtinCaseForm").dataset.caseId === state.builtinCase.id
              && byId("builtinCaseForm").dataset.modelId === targetModel
              && byId("builtinCaseForm").dataset.transport === targetTransport) byId("builtinCaseDialogTitle").textContent = state.title;
        } else if (!savedOverride && !caseFlow?.steps?.length && !request) {
          const receive = editor.querySelector("[data-link-receive]");
          receive.hidden = false;
          receive.textContent = JSON.stringify({ responseTopic, expectedResponse: operation.expectedResponse }, null, 2);
          editor.querySelector("[data-link-status]").textContent = `接收关联${responseTopic ? `：${responseTopic}` : ""}；此只读事件没有发送步骤。`;
        }
      }
      syncBuiltinSave(editor);
    } else {
      editor.querySelector("[data-link-status]").textContent = state.steps.some((step) => step.protocolLink)
        ? `仅加载型号 ${targetModel} 当前已生效的 ${targetTransport.toUpperCase()} 操作；保留已保存步骤及原始快照。`
        : "待关联：当前用例没有显式 protocolLink；不按名称推测协议操作。";
    }
  } catch (error) {
    if (!current()) return;
    featureSelect.replaceChildren(new Option("读取已生效协议失败", ""));
    featureSelect.disabled = true;
    editor.querySelector("[data-link-operation]").disabled = true;
    editor.state.featurePicker?.sync();
    editor.state.operationPicker?.sync();
    editor.state.steps = state.draft?.workflowSteps ? jsonCopy(state.draft.workflowSteps) : [];
    renderLinkSteps(editor);
    if (state.builtinCase) editor.querySelector("[data-builtin-link-summary]").textContent = `${targetTransport.toUpperCase()} · 型号 ${targetModel} · 原内置来源；当前协议操作待关联。`;
    editor.querySelector("[data-link-status]").textContent = `协议操作加载失败：${error.message || error}`;
    if (state.builtinCase && byId("builtinCaseForm").dataset.caseId === state.builtinCase.id
        && byId("builtinCaseForm").dataset.modelId === targetModel
        && byId("builtinCaseForm").dataset.transport === targetTransport) byId("builtinCaseSave").disabled = true;
  }
}

function renderSelectedLinkOperation(editor) {
  editor.state.featurePicker?.sync();
  editor.state.operationPicker?.sync();
  const operationSelect = editor.querySelector("[data-link-operation]");
  const preview = editor.querySelector("[data-link-operation-preview]");
  const operation = editor.state.operations.find((item) => item.id === operationSelect.value);
  preview.textContent = operation ? JSON.stringify({ featureId: operation.featureId, operationId: operation.id,
    requestTopic: operation.requestTopic || "", responseTopic: operation.responseTopic || "",
    request: operation.request, expectedResponse: operation.expectedResponse }, null, 2)
    : "选择操作后显示完整原始请求与预期回复。查询配置字段以具体操作 request 为准。";
}

function populateLinkOperations(editor) {
  const feature = editor.state.features.find((item) => item.id === editor.querySelector("[data-link-feature]").value);
  const operationSelect = editor.querySelector("[data-link-operation]");
  operationSelect.replaceChildren(new Option(feature ? "选择具体操作" : "先选择协议功能", ""));
  editor.state.operations = feature ? protocolOperations(feature) : [];
  for (const operation of editor.state.operations) operationSelect.add(new Option(operation.label || operation.id, operation.id));
  operationSelect.disabled = !editor.state.featuresLoaded;
  renderSelectedLinkOperation(editor);
}

function mountProtocolLinkEditor(dialog, { draft = null, title = "", context } = {}) {
  if (context?.transport) transport = context.transport;
  if (context?.modelId) modelId = context.modelId;
  if (!dialog?.querySelector || typeof document.createElement !== "function"
      || !["mqtt", "ble"].includes(transport) || modelId === "__unassigned__") return null;
  if (!draft && context?.builtinCase?.id) draft = generatedDrafts.find((item) => item.sourceCaseId === context.builtinCase.id
    && item.modelId === (context.modelId || modelId) && String(item.transport || "").toLowerCase() === (context.transport || transport));
  let editor = dialog.querySelector("[data-case-protocol-link-editor]");
  let featurePicker;
  let operationPicker;
  if (!editor) {
    editor = document.createElement("section");
    editor.className = "generated-case-draft-card";
    editor.dataset.caseProtocolLinkEditor = "";
    addTextNode(editor, "h3", "关联协议");
    const builtinSummary = addTextNode(editor, "p", "", "builtin-protocol-summary"); builtinSummary.dataset.builtinLinkSummary = "";
    const feature = document.createElement("select"); feature.dataset.linkFeature = ""; feature.setAttribute("aria-label", "协议功能");
    const operation = document.createElement("select"); operation.dataset.linkOperation = ""; operation.setAttribute("aria-label", "协议操作");
    featurePicker = createSearchableSelect(feature, { label: "协议功能" });
    operationPicker = createSearchableSelect(operation, { label: "协议操作" });
    editor._featurePicker = featurePicker;
    editor._operationPicker = operationPicker;
    const addOperation = document.createElement("details"); addOperation.dataset.linkAddDetails = "";
    addTextNode(addOperation, "summary", "添加协议操作");
    const chooser = document.createElement("div"); chooser.className = "protocol-link-operation-chooser";
    const phase = document.createElement("select"); phase.dataset.linkPhase = ""; phase.setAttribute("aria-label", "步骤阶段");
    phase.add(new Option("主步骤", "main")); phase.add(new Option("回查", "readback")); phase.add(new Option("清理", "cleanup"));
    const preview = document.createElement("pre"); preview.dataset.linkOperationPreview = "";
    const add = document.createElement("button"); add.type = "button"; add.textContent = "加入步骤";
    add.dataset.linkAddStep = "";
    const list = document.createElement("div"); list.dataset.linkSteps = "";
    const receive = addTextNode(editor, "pre", ""); receive.dataset.linkReceive = ""; receive.hidden = true;
    const actions = document.createElement("div"); actions.className = "generated-case-draft-actions";
    const save = document.createElement("button"); save.type = "button"; save.textContent = "保存关联草稿"; save.dataset.linkSave = "";
    const review = document.createElement("button"); review.type = "button"; review.textContent = "审核通过"; review.dataset.linkReview = "";
    const mockLabel = document.createElement("label"); mockLabel.textContent = "离线模拟回复 JSON（流程按步骤数组填写完整回复）";
    const mockReply = document.createElement("textarea"); mockReply.rows = 5; mockReply.value = "[]"; mockReply.dataset.linkMockReply = ""; mockLabel.append(mockReply);
    const varsLabel = document.createElement("label"); varsLabel.textContent = "离线模拟变量 JSON（可选）";
    const mockVariables = document.createElement("textarea"); mockVariables.rows = 3; mockVariables.value = "{}"; mockVariables.dataset.linkMockVariables = ""; varsLabel.append(mockVariables);
    const simulate = document.createElement("button"); simulate.type = "button"; simulate.textContent = "离线模拟"; simulate.dataset.linkSimulate = "";
    const status = addTextNode(editor, "output", ""); status.dataset.linkStatus = "";
    chooser.append(featurePicker.element, operationPicker.element, phase, preview, add);
    addOperation.append(chooser);
    const simulation = document.createElement("details"); simulation.dataset.linkSimulation = "";
    addTextNode(simulation, "summary", "离线模拟"); simulation.append(mockLabel, varsLabel, simulate);
    editor.append(builtinSummary, list, receive, status, addOperation, actions, simulation);
    actions.append(save, review);
    feature.addEventListener("change", () => { populateLinkOperations(editor); featurePicker.sync(); });
    operation.addEventListener("change", () => renderSelectedLinkOperation(editor));
    add.addEventListener("click", () => {
      const selectedFeature = editor.state.features.find((item) => item.id === feature.value);
      const selectedOperation = editor.state.operations.find((item) => item.id === operation.value);
      try {
        if (editor.state.hasUnlinkedSteps) throw new Error("流程含未关联步骤；请先在原用例字段中明确步骤关系");
        if (!selectedFeature || !selectedOperation) throw new Error("请选择协议功能和具体操作");
        captureLinkStepEditors(editor);
        const step = createProtocolLinkStep({ feature: selectedFeature, operation: selectedOperation, transport: editor.state.transport,
          phase: phase.value === "cleanup" ? "cleanup" : "main" });
        if (phase.value === "readback") step.role = "readback";
        else if (!selectedOperation.role) delete step.role;
        editor.state.steps.push(step);
        renderLinkSteps(editor);
      } catch (error) { status.textContent = error.message || String(error); }
    });
    save.addEventListener("click", () => saveProtocolLinkDraft(editor));
    review.addEventListener("click", () => reviewProtocolLinkDraft(editor));
    simulate.addEventListener("click", () => simulateProtocolLinkDraft(editor));
  }
  const selectedTransport = context?.transport || transport;
  const selectedModel = context?.modelId || modelId;
  editor.state = { features: [], operations: [], featuresLoaded: false, steps: draft?.workflowSteps ? jsonCopy(draft.workflowSteps) : [], draft,
    transport: selectedTransport, modelId: selectedModel, builtinCase: context?.builtinCase || null, title,
    featurePicker: featurePicker || editor._featurePicker, operationPicker: operationPicker || editor._operationPicker };
  editor.state.hasUnlinkedSteps = editor.state.steps.some((step) => !step.protocolLink);
  editor.querySelector("[data-builtin-link-summary]").hidden = !editor.state.builtinCase;
  editor.querySelector("[data-link-add-details]").open = !editor.state.steps.length || editor.state.hasUnlinkedSteps;
  editor.querySelector("[data-link-save]").hidden = Boolean(editor.state.builtinCase);
  editor.querySelector("[data-link-save]").disabled = editor.state.hasUnlinkedSteps;
  renderLinkSteps(editor);
  editor.querySelector("[data-link-review]").hidden = !(draft?.protocolLinks?.length || draft?.reviewRequired);
  editor.querySelector("[data-link-simulate]").hidden = draft?.review?.status !== "confirmed" || Boolean(draft?.reviewRequired);
  const scrollBody = dialog.querySelector(".case-dialog-scroll") || dialog;
  if (!editor.parentElement) scrollBody.append(editor);
  scrollBody.scrollTop = 0;
  editor.state.loadPromise = loadLinkFeatures(editor);
  return editor;
}

async function saveProtocolLinkDraft(editor) {
  const status = editor.querySelector("[data-link-status]");
  try {
    captureLinkStepEditors(editor);
    if (editor.state.modelId === "__unassigned__") throw new Error("先选择已发布型号");
    const previous = editor.state.draft;
    let draft = createProtocolLinkedDraft({ modelId: editor.state.modelId, transport: editor.state.transport,
      sourceCaseId: editor.state.builtinCase?.id || previous?.sourceCaseId, title: editor.state.title || previous?.title || "协议关联用例", steps: editor.state.steps });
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
    const current = await catalogFetch("/api/generated-case-drafts").then(jsonResponse);
    const result = await fetch("/api/generated-case-drafts/save", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ revision: current.revision, draft }) }).then(jsonResponse);
    const saved = (result.drafts || []).find((item) => item.caseId === draft.caseId && item.modelId === editor.state.modelId) || draft;
    editor.state.draft = saved;
    editor.state.steps = jsonCopy(saved.workflowSteps || []);
    syncBuiltinSave(editor, "");
    editor.querySelector("[data-link-review]").hidden = false;
    editor.querySelector("[data-link-simulate]").hidden = true;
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
    const current = await catalogFetch("/api/generated-case-drafts").then(jsonResponse);
    const result = await fetch("/api/generated-case-drafts/review", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ revision: current.revision, modelId: editor.state.modelId, caseId: draft.caseId }) }).then(jsonResponse);
    editor.state.draft = (result.drafts || []).find((item) => item.caseId === draft.caseId && item.modelId === editor.state.modelId) || { ...draft, review: { status: "confirmed" } };
    syncBuiltinSave(editor, "");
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
      body: JSON.stringify({ modelId: editor.state.modelId, caseId: draft.caseId, mockReply, mockVariables }) }).then(jsonResponse);
    status.textContent = `离线模拟 ${result.status || "完成"}：${result.reason || "结果已返回"}；未发送设备命令。`;
  } catch (error) { status.textContent = `离线模拟失败：${error.message || error}`; }
}

function generatedCompletionNeeds(draft) {
  const reasons = (draft.reviewRequirements || []).join('；');
  const hasReply = draft.direction === 'event' || draft.expectedResponse != null && JSON.stringify(draft.expectedResponse) !== '{}';
  return {
    request: draft.request == null || /输入|请求|发送|参数|范围|合法/.test(reasons),
    response: !hasReply || /回复|预期|错误码|结果码/.test(reasons),
    status: !['success', 'failure'].includes(draft.expectedStatus),
    notes: /条件|范围|合法|允许|可写|可修改|型号|配套|触发|重启|恢复|单独/.test(reasons),
  };
}

function fillGeneratedCompletionFields(draft) {
  const needs = generatedCompletionNeeds(draft);
  const pending = Boolean(draft.requiresSpecification || draft.reviewRequirements?.length
    || draft.caseType === 'single' && (draft.request == null || draft.expectedResponse == null || needs.status));
  const path = (draft.generation?.path || []).join('.');
  const fields = [
    ['generatedCaseRequest', 'generatedCaseRequestHint', needs.request, `待补充 / 核对发送内容${path ? `：${path}` : ''}`],
    ['generatedCaseResponse', 'generatedCaseResponseHint', needs.response, '待补充 / 核对预期回复及 Code'],
    ['generatedCaseExpectedStatus', 'generatedCaseStatusHint', needs.status, '待选择预期成功或失败'],
    ['generatedCaseCompletionNotes', 'generatedCaseNotesHint', needs.notes && !draft.completionNotes?.trim(), '待填写已核对的范围、前置条件或操作说明'],
  ];
  for (const [id, hint, missing, label] of fields) {
    byId(id).dataset.pending = String(Boolean(missing));
    byId(hint).textContent = missing ? label : '';
    byId(hint).hidden = !missing;
  }
  byId('generatedCaseCompletionNotes').value = draft.completionNotes || '';
  byId('generatedCaseRequirements').textContent = pending
    ? '待补充：' + ((draft.reviewRequirements || []).join('；') || '请核对输入、预期回复和适用条件')
    : draft.review?.status === 'confirmed' ? '已确认；再次修改需重新确认。' : '内容已完整，可点击下方按钮保存并确认。';
  if (draft.generation?.expectedCodeMatch === 'range') byId('generatedCaseRequirements').textContent += ` 预期 Code 范围：${draft.expectedResponse?.code}。`;
  byId('generatedCaseRequirements').dataset.pending = String(pending);
}

function validateGeneratedCompletion(draft) {
  if (!draft.title?.trim()) throw Object.assign(new Error('请填写用例名称'), {field:'generatedCaseName'});
  const steps = draft.caseType === 'workflow' ? (draft.workflowSteps || []).filter(step => step.phase === 'main') : [draft];
  if (!steps.length) throw new Error('请补充主测试步骤');
  if (steps.some(step => step.request == null)) throw Object.assign(new Error('请补充发送内容；主动上报用例需要明确监听步骤，不能当作下发指令确认'), {field:draft.caseType === 'single' ? 'generatedCaseRequest' : 'generatedCaseEditableJson'});
  if (steps.some(step => step.direction !== 'event' && (step.expectedResponse == null || JSON.stringify(step.expectedResponse) === '{}'))) throw Object.assign(new Error('请补充可判定的预期回复，不能为 null 或空对象'), {field:draft.caseType === 'single' ? 'generatedCaseResponse' : 'generatedCaseEditableJson'});
  if (steps.some(step => !['success', 'failure', 'OK'].includes(step.expectedStatus))) throw Object.assign(new Error('请选择明确的预期结果，不能保留“待补充”'), {field:draft.caseType === 'single' ? 'generatedCaseExpectedStatus' : 'generatedCaseEditableJson'});
  if (generatedCompletionNeeds(selectedGeneratedDraft).notes && !draft.completionNotes?.trim()) throw Object.assign(new Error('请在“补充说明 / 前置条件”填写已核对的条件或范围'), {field:'generatedCaseCompletionNotes'});
}

function fillGeneratedSimpleFields(draft) {
  const simple = draft.caseType === 'single';
  byId('generatedCaseRequestLabel').textContent = draft.direction === 'event' ? '上报示例（按字段结构校验，不固定样例值）' : '发送内容';
  byId('generatedCaseResponseLabel').textContent = draft.direction === 'event' ? (draft.eventContract?.ackRequired === false ? '协议无需平台回复' : '平台回复（启用按协议回复时使用）') : '预期回复';
  byId('generatedCaseResponse').readOnly = draft.direction === 'event' && draft.eventContract?.ackRequired === false;
  byId('generatedCaseSimpleFields').hidden = !simple;
  byId('generatedCaseAdvanced').open = !simple;
  byId('generatedCaseName').required = simple;
  byId('generatedCaseName').value = draft.title || '';
  byId('generatedCaseExpectedStatus').value = ['success','failure'].includes(draft.expectedStatus) ? draft.expectedStatus : 'unknown';
  byId('generatedCaseRequest').value = JSON.stringify(draft.request ?? null, null, 2);
  byId('generatedCaseResponse').value = JSON.stringify(draft.expectedResponse ?? null, null, 2);
  fillGeneratedCompletionFields(draft);
}

function openGeneratedDraftEditor(draft) {
  if (!draft || typeof draft !== "object") return;
  selectedGeneratedDraft = draft;
  byId("generatedCaseEditorTitle").textContent = draft.title || draft.caseId;
  byId("generatedCaseEditorIdentity").textContent = `${draft.transport.toUpperCase()} · 型号 ${draft.modelId || "待分配"} · ${draft.adapterId} v${draft.protocolVersion}`;
  byId("generatedCaseRawJson").textContent = JSON.stringify(draft, null, 2);
  const { review, reviewRequired, blockedReason, ...editable } = draft;
  byId("generatedCaseEditableJson").value = JSON.stringify(editable, null, 2);
  fillGeneratedSimpleFields(editable);
  byId("generatedCaseEditorStatus").textContent = review?.status === "confirmed"
    ? "已审核；保存修改会撤销审核。完整的单条 MQTT 请求可在协议自动化页执行。" : "保存后请审核；审核不会自动执行设备操作。";
  if (draft.responseContract) byId("generatedCaseEditorStatus").textContent += " 回复按协议字段、类型及预期 Code 校验，文档示例值不固定比较；额外填写的预期字段仍按值比较。";
  byId("generatedCaseEditorDialog").showModal();
  byId('generatedCaseEditorDialog').querySelector('[data-case-protocol-link-editor]')?.remove();
  if (draft.protocolLink || draft.protocolLinks) mountProtocolLinkEditor(byId("generatedCaseEditorDialog"), { draft, title: draft.title || draft.caseId });
}

function openEditor(item) {
  const selectedTransport = transport;
  const selectedModel = modelId;
  if (item.kind === "builtin") {
    byId("builtinCaseDialogTitle").textContent = item.title;
    byId("builtinCaseIdentity").textContent = `${transport.toUpperCase()} · 型号 ${modelId} · ${item.id} · ${item.category}`;
    byId("builtinCaseForm").dataset.caseId = item.id;
    byId("builtinCaseForm").dataset.modelId = modelId;
    byId("builtinCaseForm").dataset.transport = transport;
    byId("builtinCaseSave").disabled = true;
    byId("builtinCaseSave").textContent = "保存关联草稿";
    const linkedDraft = generatedDrafts.find((draft) => draft.sourceCaseId === item.id
      && draft.modelId === selectedModel && String(draft.transport || "").toLowerCase() === selectedTransport);
    const statusText = item.raw?.needsProtocolReview
      ? `协议收发已变更，需重新审核：${item.raw.blockedReason || "请关联并核对新操作"}`
      : linkedDraft?.reviewRequired ? `关联草稿需重新审核：${linkedDraft.blockedReason || "协议收发已变化"}`
      : linkedDraft ? linkedDraft.review?.status === "confirmed" ? "已有已审核关联草稿；仍只允许离线模拟。" : "已有待审核关联草稿；可继续编辑保存。"
      : overrides.some((entry) => entry.transport === transport && entry.modelId === modelId && entry.caseId === item.id)
        ? "已有待审核覆盖数据；当前仍只读取生效协议并离线保存或审核。" : "";
    byId("builtinCaseStatus").dataset.caseId = item.id;
    byId("builtinCaseStatus").dataset.modelId = modelId;
    byId("builtinCaseStatus").dataset.transport = transport;
    byId("builtinCaseStatus").textContent = statusText;
    byId("builtinCaseStatus").hidden = !statusText;
    const linkEditor = mountProtocolLinkEditor(byId("builtinCaseDialog"), { draft: linkedDraft || null, title: item.title,
      context: { transport: selectedTransport, modelId: selectedModel,
        builtinCase: { id: item.id, title: item.title, requiredCapabilities: item.raw?.requiredCapabilities || [], statusText } } });
    byId("builtinCaseDialog").showModal();
    return;
  }
  const dialog = byId(selectedTransport === "ble" ? "bleCustomCaseDialog" : "mqttCustomCaseDialog");
  if (item.kind === "generated") {
    openGeneratedDraftEditor(item.raw);
    return;
  }
  if (item.kind === "custom") {
    window.dispatchEvent(new CustomEvent("platform-case-management-edit", {
      detail: { transport: selectedTransport, caseId: item.id, modelId },
    }));
    const linked = item.raw?.workflowSteps ? item.raw : null;
    mountWhenDialogOpens(byId(selectedTransport === "ble" ? "bleCustomCaseDialog" : "mqttCustomCaseDialog"), item.title, 40,
      { draft: linked, context: { transport: selectedTransport, modelId: modelId === "__unassigned__" ? "" : modelId } });
    byId("caseManagementStatus").textContent = `正在加载${selectedTransport.toUpperCase()}手动用例：${item.title}`;
    return;
  }
  if (item.kind === "generated") {
    byId("caseManagementStatus").textContent = `正在定位${selectedTransport.toUpperCase()}协议用例：${item.title}。`;
    return;
  }
}

function render() {
  const root = byId("caseManagementList");
  const query = byId("caseManagementSearch").value.trim().toLocaleLowerCase();
  const categoryFor = (item) => {
    const dedicated = caseFeatureCategory(item);
    if (dedicated) return dedicated;
    const linkedCategory = item.kind === "generated" ? protocolCaseCategory(item.raw, protocolCatalog?.catalog) : "";
    if (linkedCategory) return linkedCategory;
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
  const filtered = rows.map(row => ({ ...row, displayCategory: categoryFor(row) }))
    .filter(row => !isRecycled(protocolCatalog, modelId, "case", transport, row.id))
    .filter(row => !query || `${row.title} ${row.detail} ${row.id} ${row.displayCategory}`.toLocaleLowerCase().includes(query))
    .filter(row => { const filter = byId('caseManagementReviewFilter').value; return filter === 'all' || row.reviewBucket === filter; })
    .sort(compareCases);
  batchCandidates = filtered.filter(row => row.reviewBucket === 'ready');
  byId('caseManagementBatchReview').disabled = !batchCandidates.length;
  byId('caseManagementBatchReview').textContent = `批量审核完整用例（${batchCandidates.length}）`;
  byId('caseManagementReviewSummary').textContent = `当前筛选：完整待审核 ${batchCandidates.length} 条 · 待补充 ${filtered.filter(row => row.reviewBucket === 'pending').length} 条 · 已审核 ${filtered.filter(row => row.reviewBucket === 'reviewed').length} 条`;
  const pendingReasons = new Map();
  for (const row of filtered.filter(item => item.reviewBucket === 'pending')) {
    const reasons = row.raw?.reviewRequirements?.length ? row.raw.reviewRequirements : [row.reviewReason || '缺少完整输入或可判定的预期回复'];
    for (const reason of new Set(reasons)) pendingReasons.set(reason, (pendingReasons.get(reason) || 0) + 1);
  }
  byId('caseManagementPendingReasons').hidden = !pendingReasons.size;
  const reasonList = byId('caseManagementPendingReasonList'); reasonList.replaceChildren();
  for (const [reason, count] of [...pendingReasons].sort((a,b) => b[1]-a[1])) {
    const entry = document.createElement('li'); entry.textContent = `${count} 条：${reason}`; reasonList.append(entry);
  }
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
    if (item.reviewBucket === 'pending') {
      const note = document.createElement('small'); note.className = 'case-completion-row-note';
      note.textContent = '待补充：' + (item.raw?.reviewRequirements?.[0] || item.reviewReason || '输入或预期回复');
      info.append(note);
    }
    const kindCell = document.createElement("span");
    kindCell.textContent = item.displayCategory;
    const status = document.createElement("span");
    status.className = "management-status";
    status.textContent = item.status;
    if (item.reviewReason) status.title = item.reviewReason;
    if (item.reviewBucket === 'pending') status.classList.add('generated-case-unknown');
    const action = document.createElement("button");
    action.type = "button";
    action.textContent = "查看 / 编辑";
    action.setAttribute("aria-label", `查看或编辑 ${item.title}`);
    action.addEventListener("click", () => openEditor(item));
    const actions = document.createElement("div"); actions.className = "management-actions";
    const dangerLabel = document.createElement('label'); dangerLabel.className = 'case-danger-toggle';
    const danger = document.createElement('input'); danger.type = 'checkbox';
    danger.checked = caseDangerous(item, dangerousCases, modelId, transport);
    const dangerIdentity = { modelId, transport, caseId: item.id };
    danger.setAttribute('data-danger-key', dangerQueue.keyOf(dangerIdentity));
    danger.setAttribute('data-danger-default', String(caseDangerous(item, {}, modelId, transport)));
    danger.setAttribute('aria-busy', String(dangerQueue.pending(dangerQueue.keyOf(dangerIdentity))));
    danger.disabled = !modelId || modelId === '__unassigned__';
    danger.setAttribute('aria-label', `标记为危险：${item.title}`);
    danger.addEventListener('change', () => {
      const previous = caseDangerous(item, dangerousCases, dangerIdentity.modelId, dangerIdentity.transport);
      byId('caseManagementStatus').textContent = '正在保存危险标记，以最后一次选择为准…';
      dangerQueue.set(dangerIdentity, danger.checked, previous);
    });
    dangerLabel.append(danger, document.createTextNode('标记为危险'));
    actions.append(dangerLabel, action);
    if (modelId && modelId !== "__unassigned__") actions.append(recycleButton({ kind: "case", modelId, transport, itemId: item.id, label: item.title },
      (message) => { byId("caseManagementStatus").textContent = message; }));
    row.append(info, kindCell, status, actions);
    root.append(row);
  }
  groupManagementRows(root, visible.map(item => item.displayCategory), `${transport}:${modelId}`, visible.map(caseOutcome));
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
  const selected = profiles.find((profile) => profile.modelId === modelId);
  byId("caseManagementContext").textContent = `${protocolLabels[transport] || transport.toUpperCase()} 用例`;
  byId("caseManagementHeading").textContent = modelId === "__unassigned__" ? "待分配（旧用例）" : selected?.displayName || selected?.modelId || "用例管理";
  const add = byId("caseManagementAdd");
  const editableProtocol = ["mqtt", "ble"].includes(transport);
  add.disabled = !editableProtocol;
  add.textContent = editableProtocol ? `新增 ${transport.toUpperCase()} 用例` : "仅显示协议用例";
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
  byId("caseManagementGenerateStatus").textContent = "";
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
    const [profilePayload, catalogPayload] = await Promise.all([
      catalogFetch("/api/device-profiles").then(jsonResponse),
      catalogFetch("/api/protocol-catalog").then(jsonResponse),
    ]);
    if (version !== loadVersion) return;
    profiles = (profilePayload.profiles || []).filter((profile) => profile.lifecycleStatus === "published");
    for (const name of ["mqtt", "ble"]) {
      const field = byId(name === "mqtt" ? "mqttCustomModelId" : "bleCustomModelId");
      const old = field.value;
      field.replaceChildren(new Option("请选择已发布型号", ""), ...profiles.map((profile) => new Option(`${profile.displayName || profile.modelId} · ${profile.modelId}`, profile.modelId)));
      if ([...field.options].some((option) => option.value === old)) field.value = old;
    }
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
      catalogFetch("/api/generated-case-drafts").then(jsonResponse),
      fetch("/api/builtin-case-overrides").then(jsonResponse),
    ]);
    if (version !== loadVersion) return;
    generatedDrafts = generated.drafts || [];
    generatedRevision = generated.revision;
    reviewChecks = generated.reviewChecks || [];
    dangerQueue.accept(generated);
    overrides = overridePayload.drafts || [];
    const hidden = custom.catalog?.hiddenCaseIds || [];
    const builtin = (modelId === "__unassigned__" || !["mqtt", "ble"].includes(selected) ? [] : presets.cases || []).filter((item) =>
      (!Array.isArray(item.supportedModels) || !item.supportedModels.length || item.supportedModels.includes(modelId))
      && (selected === "ble" || ["001", "002"].includes(modelId))).map((item) => ({
      id: item.id, title: item.title || item.id, category: item.category || "未分类", detail: `${item.cmd || item.command || item.id} · 内置`,
      kind: "builtin", preset: presets.presets?.[item.id], raw: item, status: item.needsProtocolReview
        ? `需重新审核 · ${item.blockedReason || "协议收发变化"}`
        : generatedDrafts.some((draft) => draft.sourceCaseId === item.id && draft.modelId === modelId
          && String(draft.transport || "").toLowerCase() === selected)
          ? (generatedDrafts.find((draft) => draft.sourceCaseId === item.id && draft.modelId === modelId
            && String(draft.transport || "").toLowerCase() === selected)?.reviewRequired ? "需重新审核关联草稿"
            : generatedDrafts.find((draft) => draft.sourceCaseId === item.id && draft.modelId === modelId
              && String(draft.transport || "").toLowerCase() === selected)?.review?.status === "confirmed" ? "已审核 · 离线模拟" : "待审核关联草稿")
        : overrides.some((entry) => entry.transport === selected && entry.modelId === modelId && entry.caseId === item.id)
          ? "待审核覆盖" : isCaseHidden(hidden, modelId, item.id) ? "已隐藏" : "已收录",
    }));
    const manual = (custom.catalog?.cases || []).filter((item) => modelId === "__unassigned__" ? !item.modelId : item.modelId === modelId).map((item) => ({
      id: item.id, title: item.title || item.id, category: item.category || "自定义", detail: `${manualCommand(item, selected)} · 手动`,
      kind: "custom", raw: item, status: isCaseHidden(hidden, modelId, item.id) ? "已隐藏" : "已收录",
    }));
    const builtinIds = new Set(builtin.map((item) => item.id));
    const drafts = generatedDrafts.filter((item) => !(item.sourceCaseId && builtinIds.has(item.sourceCaseId))
      && String(item.transport || "").toLowerCase() === selected && (modelId === "__unassigned__" ? !item.modelId : item.modelId === modelId)).map((item) => ({
      id: item.caseId, title: item.title || item.caseId, category: item.category || "待分类", detail: `${item.adapterId || "待确认协议"} · ${item.protocolVersion || "未知版本"}`,
      kind: "generated", raw: item,
      reviewReason: reviewChecks.find(check => check.caseId === item.caseId && check.modelId === item.modelId)?.reason || '',
      reviewBucket: item.review?.status === 'confirmed' && !item.reviewRequired ? 'reviewed' : reviewChecks.some(check => check.caseId === item.caseId && check.modelId === item.modelId && check.ready) ? 'ready' : 'pending',
      status: item.reviewRequired ? `需重新审核 · ${item.blockedReason || "协议收发已变更"}`
        : item.review?.status === "confirmed" ? (reviewChecks.some(check => check.caseId === item.caseId && check.modelId === item.modelId && check.executionReason === '') ? (item.direction === 'event' ? "已审核 · 可监听" : "已审核 · 可执行") : "已审核 · 需完善执行条件")
        : reviewChecks.some(check => check.caseId === item.caseId && check.modelId === item.modelId && check.ready) ? '完整 · 可批量审核'
        : '待补充 · 查看原因',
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
window.addEventListener("protocol-catalog-changed", () => void load());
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
      catalogFetch("/api/device-profiles").then(jsonResponse),
      catalogFetch("/api/protocol-catalog").then(jsonResponse),
      catalogFetch("/api/generated-case-drafts").then(jsonResponse),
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
    const summary = response.generationSummary;
    status.textContent = `已为型号 ${targetModelId} 补充草稿${Number.isFinite(count) ? `（新增 ${count} 条）` : ""}。` + (summary?.features ? `覆盖 ${summary.coveredFeatures}/${summary.features} 个功能；正常 ${summary.normal}、异常 ${summary.negative}、边界 ${summary.boundary}、功能补全 ${summary.coverage}。已保存内容保持不变。` : '草稿不可执行。');
    if (summary?.coverageGaps?.length) {
      const details = document.createElement('details'), heading = document.createElement('summary'), list = document.createElement('ul');
      heading.textContent = `${summary.coverageGaps.length} 个场景缺少明确依据，未加入用例列表`;
      for (const gap of summary.coverageGaps) {
        const row = document.createElement('li'); row.textContent = `${gap.title}：${gap.reasons.join('；')}`; list.append(row);
      }
      details.append(heading, list); status.append(details);
    }
    window.dispatchEvent(new CustomEvent('generated-cases-changed'));
  } catch (error) {
    status.textContent = `生成失败：${error.message || error}`;
  } finally {
    button.disabled = !byId("caseManagementGenerateProtocol").value || modelId === "__unassigned__";
  }
});
byId("caseManagementSearch").addEventListener("input", () => { page = 1; render(); });
byId('caseManagementReviewFilter').addEventListener('change', () => { page = 1; render(); });
byId('caseManagementBatchReview').addEventListener('click', async () => {
  const selected = [...batchCandidates], selectedModel = modelId, selectedTransport = transport;
  if (!selected.length || !window.confirm(`确认审核当前筛选中的 ${selected.length} 条完整用例（含其他页）？待补充项不会审核，审核不会执行设备操作。`)) return;
  const button = byId('caseManagementBatchReview'); button.disabled = true;
  try {
    const response = await fetch('/api/generated-case-drafts/review-batch', { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ revision: generatedRevision, modelId: selectedModel, transport: selectedTransport, caseIds: selected.map(row => row.id) }) }).then(jsonResponse);
    await load();
    if (modelId === selectedModel && transport === selectedTransport) byId('caseManagementStatus').textContent = `已审核 ${response.batchReview.reviewed.length} 条；跳过 ${response.batchReview.skipped.length} 条。完整的单条 MQTT 请求可在协议自动化页选择执行；流程、主动上报和 BLE 仍需专用执行器。`;
    window.dispatchEvent(new CustomEvent('generated-cases-changed'));
  } catch (error) { byId('caseManagementStatus').textContent = error.message; }
  finally { button.disabled = !batchCandidates.length; }
});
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
  const editor = byId("builtinCaseDialog").querySelector("[data-case-protocol-link-editor]");
  const button = byId("builtinCaseSave");
  if (!editor || editor.state?.modelId !== byId("builtinCaseForm").dataset.modelId
      || editor.state?.transport !== byId("builtinCaseForm").dataset.transport
      || editor.state?.builtinCase?.id !== byId("builtinCaseForm").dataset.caseId) {
    byId("builtinCaseStatus").textContent = "保存失败：协议关联上下文已切换，请重新打开用例";
    return;
  }
  button.disabled = true;
  await saveProtocolLinkDraft(editor);
  syncBuiltinSave(editor);
});
byId("generatedCaseEditorClose").addEventListener("click", () => byId("generatedCaseEditorDialog").close());
for (const id of ['generatedCaseName','generatedCaseExpectedStatus','generatedCaseRequest','generatedCaseResponse','generatedCaseCompletionNotes']) {
  byId(id).addEventListener('input', () => {
    try {
      const draft = JSON.parse(byId('generatedCaseEditableJson').value);
      draft.completionNotes = byId('generatedCaseCompletionNotes').value;
      if (draft.caseType === 'single') {
        draft.title = byId('generatedCaseName').value;
        draft.expectedStatus = byId('generatedCaseExpectedStatus').value;
        draft.request = JSON.parse(byId('generatedCaseRequest').value);
        draft.expectedResponse = JSON.parse(byId('generatedCaseResponse').value);
      }
      byId('generatedCaseEditableJson').value = JSON.stringify(draft, null, 2);
      byId('generatedCaseEditorStatus').textContent = '';
    } catch { byId('generatedCaseEditorStatus').textContent = '发送内容或预期回复的 JSON 格式尚未完整。'; }
  });
}
byId('generatedCaseEditableJson').addEventListener('input', () => {
  try { const wasOpen = byId('generatedCaseAdvanced').open; fillGeneratedSimpleFields(JSON.parse(byId('generatedCaseEditableJson').value)); byId('generatedCaseAdvanced').open = wasOpen; } catch { /* Keep partial JSON while typing. */ }
});
byId("generatedCaseEditorCancel").addEventListener("click", () => byId("generatedCaseEditorDialog").close());
byId("generatedCaseEditorForm").addEventListener("submit", async (event) => {
  event.preventDefault();
  const status = byId("generatedCaseEditorStatus");
  const button = byId("generatedCaseEditorSave");
  if (!selectedGeneratedDraft) return;
  const confirmButton = byId('generatedCaseEditorConfirm');
  const confirming = event.submitter?.id === 'generatedCaseEditorConfirm';
  let savedSuccessfully = false;
  button.disabled = true; confirmButton.disabled = true;
  try {
    const draft = JSON.parse(byId("generatedCaseEditableJson").value);
    if (draft.caseType === 'single') {
      draft.title = byId('generatedCaseName').value.trim();
      draft.expectedStatus = byId('generatedCaseExpectedStatus').value;
      draft.request = JSON.parse(byId('generatedCaseRequest').value);
      draft.expectedResponse = JSON.parse(byId('generatedCaseResponse').value);
    }
    if (!draft || Array.isArray(draft) || typeof draft !== "object") throw new Error("草稿必须是 JSON 对象");
    for (const key of GENERATED_DRAFT_IDENTITY) {
      if (stableJson(draft[key]) !== stableJson(selectedGeneratedDraft[key])) throw new Error(`不可修改草稿身份字段：${key}`);
    }
    for (const key of ["review", "reviewer", "reviewedAt", "reviewedBy", "reviewStatus", "reviewRequired", "blockedReason"]) delete draft[key];
    draft.status = "draft";
    draft.executable = false;
    draft.passOnReceipt = false;
    const notes = byId('generatedCaseCompletionNotes').value.trim();
    if (notes || 'completionNotes' in draft) draft.completionNotes = notes;
    if (confirming) { validateGeneratedCompletion(draft); draft.reviewRequirements = []; draft.requiresSpecification = false; }
    const current = await catalogFetch("/api/generated-case-drafts").then(jsonResponse);
    const latest = (current.drafts || []).find((item) => item.caseId === selectedGeneratedDraft.caseId
      && item.modelId === selectedGeneratedDraft.modelId);
    if (!latest || stableJson(draftContent(latest)) !== stableJson(draftContent(selectedGeneratedDraft))) {
      throw new Error("草稿已被其他页面修改，请刷新列表后重试");
    }
    const saved = await fetch("/api/generated-case-drafts/save", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ revision: current.revision, draft }),
    }).then(jsonResponse);
    savedSuccessfully = true;
    let persisted = (saved.drafts || []).find((item) => item.caseId === draft.caseId && item.modelId === draft.modelId) || { ...draft };
    selectedGeneratedDraft = persisted;
    if (confirming) {
      const reviewed = await fetch('/api/generated-case-drafts/review', { method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ revision: saved.revision, modelId: draft.modelId, caseId: draft.caseId }) }).then(jsonResponse);
      persisted = (reviewed.drafts || []).find(item => item.caseId === draft.caseId && item.modelId === draft.modelId) || persisted;
      selectedGeneratedDraft = persisted;
    }
    byId("generatedCaseRawJson").textContent = JSON.stringify(persisted, null, 2);
    const { review, ...editable } = persisted;
    byId("generatedCaseEditableJson").value = JSON.stringify(editable, null, 2);
    fillGeneratedSimpleFields(persisted);
    status.textContent = confirming ? "已保存并确认；完整的单条 MQTT 请求可在协议自动化页选择执行。" : "草稿已保存；补充完成后请点击“保存并确认补充完成”。";
    window.dispatchEvent(new CustomEvent('generated-cases-changed'));
    await load();
  } catch (error) {
    status.textContent = `${savedSuccessfully ? '已保存，但确认未通过' : '未保存'}：${error.message || error}`;
    if (error.field) { byId(error.field).focus?.(); byId(error.field).scrollIntoView?.({ block: 'center' }); }
    else status.scrollIntoView?.({ block: 'nearest' });
    if (savedSuccessfully) {
      const { review, ...editable } = selectedGeneratedDraft;
      byId('generatedCaseEditableJson').value = JSON.stringify(editable, null, 2);
      byId('generatedCaseRawJson').textContent = JSON.stringify(selectedGeneratedDraft, null, 2);
      fillGeneratedSimpleFields(selectedGeneratedDraft); await load();
    }
  } finally { button.disabled = false; confirmButton.disabled = false; }
});

export { mountProtocolLinkEditor, openEditor };
