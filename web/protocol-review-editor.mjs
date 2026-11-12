import { documentLocation } from './protocol-document-labels.mjs';
import { renderFunctionEditor } from "./protocol-function-editor.mjs";
// Form views keep the complete imported objects, including unrecognized fields.
const labels = { documentExamples: "原文示例（参考）", interfaceType: "接口类型", resultCodes: "结果码说明", requestSchema: "发送报文字段规则", responseSchema: "回复报文字段规则", features: "协议功能", mqttDetails: "MQTT 通信说明", adapterId: "协议标识", displayName: "协议名称", transport: "通信方式", version: "修订版本", request: "发送内容", expectedResponse: "预期回复", title: "示例名称", featureId: "所属功能标识", id: "标识", label: "名称", source: "原文位置", command: "命令", requestTopic: "发送 Topic", responseTopic: "回复 Topic", operationVariants: "功能操作", pendingFields: "仍需补充的内容", expectedStatus: "预期状态", executable: "允许执行", workflowSteps: "执行步骤", checks: "检查规则", properties: "字段", required: "必填字段", type: "数据类型", items: "列表元素规则", enum: "允许值", description: "说明", minimum: "最小值", maximum: "最大值", additionalProperties: "允许额外字段" };
const types = [["string", "文字"], ["number", "数字"], ["integer", "整数"], ["boolean", "是 / 否"], ["object", "分组"], ["array", "列表"], ["null", "空值"]];
const el = (tag, text) => { const node = document.createElement(tag); if (text != null) node.textContent = text; return node; };
function field(parent, title, control) { const label = el("label", title); label.append(control); parent.append(label); return control; }
function button(parent, text, action) { const node = el("button", text); node.type = "button"; node.addEventListener("click", action); parent.append(node); return node; }
function input(value, action) { const node = el("input"); node.value = value ?? ""; node.addEventListener("input", () => action(node.value)); return node; }
function select(value, options, action) {
  const node = el("select");
  for (const [key, text] of options) { const option = el("option", text); option.value = key; node.append(option); }
  node.value = value; node.addEventListener("change", () => action(node.value)); return node;
}
function disclosure(parent, title, open = false) { const node = el("details"); node.open = open; node.append(el("summary", title)); parent.append(node); return node; }
const expandInitializers = new WeakMap();
function onExpand(group, render) {
  let rendered = false;
  const initialize = () => { if (!rendered) { rendered = true; render(); } };
  expandInitializers.set(group, initialize);
  group.addEventListener("toggle", () => { if (group.open) initialize(); });
}
const typeOf = value => value === null ? "null" : Array.isArray(value) ? "array" : typeof value;
const emptyValue = type => ({ object: {}, array: [], number: 0, boolean: false, null: null, string: "" })[type];
function readableValues(value, indent = "") {
  if (value === null || typeof value !== "object") return `${value === null ? "空值" : value}`;
  return Object.entries(value).map(([key, item]) => `${indent}${Array.isArray(value) ? `第 ${Number(key) + 1} 项` : labels[key] || key}：${item !== null && typeof item === "object" ? `\n${readableValues(item, indent + "  ")}` : readableValues(item)}`).join("\n");
}

const configNames = { mqtt: "MQTT 连接配置", sys: "系统信息", wifi: "WiFi 配置", lock: "门锁配置" };
export function summarizeExample(feature, value, response = false) {
  if (value == null) return response ? "原文未提供回复内容" : "原文未提供发送内容";
  const data = value.data;
  const names = keys => keys.map(key => Object.hasOwn(configNames, key) ? configNames[key] : key).join("、");
  if (!response && feature.id === "getConfig" && Array.isArray(data) && data.every(key => typeof key === "string")) return `查询${data.length ? names(data) : "配置（具体范围请核对原文）"}`;
  if (response) {
    const fields = data && typeof data === "object" ? (Array.isArray(data) ? `包含 ${data.length} 条数据` : `包含${names(Object.keys(data)) || "空数据"}`) : "请查看原文回复中的字段";
    return `${fields}${Object.hasOwn(value, "code") ? `；结果码 ${String(value.code)}（含义以协议为准）` : ""}`;
  }
  const fields = data && typeof data === "object" && !Array.isArray(data) ? Object.keys(data) : [];
  return `${feature.label || feature.id}${fields.length ? `；填写${names(fields)}` : "；具体参数可展开原文报文查看"}`;
}

