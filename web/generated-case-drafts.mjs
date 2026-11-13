import { catalogFetch } from "./catalog-fetch.mjs";
import { recycleItem } from "./catalog-recycle.mjs";
const byData = (root, name) => root.querySelector(`[data-${name}]`);
const pretty = (value) => JSON.stringify(value, null, 2);

export function draftForSave(draft) {
  const { review, ...editable } = draft;
  return { ...editable, status: "draft", executable: false };
}

function addText(parent, tag, text, className = "") {
  const node = document.createElement(tag);
  node.textContent = text;
  if (className) node.className = className;
  parent.append(node);
  return node;
}

function showJson(parent, label, value) {
  addText(parent, "h5", label);
  addText(parent, "pre", pretty(value));
}

function showExpected(parent, value, status) {
  if (status === "unknown" || value == null) {
    addText(parent, "p", "预期未知，需人工确认；收到回复本身不代表通过。", "generated-case-unknown");
  }
  if (value != null) showJson(parent, "已声明的预期回复", value);
  if (status && status !== "unknown") showJson(parent, "已声明的预期状态", status);
}

function renderDraft(panel, draft) {
  const card = document.createElement("article");
  card.className = "generated-case-draft-card";
  card.dataset.caseId = draft.caseId;
  card.dataset.modelId = draft.modelId || "";
  addText(card, "h4", draft.title || draft.caseId);
  addText(card, "p", `${draft.status || "draft"} · 不可执行 · 型号 ${draft.modelId || "待分配"} · ${draft.adapterId} ${draft.transport.toUpperCase()} v${draft.protocolVersion}`);
  addText(card, "p", `协议修订：${draft.protocolRevisionId || "未提供"} · 原文引用：${draft.sourceReference || "未提供"}`);
  if (draft.generation?.source) addText(card, 'p', `生成依据：${draft.generation.source}`);
  if (draft.reviewRequirements?.length) addText(card, 'p', `待补充：${draft.reviewRequirements.join('；')}`, 'generated-case-unknown');
  if (draft.review?.status === "confirmed") {
    addText(card, "p", `已审核 · ${draft.review.reviewer} · ${draft.review.reviewedAt}`, "generated-case-review-status");
  }

  if (draft.caseType === "workflow") {
    (draft.workflowSteps || []).forEach((step, index) => {
      const section = document.createElement("section");
      section.className = "generated-case-draft-step";
      addText(section, "h5", `步骤 ${step.order || index + 1}：${step.label || "未命名"}（${step.phase || "main"}）`);
      showJson(section, "请求", step.request);
      showExpected(section, step.expectedResponse, step.expectedStatus);
      card.append(section);
    });
  } else {
    if (draft.variant?.parameters !== undefined) showJson(card, "参数变体", draft.variant.parameters);
    showJson(card, "请求", draft.request);
    showExpected(card, draft.expectedResponse, draft.expectedStatus);
  }

  const editorLabel = addText(card, "label", "可编辑 JSON 草稿");
  const editor = document.createElement("textarea");
  editor.rows = 14;
  editor.spellcheck = false;
  editor.setAttribute("aria-label", `编辑 ${draft.title || draft.caseId} JSON 草稿`);
  editor.value = pretty(draft);
  editorLabel.append(editor);
  const actions = document.createElement("div");
  actions.className = "generated-case-draft-actions";
  const save = document.createElement("button");
  save.type = "button";
  save.dataset.generatedCaseSave = "";
  save.textContent = "保存草稿";
  if (draft.review?.status !== "confirmed") {
    const review = document.createElement("button");
    review.type = "button";
    review.dataset.generatedCaseReview = "";
    review.textContent = "确认审核通过";
    actions.append(review);
  }
  const remove = document.createElement("button");
  remove.type = "button";
  remove.dataset.generatedCaseDelete = "";
  remove.className = "danger";
  remove.textContent = "删除草稿";
  actions.append(save, remove);
  if (draft.review?.status === "confirmed") {
    const mockLabel = addText(card, "label", "模拟设备回复 JSON");
    const mock = document.createElement("textarea");
    mock.dataset.generatedMockReply = "";
    mock.rows = 5;
    mock.value = pretty(draft.expectedResponse || {});
    mockLabel.append(mock);
    const simulate = document.createElement("button");
    simulate.type = "button";
    simulate.dataset.generatedCaseSimulate = "";
    simulate.textContent = "离线模拟此用例";
    actions.append(simulate);
  }
  card.append(actions);
  const outcome = addText(card, "output", "");
  outcome.dataset.generatedCaseOutcome = "";
  panel.querySelector("[data-generated-case-draft-list]").append(card);
}

