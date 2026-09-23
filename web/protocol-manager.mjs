const byId = (id) => document.getElementById(id);
const FIELD_KEYS = ["adapterId", "transport", "displayName", "version", "requestSchema", "responseSchema"];
const FIELD_LABELS = {
  adapterId: "适配器 ID", transport: "传输类型", displayName: "显示名称", version: "协议版本",
  requestSchema: "请求 Schema", responseSchema: "响应 Schema",
};
const state = { revision: 0, catalog: { drafts: [], published: [], bindings: [] }, selectedDraftId: "", issues: [], confirmationId: "", hasValidation: false, loaded: false, busy: false };

function setStatus(target, message, kind = "") {
  target.textContent = message;
  target.dataset.state = kind;
  target.classList.toggle("ok", kind === "ok");
  target.classList.toggle("bad", kind === "error");
  target.classList.toggle("warn", kind === "warn");
}

function apiError(payload, response) {
  return new Error(payload?.error || `请求失败（HTTP ${response.status}）`);
}

async function request(path, body) {
  const response = await fetch(path, body === undefined ? {} : {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  });
  const payload = await response.json().catch(() => ({}));
  if (!response.ok || payload.ok === false) throw apiError(payload, response);
  return payload;
}

function acceptCatalog(payload) {
  state.revision = payload.revision;
  state.catalog = payload.catalog;
  state.loaded = true;
  renderLists();
}

async function loadCatalog() {
  if (state.busy) return;
  setStatus(byId("protocolCatalogMessage"), "正在读取协议目录…");
  try {
    acceptCatalog(await request("/api/protocol-catalog"));
    setStatus(byId("protocolCatalogMessage"), `目录已加载 · 修订 ${state.revision}`);
  } catch (error) {
    setStatus(byId("protocolCatalogMessage"), error.message, "error");
  }
}

function listButton(item, label, action) {
  const li = document.createElement("li");
  const button = document.createElement("button");
  button.type = "button";
  button.textContent = label;
  button.addEventListener("click", action);
  li.append(button);
  return li;
}

function renderLists() {
  const drafts = byId("protocolDraftList");
  drafts.replaceChildren();
  if (!state.catalog.drafts.length) {
    const empty = document.createElement("li"); empty.textContent = "暂无草稿"; drafts.append(empty);
  }
  for (const draft of state.catalog.drafts) {
    const fields = draft.fields || {};
    const label = `${fields.displayName || "未命名协议"} · ${fields.transport || "传输未定"} · ${fields.version || "版本未定"}`;
    drafts.append(listButton(draft, label, () => selectDraft(draft.draftId)));
  }
  const published = byId("protocolPublishedList");
  published.replaceChildren();
  if (!state.catalog.published.length) {
    const empty = document.createElement("li"); empty.textContent = "暂无已发布版本"; published.append(empty);
  }
  for (const item of state.catalog.published) {
    const row = listButton(item, `${item.metadata.displayName} · ${item.transport} · v${item.version}（不可变）`, () => {
      setStatus(byId("protocolEditorMessage"), `已发布版本 ${item.adapterId} / ${item.transport} / ${item.version} 为不可变记录。`);
      const evidence = byId("protocolPublishedEvidence");
      evidence.textContent = JSON.stringify({ sourceReference: item.sourceReference, fieldEvidence: item.fieldEvidence, examples: item.examples }, null, 2);
      evidence.hidden = false;
    });
    const note = document.createElement("small");
    note.textContent = "资料已发布，执行仍需已安装适配器与型号绑定";
    row.append(note);
    published.append(row);
  }
}