export function renderExamplePairing(root, features, evidence, readExamples, saveExamples, editFeature = () => {}) {
  root.replaceChildren();
  root.append(el("p", "完整且对应明确的内容已自动识别，无需再次确认。有问题时点击“编辑该条协议”修改。识别结果不代表真机测试结果。"));
  for (const feature of features.filter(item => item.interfaceType !== "主动上报" && item.documentExamples)) {
    const requests = feature.documentExamples.request || [], responses = feature.documentExamples.response || [];
    const single = requests.length === 1 && responses.length === 1;
    const issues = Object.values(evidence).filter(item => item.status !== "confirmed" && item.conflictDetails?.startsWith(`${feature.id} `));
    const incomplete = !requests.length || !responses.length || issues.some(item => /省略|缺少完整/.test(item.conflictDetails));
    const recognized = !incomplete && !issues.length && single && readExamples().some(item => item.featureId === feature.id
      && item.request != null && item.expectedResponse != null
      && JSON.stringify(item.request) === JSON.stringify(requests[0].value)
      && JSON.stringify(item.expectedResponse) === JSON.stringify(responses[0].value));
    const group = disclosure(root, `${feature.label || feature.id} · ${recognized ? "识别成功" : "需补充"}`);
    group.id = `protocol-pair-${feature.id}`;
    group.className = "protocol-pair-card";
    button(group, "编辑该条协议", () => editFeature(feature.id));
    const cards = el("div"); cards.className = "protocol-pair-overview"; group.append(cards);
    const raw = disclosure(group, "查看原文报文与位置（可选）");
    let refresh;
    const side = (items, response) => {
      const card = el("section"); cards.append(card);
      card.append(el("h4", response ? "应返回什么" : feature.id === "getConfig" ? "查询什么" : "要做什么"));
      const summary = el("p"); card.append(summary);
      const source = el("p"); const view = el("pre"); view.className = "protocol-pair-preview";
      raw.append(el("h4", response ? "回复原文" : "发送原文"), source, view);
      let choice = items.length === 1 ? 0 : -1;
      const update = () => {
        const chosen = items[choice];
        summary.textContent = chosen ? summarizeExample(feature, chosen.value, response) : items.length ? "请从下方选择要核对的示例。" : "原文没有提取到完整示例，需要补充。";
        source.textContent = documentLocation(feature, chosen?.source);
        view.textContent = chosen ? readableValues(chosen.value) : "尚未选择示例";
      };
      if (items.length > 1) field(card, response ? "选择对应回复" : "选择发送内容", select("", [["", "请选择"], ...items.map((item, index) => [String(index), `${index + 1}. ${summarizeExample(feature, item.value, response)} · ${documentLocation(feature, item.source)}`])], index => { choice = index === "" ? -1 : Number(index); update(); refresh?.(); }));
      update(); return () => items[choice];
    };
    const request = side(requests, false), response = side(responses, true);
    const status = el("p"); status.className = "protocol-pair-status"; status.setAttribute("role", "status"); group.append(status);
    const existing = () => request() && response() && readExamples().some(item => item.featureId === feature.id && JSON.stringify(item.request) === JSON.stringify(request().value) && JSON.stringify(item.expectedResponse) === JSON.stringify(response().value));
    const add = button(group, "将这组内容加入测试示例", () => {
      if (incomplete || !request() || !response() || existing()) return;
      saveExamples([...readExamples(), { featureId: feature.id, title: feature.label || feature.id, request: request().value, expectedResponse: response().value, source: `${request().source || ""} / ${response().source || ""}`, expectedStatus: "unknown", executable: false }]);
      refresh();
    });
    refresh = () => {
      const exists = existing(); add.disabled = incomplete || !request() || !response() || exists;
      add.hidden = Boolean(exists);
      add.textContent = exists ? "已在草稿中，无需重复添加" : "将这组内容加入测试示例";
      status.textContent = incomplete ? `还需补充：${issues.map(item => item.conflictDetails).join("；") || "完整发送内容及对应回复"}。请先修正下方的功能与报文示例。`
        : recognized ? "识别成功：请求和对应回复已自动保存，无需重复确认或添加。如内容有误，可直接编辑该条协议。"
        : exists ? "这组对应关系已保存；该条仍有未解决问题，请编辑该条协议补充。"
        : single ? "文档各有一条发送和回复，已为你展示。核对无误后可添加；这不代表整份协议已审核通过。"
        : request() && response() ? "已选好一组内容。请确认它们在原文中对应，再加入测试示例。" : "还需确认：多组示例的对应关系，请先选择发送内容和回复。";
    };
    refresh();
  }
}