export function createGeneratedCaseDraftManager({ getTransport }) {
  const panels = [...document.querySelectorAll("[data-generated-case-draft-panel]")];
  let revision = 0;
  let drafts = [];
  let availableProfiles = [];
  let availableBindings = [];
  let reviewChecks = [];

  async function request(path, body) {
    const response = await fetch(path, body ? {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    } : undefined);
    const payload = await response.json();
    if (!response.ok || payload?.ok === false) throw new Error(payload?.error || `HTTP ${response.status}`);
    if (!Number.isInteger(payload.revision) || !Array.isArray(payload.drafts)) {
      throw new Error("用例草稿目录响应格式无效");
    }
    revision = payload.revision;
    drafts = payload.drafts;
    reviewChecks = payload.reviewChecks || [];
    render();
    return payload;
  }

  function renderProtocols(panel, published) {
    const select = byData(panel, "generated-protocol-select");
    const previous = select.value;
    select.replaceChildren();
    const options = published.filter((item) => item.transport === panel.dataset.generatedCaseDraftPanel);
    const empty = document.createElement("option");
    empty.value = "";
    empty.textContent = options.length ? "选择已发布协议版本" : "暂无已发布协议版本";
    select.append(empty);
    options.forEach((item) => {
      const option = document.createElement("option");
      option.value = JSON.stringify({ adapterId: item.adapterId, transport: item.transport, version: item.version, kind: "published" });
      option.textContent = `${item.adapterId} · ${item.version}`;
      select.append(option);
    });
    if ([...select.options].some((item) => item.value === previous)) select.value = previous;
    byData(panel, "generated-case-create").disabled = !options.length;
  }

  function renderModels(panel) {
    const select = byData(panel, "generated-model-select");
    const previous = select.value;
    select.replaceChildren();
    const empty = document.createElement("option");
    empty.value = "";
    empty.textContent = "选择已绑定此类协议的型号";
    select.append(empty);
    const transport = panel.dataset.generatedCaseDraftPanel;
    const selectedProtocol = byData(panel, "generated-protocol-select").value;
    const reference = selectedProtocol ? JSON.parse(selectedProtocol) : null;
    for (const profile of availableProfiles) {
      if (profile.lifecycleStatus !== "published" || !reference || !availableBindings.some((item) => item.modelId === profile.modelId
        && item.reference?.transport === transport && item.reference?.adapterId === reference.adapterId
        && item.reference?.version === reference.version)) continue;
      const option = document.createElement("option");
      option.value = profile.modelId;
      option.textContent = `${profile.displayName || profile.modelId} · ${profile.modelId}`;
      select.append(option);
    }
    if ([...select.options].some((item) => item.value === previous)) select.value = previous;
  }

  function render() {
    panels.forEach((panel) => {
      const list = byData(panel, "generated-case-draft-list");
      list.replaceChildren();
      const transport = panel.dataset.generatedCaseDraftPanel;
      const model = byData(panel, 'generated-model-select').value;
      const filtered = drafts.filter((draft) => draft.transport === transport && (!model || draft.modelId === model));
      const ready = filtered.filter(draft => model && draft.review?.status !== 'confirmed' && reviewChecks.some(check => check.caseId === draft.caseId && check.modelId === model && check.ready));
      const batch = addText(list, 'button', `批量审核完整用例（${ready.length}）`); batch.type = 'button'; batch.disabled = !ready.length;
      const displayedRevision = revision;
      batch.addEventListener('click', async () => {
        if (!window.confirm(`确认审核型号 ${model} 的 ${ready.length} 条完整用例？待补充项跳过，草稿仍不可执行。`)) return;
        batch.disabled = true;
        try {
          const response = await request('/api/generated-case-drafts/review-batch', { revision: displayedRevision, modelId: model, transport, caseIds: ready.map(draft => draft.caseId) });
          setStatus(panel, `已审核 ${response.batchReview.reviewed.length} 条；跳过 ${response.batchReview.skipped.length} 条。`);
        } catch (error) { setStatus(panel, error.message); batch.disabled = false; }
      });
      filtered.forEach((draft) => renderDraft(panel, draft));
      if (!filtered.length) addText(list, "p", "暂无协议生成草稿。");
    });
  }

  function setStatus(panel, message) {
    byData(panel, "generated-case-status").textContent = message;
  }

  async function loadForTransport(transport = getTransport()) {
    const panel = panels.find((item) => item.dataset.generatedCaseDraftPanel === transport);
    if (!panel) return;
    try {
      const [catalog, profiles, result] = await Promise.all([
        catalogFetch("/api/protocol-catalog").then(async (response) => {
          if (!response.ok) throw new Error(`HTTP ${response.status}`);
          return response.json();
        }),
        catalogFetch("/api/device-profiles").then(async (response) => {
          if (!response.ok) throw new Error(`型号目录 HTTP ${response.status}`);
          return response.json();
        }),
        request("/api/generated-case-drafts"),
      ]);
      availableProfiles = profiles.profiles || [];
      availableBindings = catalog.catalog?.bindings || [];
      renderProtocols(panel, catalog.catalog?.published || []);
      renderModels(panel);
      setStatus(panel, "请选择已绑定型号；模拟只判定回复，不发送设备命令。");
      window.dispatchEvent(new CustomEvent("platform-generated-case-drafts-loaded", { detail: { transport } }));
      return result;
    } catch (error) {
      setStatus(panel, `草稿目录加载失败：${error.message || error}`);
      window.dispatchEvent(new CustomEvent("platform-generated-case-drafts-loaded", { detail: { transport, error: error.message || String(error) } }));
    }
  }

  async function mutate(panel, path, body, successMessage) {
    try {
      await request(path, { revision, ...body });
      window.dispatchEvent(new CustomEvent("generated-cases-changed"));
      setStatus(panel, successMessage);
    } catch (error) {
      setStatus(panel, `操作失败：${error.message || error}`);
    }
  }

  function bindActions() {
    window.addEventListener("platform-generated-case-drafts-load", (event) => {
      if (["mqtt", "ble"].includes(event.detail?.transport)) loadForTransport(event.detail.transport);
    });
    panels.forEach((panel) => {
      const transport = panel.dataset.generatedCaseDraftPanel;
      byData(panel, "generated-protocol-select").addEventListener("change", () => { renderModels(panel); render(); });
      byData(panel, 'generated-model-select').addEventListener('change', render);
      panel.querySelector("[data-generated-case-create]").addEventListener("click", () => {
        const value = panel.querySelector("[data-generated-protocol-select]").value;
        if (!value) return setStatus(panel, "请选择已发布协议版本。");
        const modelId = byData(panel, "generated-model-select").value;
        if (!modelId) return setStatus(panel, "请选择已绑定此协议的型号。");
        mutate(panel, "/api/generated-case-drafts/generate", { reference: JSON.parse(value), modelId }, "已生成该型号的待审核草稿。");
      });
      byData(panel, "generated-case-draft-list").addEventListener("click", (event) => {
        const card = event.target.closest("[data-case-id]");
        if (!card) return;
        if (event.target.closest("[data-generated-case-save]")) {
          try {
            const draft = draftForSave(JSON.parse(card.querySelector("textarea").value));
            if (draft.caseId !== card.dataset.caseId) throw new Error("caseId 不能在编辑时更改");
            mutate(panel, "/api/generated-case-drafts/save", { modelId: card.dataset.modelId, draft }, "草稿已保存，仍不可执行。");
          } catch (error) {
            setStatus(panel, `JSON 无效：${error.message || error}`);
          }
        } else if (event.target.closest("[data-generated-case-review]")) {
          try {
            const edited = draftForSave(JSON.parse(card.querySelector("textarea").value));
            if (JSON.stringify(edited) !== JSON.stringify(draftForSave(drafts.find((item) => item.caseId === card.dataset.caseId && (item.modelId || "") === card.dataset.modelId)))) {
              return setStatus(panel, "请先保存当前编辑，再审核草稿。");
            }
            if (window.confirm(`审核通过“${drafts.find((item) => item.caseId === card.dataset.caseId && (item.modelId || "") === card.dataset.modelId)?.title || card.dataset.caseId}”？审核不会自动发送设备命令；完整的单条 MQTT 请求可在协议自动化页执行。`)) {
              mutate(panel, "/api/generated-case-drafts/review", { modelId: card.dataset.modelId, caseId: card.dataset.caseId }, "审核已记录；完整的单条 MQTT 请求可在协议自动化页执行。");
            }
          } catch (error) {
            setStatus(panel, `JSON 无效：${error.message || error}`);
          }
        } else if (event.target.closest("[data-generated-case-delete]")) {
          const selected = drafts.find((item) => item.caseId === card.dataset.caseId && item.modelId === card.dataset.modelId);
          recycleItem({ kind: "case", modelId: card.dataset.modelId, transport: selected?.transport,
            itemId: card.dataset.caseId, label: selected?.title || card.dataset.caseId })
            .then((deleted) => deleted && loadForTransport(selected.transport))
            .catch((error) => setStatus(panel, error.message));
        } else if (event.target.closest("[data-generated-case-simulate]")) {
          try {
            const modelId = byData(panel, "generated-model-select").value;
            if (!modelId) throw new Error("请先选择已绑定的型号");
            if (modelId !== card.dataset.modelId) throw new Error("模拟型号与用例所属型号不同");
            const mockReply = JSON.parse(card.querySelector("[data-generated-mock-reply]").value);
            fetch("/api/generated-case-drafts/simulate", {
              method: "POST", headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ modelId, caseId: card.dataset.caseId, mockReply, runtimeContext: {uuid:document.getElementById('uuid')?.value} }),
            }).then(async (response) => {
              const result = await response.json();
              if (!response.ok) throw new Error(result.error || `HTTP ${response.status}`);
              const outcome = card.querySelector("[data-generated-case-outcome]");
              outcome.textContent = `${result.status || (result.passed ? "passed" : "failed")}：${result.reason || "模拟完成"}（未发送）`;
              setStatus(panel, outcome.textContent);
            }).catch((error) => setStatus(panel, `模拟失败：${error.message || error}`));
          } catch (error) { setStatus(panel, `模拟输入无效：${error.message || error}`); }
        }
      });
    });
    document.getElementById("mqttOpenCustomCaseDialog")?.addEventListener("click", () => loadForTransport(getTransport()));
    document.getElementById("bleOpenCustomCaseDialog")?.addEventListener("click", () => loadForTransport(getTransport()));
  }

  return { bindActions, loadForTransport };
}