function makeEvidenceRows() {
  const root = byId("protocolEvidenceFields");
  root.replaceChildren();
  for (const key of FIELD_KEYS) {
    const row = document.createElement("fieldset");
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

function selectDraft(draftId) {
  const draft = state.catalog.drafts.find((item) => item.draftId === draftId);
  if (!draft) return;
  state.selectedDraftId = draftId;
  state.issues = [];
  state.confirmationId = draft.confirmationId || "";
  state.hasValidation = false;
  byId("protocolEditorHint").textContent = `来源：${draft.sourceReference} · 草稿 ID：${draftId}`;
  byId("protocolAdapterId").value = draft.fields.adapterId || "";
  byId("protocolTransport").value = draft.fields.transport || "";
  byId("protocolDisplayName").value = draft.fields.displayName || "";
  byId("protocolVersion").value = draft.fields.version || "";
  byId("protocolRequestSchema").value = JSON.stringify(draft.fields.requestSchema ?? {}, null, 2);
  byId("protocolResponseSchema").value = JSON.stringify(draft.fields.responseSchema ?? {}, null, 2);
  byId("protocolExamples").value = JSON.stringify(draft.examples || [], null, 2);
  for (const key of FIELD_KEYS) {
    byId("protocolEvidenceFields").querySelector(`[data-evidence-status="${key}"]`).value = draft.fieldEvidence?.[key]?.status || "unknown";
    byId("protocolEvidenceFields").querySelector(`[data-evidence-source="${key}"]`).value = draft.fieldEvidence?.[key]?.source || "";
    byId("protocolEvidenceFields").querySelector(`[data-evidence-conflict="${key}"]`).value = draft.fieldEvidence?.[key]?.conflictDetails || "";
  }
  byId("protocolFields").disabled = false;
  byId("protocolSaveDraft").disabled = false;
  byId("protocolValidateDraft").disabled = false;
  byId("protocolReviewDraft").disabled = false;
  byId("protocolIssues").hidden = true;
  byId("protocolReviewPanel").hidden = true;
  byId("protocolConfirmCheckbox").checked = false;
  syncActionButtons();
  setStatus(byId("protocolEditorMessage"), state.confirmationId ? "草稿已确认；发布前请重新校验。" : "正在编辑草稿。", "info");
}

function editorValue() {
  let fields;
  try {
    fields = {
      adapterId: byId("protocolAdapterId").value.trim(),
      transport: byId("protocolTransport").value.trim(),
      displayName: byId("protocolDisplayName").value.trim(),
      version: byId("protocolVersion").value.trim(),
      requestSchema: JSON.parse(byId("protocolRequestSchema").value),
      responseSchema: JSON.parse(byId("protocolResponseSchema").value),
    };
    if (!fields.requestSchema || Array.isArray(fields.requestSchema) || typeof fields.requestSchema !== "object"
      || !fields.responseSchema || Array.isArray(fields.responseSchema) || typeof fields.responseSchema !== "object") {
      throw new Error("请求和响应 Schema 必须是 JSON 对象");
    }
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
  const fieldEvidence = {};
  for (const key of FIELD_KEYS) {
    fieldEvidence[key] = {
      status: byId("protocolEvidenceFields").querySelector(`[data-evidence-status="${key}"]`).value,
      source: byId("protocolEvidenceFields").querySelector(`[data-evidence-source="${key}"]`).value.trim(),
      conflictDetails: byId("protocolEvidenceFields").querySelector(`[data-evidence-conflict="${key}"]`).value.trim(),
    };
  }
  return { fields, fieldEvidence, examples };
}

function syncActionButtons() {
  const selected = Boolean(state.selectedDraftId);
  byId("protocolPublishDraft").hidden = !state.confirmationId;
  byId("protocolPublishDraft").disabled = !selected || !state.confirmationId || !state.hasValidation || state.issues.length > 0 || state.busy;
  for (const id of ["protocolSaveDraft", "protocolValidateDraft", "protocolReviewDraft", "protocolConfirmPublish"]) {
    const button = byId(id);
    if (button) button.disabled = state.busy || (id !== "protocolConfirmPublish" && !selected);
  }
  if (byId("protocolConfirmPublish")) byId("protocolConfirmPublish").disabled = state.busy || !byId("protocolConfirmCheckbox").checked;
}

function showIssues(issues) {
  state.issues = issues;
  const section = byId("protocolIssues");
  const list = byId("protocolIssueList");
  list.replaceChildren();
  for (const issue of issues) {
    const li = document.createElement("li"); li.textContent = issue; list.append(li);
  }
  section.hidden = issues.length === 0;
  if (issues.length) section.focus();
  syncActionButtons();
}

async function mutate(action, body) {
  state.busy = true; syncActionButtons();
  try {
    const result = await request(`/api/protocol-catalog/${action}`, { ...body, revision: state.revision });
    acceptCatalog(result);
    return result;
  } catch (error) {
    setStatus(byId("protocolEditorMessage"), error.message, "error");
    if (error.message.includes("其他页面修改")) window.setTimeout(loadCatalog, 0);
    throw error;
  } finally {
    state.busy = false; syncActionButtons();
  }
}

async function createDraft(sourceReference) {
  const reference = String(sourceReference || "").trim();
  if (!reference) throw new Error("请填写来源引用");
  const fields = { adapterId: "", transport: "", displayName: "", version: "", requestSchema: {}, responseSchema: {} };
  const fieldEvidence = Object.fromEntries(FIELD_KEYS.map((key) => [key, { status: "unknown", source: "" }]));
  const result = await mutate("import", { sourceReference: reference, fields, fieldEvidence, examples: [] });
  state.selectedDraftId = result.draftId;
  renderLists(); selectDraft(result.draftId);
  setStatus(byId("protocolEditorMessage"), "已创建空白草稿。未从文档提取或推测协议字段。", "info");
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
  byId("protocolReviewSummary").textContent = `即将确认：${byId("protocolDisplayName").value.trim()} · ${byId("protocolTransport").value.trim()} · v${byId("protocolVersion").value.trim()}。请检查下方内容，再勾选确认。`;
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
    byId("protocolEditorHint").textContent = "选择一个草稿进行编辑和审核。";
    setStatus(byId("protocolEditorMessage"), `已发布不可变版本：${ref.adapterId} · ${ref.transport} · ${ref.version}`, "ok");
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
  const extension = file.name.split(".").pop()?.toLowerCase();
  if (!["md", "txt"].includes(extension)) {
    setStatus(byId("protocolSourceStatus"), "只支持 .md 或 .txt 文档。", "error"); return;
  }
  if (file.size > 2 * 1024 * 1024) {
    setStatus(byId("protocolSourceStatus"), "本地预览文件不能超过 2 MiB。", "error"); return;
  }
  try {
    const localText = await file.text();
    byId("protocolLocalPreview").value = localText;
    byId("protocolLocalPreviewPanel").hidden = false;
    byId("protocolSourceReference").value = file.name;
    setStatus(byId("protocolSourceStatus"), "正文仅在此浏览器预览；正在只用文件名创建空白草稿。", "info");
    await createDraft(file.name);
    setStatus(byId("protocolSourceStatus"), "草稿已创建。文档正文仅在此浏览器预览，没有上传。", "ok");
  } catch (error) {
    setStatus(byId("protocolSourceStatus"), error.message, "error");
  }
}

makeEvidenceRows();
byId("protocolCatalogRefresh").addEventListener("click", loadCatalog);
byId("protocolCreateDraft").addEventListener("click", async () => {
  try { await createDraft(byId("protocolSourceReference").value); }
  catch (error) { setStatus(byId("protocolSourceStatus"), error.message, "error"); }
});
byId("protocolSourceFile").addEventListener("change", (event) => readSourceFile(event.target.files?.[0]));
byId("protocolEditorForm").addEventListener("submit", saveDraft);
byId("protocolEditorForm").addEventListener("input", onEditorChange);
byId("protocolEditorForm").addEventListener("change", onEditorChange);
byId("protocolValidateDraft").addEventListener("click", validateSelected);
byId("protocolReviewDraft").addEventListener("click", reviewDraft);
byId("protocolConfirmCheckbox").addEventListener("change", syncActionButtons);
byId("protocolConfirmPublish").addEventListener("click", confirmDraft);
byId("protocolPublishDraft").addEventListener("click", publishDraft);
window.addEventListener("platform-workspace-change", (event) => {
  if (event.detail?.workspace === "protocol-management" && !state.loaded) loadCatalog();
});