export function describeReviewIssue(issue, evidence = {}, features = []) {
  const text = typeof issue === "string" ? issue : `${issue.message || "待确认"}（${documentLocation(features.find(feature => issue.message?.startsWith(`${feature.id} `)), issue.source)}）`;
  const key = text.match(/^字段(?:尚未确认|存在冲突):\s*(.+)$/)?.[1];
  if (!key) return { text: text.replaceAll("requestSchema", labels.requestSchema).replaceAll("responseSchema", labels.responseSchema), key: "" };
  const item = evidence[key] || {};
  const feature = features.find(row => item.conflictDetails?.startsWith(`${row.id} `));
  return { key, text: `${labels[key] || (key.startsWith("documentIssue.") ? "文档待核对项" : key)}：${item.conflictDetails || "请核对原文后确认"}${item.source ? `（${documentLocation(feature, item.source)}）` : ""}` };
}

export function resolveEvidence(item, status, resolution, source) {
  if (status === "confirmed" && (!resolution.trim() || !source.trim())) throw new Error("请填写原文位置和处理说明，再标记已核对解决。");
  return { ...item, status, source: source.trim(), resolution: resolution.trim() };
}

// JSON values are edited as typed controls; numbers and booleans never become strings.
export function renderValueEditor(root, value, changed, title = "内容", fixedType = false) {
  root.replaceChildren();
  const kind = typeOf(value);
  const type = select(kind, types.filter(([key]) => key !== "integer"), next => { const replacement = emptyValue(next); changed(replacement); renderValueEditor(root, replacement, changed, title); });
  if (!fixedType) field(root, `${title} · 格式`, type);
  if (kind === "object" || kind === "array") {
    const rows = el("div"); root.append(rows);
    for (const [key, child] of Object.entries(value)) {
      const name = kind === "array" ? `${Number(key) + 1}. ${child?.title || child?.label || child?.id || "内容"}` : labels[key] || key;
      const group = disclosure(rows, name, false); const body = el("div"); group.append(body);
      if (title === "协议功能" && child?.id) group.id = `protocol-feature-editor-${encodeURIComponent(child.id)}`;
      onExpand(group, () => renderValueEditor(body, child, next => { value[key] = next; changed(value); }, name));
      button(group, `移除${name}`, () => { if (kind === "array") value.splice(Number(key), 1); else delete value[key]; changed(value); renderValueEditor(root, value, changed, title, fixedType); });
    }
    const name = input("", () => {});
    if (kind === "object") field(root, "新增字段名（与协议文档一致）", name);
    const error = el("p"); error.className = "protocol-form-error"; error.setAttribute("role", "alert");
    button(root, kind === "array" ? "添加一项" : "添加字段", () => {
      const key = name.value.trim();
      if (kind === "object" && (!key || Object.hasOwn(value, key) || ["__proto__", "constructor", "prototype"].includes(key))) { error.textContent = "请填写不重复的有效字段名。"; return; }
      if (kind === "array") value.push(title === "请求与回复示例" ? { title: "新示例", featureId: "", request: {}, expectedResponse: {}, expectedStatus: "unknown", source: "" } : title === "协议功能" ? { id: "", label: "", source: "", operationVariants: [] } : ""); else value[key] = "";
      changed(value); renderValueEditor(root, value, changed, title, fixedType);
    }); root.append(error);
  } else if (kind === "boolean") {
    field(root, title, select(String(value), [["true", "是"], ["false", "否"]], next => changed(next === "true")));
  } else if (kind !== "null") {
    const control = input(value, next => {
      if (kind === "number") {
        const valid = next.trim() !== "" && Number.isFinite(Number(next));
        control.setCustomValidity(valid ? "" : "请输入有效数字");
        if (valid) changed(Number(next));
      } else changed(next);
    });
    if (kind === "number") { control.type = "number"; control.step = "any"; }
    field(root, title, control);
  } else root.append(el("p", "此处没有值。可通过上方格式选择填写文字、分组或列表。"));
}

export function renderSchemaEditor(root, schema, changed) {
  root.replaceChildren();
  root.append(el("p", "逐项核对字段名称、数据类型和是否必填；特殊限制保留在每项的“更多规则”中。"));
  field(root, "整个报文的格式", select(schema.type || "", [["", "文档未限定"], ...types], next => { if (next) schema.type = next; else delete schema.type; changed(schema); }));
  for (const [name, rule] of Object.entries(schema.properties || {})) {
    const row = el("fieldset"); row.append(el("legend", name)); root.append(row);
    field(row, "数据类型", select(rule.type || "", [["", "文档未限定"], ...types], next => { if (next) rule.type = next; else delete rule.type; changed(schema); }));
    const required = el("input"); required.type = "checkbox"; required.checked = (schema.required || []).includes(name);
    required.addEventListener("change", () => { schema.required = [...new Set([...(schema.required || []).filter(key => key !== name), ...(required.checked ? [name] : [])])]; changed(schema); });
    field(row, "必填", required);
    const extra = disclosure(row, "更多规则（取值范围、嵌套字段等）"); const body = el("div"); extra.append(body);
    const remainder = Object.fromEntries(Object.entries(rule).filter(([key]) => key !== "type"));
    onExpand(extra, () => renderValueEditor(body, remainder, next => {
      if (!next || typeof next !== "object" || Array.isArray(next)) return;
      for (const key of Object.keys(rule)) if (key !== "type") delete rule[key];
      Object.assign(rule, next); changed(schema);
    }, "字段限制", true));
    button(row, "移除此字段", () => { delete schema.properties[name]; schema.required = (schema.required || []).filter(key => key !== name); changed(schema); renderSchemaEditor(root, schema, changed); });
  }
  const name = field(root, "新增字段名", input("", () => {})); const error = el("p"); error.setAttribute("role", "alert");
  button(root, "添加报文字段", () => {
    const key = name.value.trim();
    if (!key || Object.hasOwn(schema.properties || {}, key) || ["__proto__", "constructor", "prototype"].includes(key)) { error.textContent = "请填写不重复的有效字段名。"; return; }
    schema.properties ||= {}; schema.properties[key] = {}; changed(schema); renderSchemaEditor(root, schema, changed);
  }); root.append(error);
  const extra = disclosure(root, "整份报文的其他规则"); const body = el("div"); extra.append(body);
  onExpand(extra, () => renderValueEditor(body, Object.fromEntries(Object.entries(schema).filter(([key]) => !["type", "properties", "required"].includes(key))), next => {
    if (!next || typeof next !== "object" || Array.isArray(next)) return;
    for (const key of Object.keys(schema)) if (!["type", "properties", "required"].includes(key)) delete schema[key];
    Object.assign(schema, next); changed(schema);
  }, "其他限制", true));
}

export function renderProtocolReviewForms({ byId, onChange }) {
  const write = (id, value) => {
    if (id === "protocolAdditionalEvidence") {
      const current = JSON.parse(byId(id).value || "{}");
      value = Object.fromEntries(Object.entries(value).filter(([key]) => Object.hasOwn(current, key)));
    }
    byId(id).value = JSON.stringify(value, null, 2); onChange();
  };
  renderFunctionEditor({ byId, onChange });
  const features = JSON.parse(byId("protocolFeatures").value || "[]");
  const evidence = JSON.parse(byId("protocolAdditionalEvidence").value || "{}");
  const root = byId("protocolDocumentReview"); root.replaceChildren();
  const entries = Object.entries(evidence).filter(([, item]) => item.status !== "confirmed").sort(([a], [b]) => a.localeCompare(b, undefined, { numeric: true }));
  root.hidden = !entries.length;
  for (const [key, item] of entries) {
    const featureRoot = features.find(feature => item.conflictDetails?.startsWith(`${feature.id} `));
    const parent = featureRoot ? byId(`protocol-feature-issues-${encodeURIComponent(featureRoot.id)}`) : root;
    const card = disclosure(parent || root, `${item.status === "confirmed" ? "已核对" : "待处理"} · ${item.conflictDetails || labels[key] || key}`); card.id = `protocol-review-${key.replaceAll(".", "-")}`;
    card.dataset.reviewState = item.status === "conflict" ? "conflict" : "pending";
    card.append(el("p", item.conflictDetails || "请对照原文核对该项内容。"));
    let sourceValue = item.source || "";
    const source = field(card, "文档章节 / 示例", input(documentLocation(featureRoot, item.source), next => { sourceValue = next; }));
    const note = el("textarea"); note.rows = 2; note.value = item.resolution || "";
    field(card, "处理说明（例如：已补齐回复字段，并核对请求与回复对应关系）", note);
    const state = el("p", item.status === "confirmed" ? "已核对解决" : item.status === "conflict" ? "存在冲突，待处理" : "待核对"); state.setAttribute("role", "status");
    const update = () => { card.dataset.reviewState = evidence[key].status === "confirmed" ? "" : evidence[key].status === "conflict" ? "conflict" : "pending"; card.children[0].textContent = `${evidence[key].status === "confirmed" ? "已核对" : "待处理"} · ${item.conflictDetails || labels[key] || key}`; };
    const save = status => {
      try { evidence[key] = resolveEvidence(item, status, note.value, sourceValue); write("protocolAdditionalEvidence", evidence); update(); state.textContent = status === "confirmed" ? "已核对解决，请保存草稿" : "已设为待核对，请保存草稿"; }
      catch (error) { state.textContent = error.message; note.focus(); }
    };
    for (const control of [source, note]) control.addEventListener("input", () => { evidence[key] = { ...evidence[key], source: sourceValue, resolution: note.value, status: "unknown" }; write("protocolAdditionalEvidence", evidence); update(); state.textContent = "说明已修改，请重新核对确认"; });
    button(card, "已核对并解决", () => save("confirmed")); button(card, "保留待确认", () => save("unknown"));
    card.append(state);
  }
  const common = byId("protocolCommonQuestions"); common.replaceChildren();
  for (const key of ["adapterId", "transport", "displayName", "requestSchema", "responseSchema"]) {
    const stored = byId("protocolEvidenceFields").querySelector?.(`[data-evidence-status="${key}"]`);
    if (!stored || stored.value === "confirmed") continue;
    const source = byId("protocolEvidenceFields").querySelector(`[data-evidence-source="${key}"]`);
    const conflict = byId("protocolEvidenceFields").querySelector(`[data-evidence-conflict="${key}"]`);
    const schema = key.endsWith("Schema");
    const title = schema ? (key === "requestSchema" ? "通用发送要求" : "通用接收要求") : labels[key];
    const card = disclosure(common, `待确认 · ${title}`); card.id = `protocol-review-${key}`;
    card.dataset.reviewState = stored.value === "conflict" ? "conflict" : "pending";
    card.append(el("p", conflict.value || "文档未明确，请核对后补充。"));
    if (schema) {
      const id = key === "requestSchema" ? "protocolRequestSchema" : "protocolResponseSchema";
      const value = JSON.parse(byId(id).value || "{}");
      card.append(el("p", `文档要求每条报文包含：${value.required?.join("、") || "没有统一必填字段"}。如果存在例外，可以调整。`));
      const extra = disclosure(card, "调整通用要求（存在例外时）"); const body = el("div"); extra.append(body);
      onExpand(extra, () => renderSchemaEditor(body, value, next => { stored.value = "unknown"; card.dataset.reviewState = "pending"; write(id, next); }));
    }
    field(card, "依据（文档位置或你的补充说明）", input(documentLocation(null, source.value), next => { source.value = next; stored.value = "unknown"; card.dataset.reviewState = "pending"; onChange(); }));
    const state = el("p"); card.append(state);
    button(card, "内容已核对", () => {
      if (!source.value.trim()) { state.textContent = "请补充核对依据。"; return; }
      stored.value = "confirmed"; card.dataset.reviewState = ""; card.children[0].textContent = `已核对 · ${title}`; state.textContent = "请保存草稿。"; onChange();
    });
  }

}

export function focusReviewField(byId, key) {
  let target = byId(`protocol-review-${key.replaceAll(".", "-")}`);
  if (!target) target = byId("protocolEvidenceFields").querySelector(`[data-evidence-status="${key}"]`);
  if (!target) target = byId("protocolDocumentReview");
  reveal(target);
}
function reveal(target) {
  for (let parent = target; parent; parent = parent.parentElement) if (parent.tagName === "DETAILS") parent.open = true;
  expandInitializers.get(target)?.();
  target.tabIndex = -1; target.focus(); target.scrollIntoView({ block: "center" });
}
